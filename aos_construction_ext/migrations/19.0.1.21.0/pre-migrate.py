"""Carry the cumulative total over to its clearer name.

It was `cumulative_total`, and now that a second cumulative figure sits
beside it -- the disbursement released to date -- the bare name says too
little: this one stops *before* the certificate it is on, the other
includes it. Renamed to `previous_cumulative_total`.

Renamed rather than recomputed so the figures survive the upgrade. Odoo
would otherwise see a field it has never stored, add an empty column and
leave the old one behind full of the same numbers.

The views stored in the database are renamed here too, and that is not
housekeeping -- the upgrade cannot finish without it. Odoo validates a
view against the whole inherited tree it belongs to, so the first view
file that touches the certificate form is checked against every other
extension of that form *as the database still holds it*. The certificate
views are rewritten later in the file order than the percentage fix, so
at that moment they still carry the old name, the field is already gone
from the model, and the validation takes the entire upgrade down with it
-- leaving the database on the old version and the new code running
against it. Renaming the arch first takes the dead name out of reach
before anything looks at it.

Guarded both ways: a server that never ran 19.0.1.20.0 has no column to
rename (the field was computed on the fly then), and one already carrying
the new name must not be touched twice.
"""
import logging

_logger = logging.getLogger(__name__)

MODEL = 'construction.ra.billing'
TABLE = 'construction_ra_billing'
OLD = 'cumulative_total'
NEW = 'previous_cumulative_total'

#: `cumulative_total` is the tail of `previous_cumulative_total`, so a plain
#: replace would rename an already-renamed arch a second time. The word
#: boundaries stop it: an underscore is a word character to PostgreSQL, so
#: there is no boundary in the middle of the longer name.
WORD = r'\y%s\y' % OLD


def _has_column(cr, table, column):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (table, column))
    return bool(cr.fetchone())


def _rename_column(cr):
    if _has_column(cr, TABLE, NEW):
        _logger.info('aos_construction_ext: %s.%s is already there.',
                     TABLE, NEW)
        return
    if not _has_column(cr, TABLE, OLD):
        _logger.info('aos_construction_ext: no %s.%s to rename; the column '
                     'will be created and computed by the upgrade.',
                     TABLE, OLD)
        return
    cr.execute('ALTER TABLE %s RENAME COLUMN %s TO %s' % (TABLE, OLD, NEW))
    _logger.info('aos_construction_ext: renamed %s.%s to %s.',
                 TABLE, OLD, NEW)


def _rename_in_views(cr):
    # Scoped to this model's views on purpose: the name is common enough
    # that another model may carry a `cumulative_total` of its own, and a
    # rename across every view in the database would break it.
    #
    # arch_db is a translated field, so the column holds JSON -- one arch per
    # language. Replacing inside its text keeps it valid JSON, because only a
    # field name inside a string changes.
    cr.execute("""
        SELECT data_type FROM information_schema.columns
         WHERE table_name = 'ir_ui_view' AND column_name = 'arch_db'
    """)
    row = cr.fetchone()
    cast = '::jsonb' if row and row[0] == 'jsonb' else ''
    cr.execute("""
        UPDATE ir_ui_view
           SET arch_db = regexp_replace(arch_db::text, %%s, %%s, 'g')%s
         WHERE model = %%s
           AND arch_db::text ~ %%s
     RETURNING id, name
    """ % cast, (WORD, NEW, MODEL, WORD))
    renamed = cr.fetchall()
    for view_id, name in renamed:
        _logger.info('aos_construction_ext: renamed %s in view %s (%s).',
                     OLD, view_id, name)
    return renamed


def migrate(cr, version):
    _rename_column(cr)
    _rename_in_views(cr)
    # The old field's own record would otherwise linger in the model
    # definitions, offered in filters and exports with nothing behind it.
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = %s AND name = %s
    """, (MODEL, OLD))
