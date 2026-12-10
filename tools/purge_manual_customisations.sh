#!/usr/bin/env bash
#
# Remove every customisation that lives only in the database, rather than
# in a module in this repository.
#
# "Only in the database" means exactly one thing here: the record has no
# ir.model.data row. Everything a module installs carries one; everything
# typed into Settings > Technical, or written over RPC, does not. That is
# the whole test - no name matching, no guessing by date.
#
# Lists what it would remove and stops, unless --apply is given:
#
#   curl -fsSL https://raw.githubusercontent.com/ahmed251095/AKT/main/tools/purge_manual_customisations.sh -o /tmp/purge.sh && bash /tmp/purge.sh
#   bash /tmp/purge.sh --apply
#
# --apply takes a full pg_dump first, because this is not reversible
# otherwise: removing a manual field drops its column, and removing a
# manual model drops its table and every row in it.
#
set -euo pipefail

ODOO_CONF="${ODOO_CONF:-/etc/odoo/odoo.conf}"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="/root/akt-purge-$STAMP"
APPLY="no"
[ "${1:-}" = "--apply" ] && APPLY="yes"

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nFAILED: %s\n' "$*" >&2; exit 1; }

[ -r "$ODOO_CONF" ] || die "no odoo configuration at $ODOO_CONF (set ODOO_CONF=... and run again)"

DB="$(grep -E '^\s*db_name\s*=' "$ODOO_CONF" | tail -1 | cut -d= -f2- | tr -d ' ' || true)"
if [ -z "$DB" ] || [ "$DB" = "False" ]; then
    mapfile -t DBS < <(su - postgres -c "psql -tAc \"select datname from pg_database where datistemplate = false and datname <> 'postgres'\"" 2>/dev/null || true)
    [ "${#DBS[@]}" -eq 1 ] || die "could not tell which database to use (found: ${DBS[*]:-none}). Re-run as: DB=<name> bash $0 ${1:-}"
    DB="${DBS[0]}"
fi

RUN_AS="$(systemctl show -p User --value odoo 2>/dev/null || true)"
[ -n "$RUN_AS" ] || RUN_AS="$(stat -c '%U' "$ODOO_CONF")"
[ -n "$RUN_AS" ] && [ "$RUN_AS" != "root" ] || RUN_AS="odoo"
id "$RUN_AS" >/dev/null 2>&1 || die "no such user: $RUN_AS"

ODOO_BIN="$(command -v odoo || command -v odoo-bin || echo /usr/bin/odoo)"
mkdir -p "$OUT"; chmod 700 "$OUT"

echo "   database: $DB"
echo "   odoo runs as: $RUN_AS"
echo "   output: $OUT"
if [ "$APPLY" = "yes" ]; then
    echo "   mode: APPLY - records will be removed"
else
    echo "   mode: dry run - nothing will be removed"
fi

# ---------------------------------------------------------------- backup
if [ "$APPLY" = "yes" ]; then
    say "Dumping $DB before touching anything"
    su - postgres -c "pg_dump -Fc -d '$DB'" > "$OUT/$DB.dump" || die "pg_dump failed - refusing to continue"
    echo "   $(du -h "$OUT/$DB.dump" | cut -f1)  $OUT/$DB.dump"
    echo "   put it back with: su - postgres -c \"pg_restore -d $DB -c '$OUT/$DB.dump'\""

    # Stopped on purpose: workers hold the registry in memory, and dropping
    # a field's column underneath a running worker throws errors into
    # whatever screen somebody has open.
    say "Stopping Odoo"
    systemctl stop odoo 2>/dev/null || service odoo stop || die "could not stop odoo"
fi

# ---------------------------------------------------------------- the work
cat > "$OUT/purge.py" <<'PY'
import json

APPLY = bool(globals().get('AKT_APPLY'))
OUT = globals().get('AKT_OUT')

# Order matters. Menus point at actions; reports render views; a manual
# model owns its fields and its access rules. A parent removed first leaves
# the child's removal failing on a missing record, so children go first and
# the model goes last.
TARGETS = [
    ('ir.ui.menu',            ['name', 'parent_id', 'sequence', 'action', 'web_icon']),
    ('ir.actions.report',     ['name', 'model', 'report_name', 'binding_model_id', 'paperformat_id']),
    ('ir.cron',               ['cron_name', 'model_id', 'code', 'interval_number', 'interval_type', 'active']),
    ('ir.actions.server',     ['name', 'model_id', 'state', 'code', 'binding_model_id']),
    ('ir.actions.act_window', ['name', 'res_model', 'view_mode', 'domain', 'context']),
    ('ir.actions.act_url',    ['name', 'url', 'target']),
    ('ir.ui.view',            ['name', 'key', 'model', 'type', 'mode', 'inherit_id', 'priority', 'arch_db']),
    ('ir.rule',               ['name', 'model_id', 'domain_force']),
    ('ir.model.access',       ['name', 'model_id', 'group_id']),
]


