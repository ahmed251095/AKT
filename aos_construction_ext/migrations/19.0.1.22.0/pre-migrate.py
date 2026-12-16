"""Take `disbursement_total` off the certificate.

The summary carried two disbursement figures: this certificate's own
release and the release to date. Only the running figure is read on the
sheet, so the period one goes, and the cumulative one is now taken net of
the retention percentage -- what the contract has actually let go of,
rather than what it certified.

The column goes with the field. Odoo drops neither on its own: a stored
field removed from the code leaves its column full of numbers and its
`ir_model_fields` record offered in filters, exports and group-bys with
nothing behind it.

Done in pre-migrate, and the stored views with it, for the reason
19.0.1.21.0 found the hard way: Odoo validates a view against the whole
inherited tree as the database still holds it, so a stored arch naming a
field the model no longer has takes the upgrade down while loading some
other view entirely. Taking the name out of reach first is what keeps the
upgrade on its feet.

Guarded: a database already upgraded has no column, no field record and
no view naming it, and must come through untouched.
"""
import logging

_logger = logging.getLogger(__name__)

MODEL = 'construction.ra.billing'
TABLE = 'construction_ra_billing'
FIELD = 'disbursement_total'

#: The whole `<field/>` element, matched on its name attribute. The
#: opening quote is what keeps the match off `cumulative_disbursement_total`
#: -- the longer name ends in this one, so the tail alone would hit it.
#:
#: The quotes are allowed a backslash in front because arch_db holds JSON:
#: read as text, the attribute quotes inside it are escaped, and a pattern
#: written for the plain arch would match nothing at all.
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
    # Scoped to this model's views: the name is plain enough that another
    # model may carry a `disbursement_total` of its own that is still live.
    #
    # arch_db is a translated field, so the column holds JSON -- one arch
    # per language. Dropping a whole <field/> element inside those strings
    # keeps the JSON valid, because only text inside a string changes.
    cr.execute("""
        SELECT data_type FROM information_schema.columns
         WHERE table_name = 'ir_ui_view' AND column_name = 'arch_db'
    """)
    row = cr.fetchone()
    cast = '::jsonb' if row and row[0] == 'jsonb' else ''
    cr.execute("""
        UPDATE ir_ui_view
           SET arch_db = regexp_replace(arch_db::text, %%s, '', 'g')%s
         WHERE model = %%s
           AND arch_db::text ~ %%s
     RETURNING id, name
    """ % cast, (FIELD_TAG, MODEL, FIELD_TAG))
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
