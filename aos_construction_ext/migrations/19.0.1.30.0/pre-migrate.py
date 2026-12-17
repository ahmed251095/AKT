"""Take `disbursement_amount` off the certificate line.

It was this period's work at the released share, and `disbursement_due`
now answers that and the earlier periods' correction together. Nothing
read it any more: the certificate totals the due figure, and the column
came off the sheet with it.

The column goes with the field. Odoo drops neither on its own: a stored
field removed from the code leaves its column full of numbers and its
`ir_model_fields` record offered in filters, exports and group-bys with
nothing behind it.

Done in pre-migrate, and the stored views with it, for the reason
19.0.1.21.0 found the hard way: Odoo validates a view against the whole
inherited tree as the database still holds it, so a stored arch naming a
field the model no longer has takes the upgrade down while loading some
other view entirely.

Guarded: a database already upgraded has no column, no field record and
no view naming it, and must come through untouched.
"""
import logging

_logger = logging.getLogger(__name__)

MODEL = 'construction.ra.billing.line'
TABLE = 'construction_ra_billing_line'
FIELD = 'disbursement_amount'

#: The whole `<field/>` element, matched on its name attribute. The
#: quotes are allowed a backslash in front because arch_db holds JSON:
#: read as text, the attribute quotes inside it are escaped, and a
#: pattern written for the plain arch would match nothing at all.
FIELD_TAG = r'<field[^>]*name=\\?"%s\\?"[^>]*/>' % FIELD


def _drop_column(cr):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (TABLE, FIELD))
    if not cr.fetchone():
        _logger.info('aos_construction_ext: no %s.%s to drop.', TABLE, FIELD)
        return
    cr.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, FIELD))
    _logger.info('aos_construction_ext: dropped %s.%s.', TABLE, FIELD)


def _drop_from_views(cr):
    # Scoped to the certificate's own views: the line is edited inside the
    # certificate form, so that is where the column lives.
    cr.execute("""
        SELECT data_type FROM information_schema.columns
         WHERE table_name = 'ir_ui_view' AND column_name = 'arch_db'
    """)
    row = cr.fetchone()
    cast = '::jsonb' if row and row[0] == 'jsonb' else ''
    cr.execute("""
        UPDATE ir_ui_view
           SET arch_db = regexp_replace(arch_db::text, %%s, '', 'g')%s
         WHERE arch_db::text ~ %%s
     RETURNING id, name
    """ % cast, (FIELD_TAG, FIELD_TAG))
    for view_id, name in cr.fetchall():
        _logger.info('aos_construction_ext: dropped %s from view %s (%s).',
                     FIELD, view_id, name)


def migrate(cr, version):
    _drop_from_views(cr)
    _drop_column(cr)
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = %s AND name = %s
    """, (MODEL, FIELD))
