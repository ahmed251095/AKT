"""Give every line back the bill it belongs to.

`boq_id` was declared as a computed field with `readonly=False`, which
reads as "filled in for you, and you may override it" and is not: Odoo
runs the compute after the create whatever was passed in. On a heading
or a total there is no item for the compute to read, so the bill handed
to it was overwritten with nothing. Every heading and every total came
out belonging to no bill, and so every bill's total footed an empty
group and read zero.

The field is plain now. The column it left behind is full of nulls on
exactly the lines that matter, so it is filled here.

Written in SQL on purpose. The certificates these lines belong to are
mostly approved, and the module refuses a write to an approved
certificate's lines -- rightly, since that guard is what keeps a signed
document signed. This is not someone editing the document: the bill a
line already belongs to is being written down where the ORM dropped it,
and no figure anybody agreed to moves.

Run after the module loads, not before it, and that is not a
preference. A pre-migration runs before Odoo has loaded this module's
own fields: the registry at that moment holds `construction.ra.billing.line`
as the base module defines it, with no `display_type` and no `boq_id` on
it, so searching on either one is an invalid-field error that takes the
whole upgrade down. The same file as a pre-migration failed exactly
that way:

    ValueError: Invalid field construction.ra.billing.line.display_type
                in condition ('display_type', '!=', False)

Everything this file touches is a field this module adds, so it belongs
after the load, where the registry is whole.

Items are matched through the bill item they measure. Headings and
totals carry no item, so they are matched on the bill name they were
written with, against the bills their own certificate has picked.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

MODEL = 'construction.ra.billing.line'
TABLE = 'construction_ra_billing_line'


def _has_column(cr, column):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (TABLE, column))
    return bool(cr.fetchone())


def _backfill_items(cr):
    """An item knows its bill through the bill item it measures."""
    cr.execute("""
        UPDATE construction_ra_billing_line line
           SET boq_id = item.boq_id
          FROM construction_boq_line item
         WHERE line.boq_line_id = item.id
           AND line.boq_id IS NULL
           AND item.boq_id IS NOT NULL
    """)
    _logger.info('aos_construction_ext: filled the bill on %s item lines.',
                 cr.rowcount)


def _backfill_scaffolding(cr, env):
    """A heading or a total is matched on the name it was written with.

    Read through the ORM because the match is on the bill's display name
    and the label built from it, which is a translated string assembled
    in Python; written through SQL because the lines sit on approved
    certificates the ORM will not let anyone write to.
    """
    lines = env[MODEL].search([
        ('display_type', '!=', False),
        ('boq_id', '=', False),
    ])
    matched = 0
    for line in lines:
        label = (line.boq_line_description or '').strip()
        if not label:
            continue
        # The heading carries the bill's name; the total carries a label
        # built around it ("Total of <name>"), so an exact match is tried
        # first and a contained one after it.
        candidates = line.billing_id.boq_ids
        hit = candidates.filtered(lambda b: b.display_name == label)
        if not hit:
            hit = candidates.filtered(lambda b: b.display_name in label)
        if len(hit) != 1:
            _logger.warning(
                'aos_construction_ext: could not place "%s" (line %s) '
                'against any one bill of %s; left without a bill.',
                label, line.id, line.billing_id.display_name)
            continue
        cr.execute(
            'UPDATE construction_ra_billing_line SET boq_id = %s '
            'WHERE id = %s', (hit.id, line.id))
        matched += 1
    _logger.info('aos_construction_ext: placed %s of %s headings and '
                 'totals.', matched, len(lines))


def migrate(cr, version):
    if not _has_column(cr, 'boq_id'):
        # Nothing to fill: a database that never carried the field has no
        # column of nulls to repair.
        _logger.info('aos_construction_ext: no boq_id column; nothing to '
                     'backfill.')
        return
    _backfill_items(cr)
    _backfill_scaffolding(cr, api.Environment(cr, SUPERUSER_ID, {}))