def orphans(model):
    """Records of `model` that no module claims."""
    recs = env[model].with_context(active_test=False).search([])
    if not recs:
        return recs
    claimed = set(env['ir.model.data'].search([
        ('model', '=', model), ('res_id', 'in', recs.ids),
    ]).mapped('res_id'))
    return recs.filtered(lambda r: r.id not in claimed)


report = {'database': env.cr.dbname, 'apply': APPLY, 'sections': {}}
plan = []

for model, fields in TARGETS:
    recs = orphans(model)
    report['sections'][model] = recs.read(fields + ['create_uid', 'create_date']) if recs else []
    plan.append((model, recs))

# Manual fields and models are found by their own flag: a manual field
# never had an ir.model.data row to begin with.
man_fields = env['ir.model.fields'].search([('state', '=', 'manual')])
man_models = env['ir.model'].search([('state', '=', 'manual')])
report['sections']['ir.model.fields (manual)'] = man_fields.read(
    ['model', 'name', 'field_description', 'ttype', 'create_uid', 'create_date'])
report['sections']['ir.model (manual)'] = man_models.read(
    ['model', 'name', 'create_uid', 'create_date'])


def label_of(row):
    for key in ('name', 'cron_name', 'field_description', 'model'):
        val = row.get(key)
        if isinstance(val, (list, tuple)):
            val = val[-1]
        if val:
            return str(val)
    return '?'


print('')
total = 0
for name, rows in report['sections'].items():
    if not rows:
        continue
    total += len(rows)
    print('-- %s (%d)' % (name, len(rows)))
    for row in rows:
        on = row.get('model') or row.get('res_model') or ''
        if isinstance(on, (list, tuple)):
            on = on[-1]
        print('   [%-5s] %-17s %-26s %s' % (
            row['id'], str(row.get('create_date'))[:16], str(on)[:26], label_of(row)[:44]))
print('')
print('TOTAL: %d records' % total)

if OUT:
    with open('%s/definitions.json' % OUT, 'w') as fh:
        json.dump(report, fh, indent=1, default=str, ensure_ascii=False)
    print('Full definitions written to %s/definitions.json' % OUT)

if not APPLY:
    print('')
    print('Dry run - nothing was removed. Re-run with --apply to go ahead.')
else:
    print('')
    removed = {}
    for model, recs in plan:
        # ir.cron delegates to ir.actions.server, so a removed cron already
        # took its server action with it; and an inherited view cascades to
        # its children. Re-check what is still there.
        live = recs.exists() if recs else recs
        if not live:
            continue
        removed[model] = len(live)
        live.unlink()
        print('   removed %-26s %d' % (model, removed[model]))
    for name, recs in (('ir.model.fields', man_fields), ('ir.model', man_models)):
        live = recs.exists()
        if not live:
            continue
        removed[name] = len(live)
        live.unlink()
        print('   removed %-26s %d' % (name + ' (manual)', removed[name]))
    env.cr.commit()
    print('')
    print('Committed. Removed %d records.' % sum(removed.values()))
PY

say "Reading the database"
RUNNER="$OUT/run.py"
{
    if [ "$APPLY" = "yes" ]; then echo "AKT_APPLY = True"; else echo "AKT_APPLY = False"; fi
    echo "AKT_OUT = '$OUT'"
    cat "$OUT/purge.py"
} > "$RUNNER"
chown -R "$RUN_AS" "$OUT"

set +e
su - "$RUN_AS" -s /bin/bash -c "$ODOO_BIN shell -c $ODOO_CONF -d $DB --no-http --log-level=warn" < "$RUNNER"
RC=$?
set -e

if [ "$APPLY" = "yes" ]; then
    say "Starting Odoo"
    systemctl start odoo 2>/dev/null || service odoo start
fi

[ "$RC" -eq 0 ] || die "the shell exited $RC - see above. Nothing was committed unless it printed 'Committed.'"

say "Done"
echo "   $OUT/definitions.json    what was found (and removed, with --apply)"
if [ "$APPLY" = "yes" ]; then
    echo "   $OUT/$DB.dump   full backup taken before the removal"
else
    echo "   Nothing was removed. Re-run with --apply when the list above looks right."
fi
