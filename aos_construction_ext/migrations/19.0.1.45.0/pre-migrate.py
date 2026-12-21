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
    cr.execute("""
        INSERT INTO construction_ra_billing_line
            (billing_id, kind, sequence, boq_line_description, product_id,
             uom_id, qty_current, unit_rate, disbursement_percent,
             create_uid, create_date, write_uid, write_date)
        SELECT billing_id, 'stockpile', COALESCE(sequence, 10),
               name, product_id, uom_id, COALESCE(qty, 0.0),
               COALESCE(unit_rate, 0.0), COALESCE(disbursement_percent, 100.0),
               create_uid, create_date, write_uid, write_date
          FROM construction_ra_billing_stockpile
    """)
    _logger.info('aos_construction_ext: carried %s stockpile lines across.',
                 cr.rowcount)
    # The old table and its field records go: the model is gone from the
    # code, and Odoo leaves both behind on its own.
    cr.execute('DROP TABLE %s' % OLD_TABLE)
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = 'construction.ra.billing.stockpile'
    """)
    cr.execute("""
        DELETE FROM ir_model_data
         WHERE model IN ('ir.model', 'ir.model.fields', 'ir.model.access')
           AND name LIKE '%%construction_ra_billing_stockpile%%'
    """)
    cr.execute("""
        DELETE FROM ir_model WHERE model = 'construction.ra.billing.stockpile'
    """)
    _logger.info('aos_construction_ext: dropped the old stockpile model.')


def migrate(cr, version):
    _add_kind(cr)
    _carry_old_stockpile(cr)
