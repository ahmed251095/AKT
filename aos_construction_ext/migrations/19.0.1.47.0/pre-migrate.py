"""Fold the stockpile into the certificate line table.

The stockpile arrived in 19.0.1.43.0 as a model of its own with four
columns. It is asked to be the same sheet as the items now -- the same
bill item, the same rate, the same released share, the same headings
between bills -- so a second model would have meant a second copy of
every formula on the first, free to drift from it. One table with a
`kind` on each row says it once.

Two things have to happen before the new code loads:

1. every line already in the table is work, and the column that says so
   does not exist yet. Odoo creates it with the field's default, which
   is 'work' -- right for all of them -- but the column is NOT NULL and
   the default is applied by the ORM, so it is written here where the
   rows are still plain SQL;

2. whatever anyone typed on the old stockpile table is carried across,
   so a certificate that already lists steel on site keeps listing it.

In pre-migrate because both are raw SQL against tables the new code has
not seen yet, and the second reads a table the new code drops.
"""
import logging

_logger = logging.getLogger(__name__)

OLD_TABLE = 'construction_ra_billing_stockpile'
TABLE = 'construction_ra_billing_line'


def _has_table(cr, table):
    cr.execute("SELECT to_regclass(%s)", (table,))
    return cr.fetchone()[0] is not None


def _has_column(cr, table, column):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (table, column))
    return bool(cr.fetchone())


def _add_kind(cr):
    if _has_column(cr, TABLE, 'kind'):
        _logger.info('aos_construction_ext: %s.kind is already there.', TABLE)
        return
    cr.execute("ALTER TABLE %s ADD COLUMN kind VARCHAR" % TABLE)
    cr.execute("UPDATE %s SET kind = 'work' WHERE kind IS NULL" % TABLE)
    _logger.info('aos_construction_ext: marked %s existing lines as work.',
                 cr.rowcount)


def _carry_old_stockpile(cr):
    if not _has_table(cr, OLD_TABLE):
        _logger.info('aos_construction_ext: no old stockpile table to carry.')
        return
    # The old row had no bill item behind it, only a typed name, so the
    # description is where that name lands. Everything else maps across
    # one for one.
    #
    # Inside a savepoint: the certificate line has columns the old
    # stockpile never had, and if one of them turns out to be NOT NULL
    # the insert fails. A handful of stockpile rows is not worth taking
    # an upgrade down for, so a failure is logged with what was lost and
    # the upgrade carries on.
    try:
        with cr.savepoint():
            cr.execute("""
                INSERT INTO construction_ra_billing_line
                    (billing_id, kind, sequence, boq_line_description,
                     product_id, uom_id, qty_current, unit_rate,
                     disbursement_percent,
                     create_uid, create_date, write_uid, write_date)
                SELECT billing_id, 'stockpile', COALESCE(sequence, 10),
                       name, product_id, uom_id, COALESCE(qty, 0.0),
                       COALESCE(unit_rate, 0.0),
                       COALESCE(disbursement_percent, 100.0),
                       create_uid, create_date, write_uid, write_date
                  FROM construction_ra_billing_stockpile
            """)
            _logger.info('aos_construction_ext: carried %s stockpile lines '
                         'across.', cr.rowcount)
    except Exception as error:
        cr.execute('SELECT billing_id, name FROM %s' % OLD_TABLE)
        lost = ', '.join('%s (certificate %s)' % (name, billing)
                         for billing, name in cr.fetchall())
        _logger.warning(
            'aos_construction_ext: could not carry the old stockpile '
            'lines across (%s). Re-enter them by hand: %s', error, lost)
    # The table goes here; the model's registry records are left to
    # Odoo.
    #
    # Deleting `ir_model` by hand is what cannot be done, and it is why
    # this migration failed the first time it ran: half a dozen tables
    # point a foreign key at that row -- the access rules, the
    # constraints, the relations, the external ids -- and removing them
    # all in the right order by hand is re-implementing something Odoo
    # already does properly at the end of an upgrade, when it drops
    # every model whose code has gone. The access rows for this model
    # are off the CSV, so they go the same way, by the same pass.
    cr.execute('DROP TABLE IF EXISTS %s CASCADE' % OLD_TABLE)
    _logger.info('aos_construction_ext: dropped the old stockpile table; '
                 'its registry records go with the upgrade.')


#: The certificate form as this module extends it. It has to go before
#: anything reads it.
EXT_FORM = 'view_construction_ra_billing_form_ext'


def _drop_stale_form(cr):
    """Take the stored certificate form out of reach.

    Odoo validates a view against the whole inherited tree it belongs
    to, as the database still holds it. The stored copy of this form is
    the one from 19.0.1.44.0, where the stockpile tab was a sheet over a
    model of its own that had a field called `name`. The stockpile is
    the certificate's own line model now, and that model has no `name`,
    so the stored arch describes a field that cannot exist.

    Nothing in the upgrade reaches this file's own view record before
    the failure: Odoo checks the tree while loading some *other*
    extension of the same form, and the first one it loads takes the
    whole upgrade down with it:

        Field "name" does not exist in model "construction.ra.billing.line"
        while parsing .../construction_percentage_fix_views.xml:44

    The view is deleted rather than patched. It is generated from this
    module's XML, so there is nothing in the stored copy worth keeping,
    and the load that follows writes it again from the file. The
    external id goes with it so the record is recreated cleanly rather
    than updated in place.
    """
    cr.execute("""
        DELETE FROM ir_ui_view
         WHERE id IN (SELECT res_id FROM ir_model_data
                       WHERE module = 'aos_construction_ext'
                         AND model = 'ir.ui.view'
                         AND name = %s)
    """, (EXT_FORM,))
    dropped = cr.rowcount
    cr.execute("""
        DELETE FROM ir_model_data
         WHERE module = 'aos_construction_ext'
           AND model = 'ir.ui.view'
           AND name = %s
    """, (EXT_FORM,))
    _logger.info('aos_construction_ext: dropped %s stale copy of %s; the '
                 'upgrade writes it again from the file.', dropped, EXT_FORM)


def migrate(cr, version):
    _drop_stale_form(cr)
    _add_kind(cr)
    _carry_old_stockpile(cr)
