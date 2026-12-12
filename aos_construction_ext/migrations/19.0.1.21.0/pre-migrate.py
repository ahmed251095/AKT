"""Carry the cumulative total over to its clearer name.

It was `cumulative_total`, and now that a second cumulative figure sits
beside it -- the disbursement released to date -- the bare name says too
little: this one stops *before* the certificate it is on, the other
includes it. Renamed to `previous_cumulative_total`.

Renamed rather than recomputed so the figures survive the upgrade. Odoo
would otherwise see a field it has never stored, add an empty column and
leave the old one behind full of the same numbers.

Guarded both ways: a server that never ran 19.0.1.20.0 has no column to
rename (the field was computed on the fly then), and one already carrying
the new name must not be touched twice.
"""
import logging

_logger = logging.getLogger(__name__)

TABLE = 'construction_ra_billing'
OLD = 'cumulative_total'
NEW = 'previous_cumulative_total'


def _has_column(cr, table, column):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (table, column))
    return bool(cr.fetchone())


def migrate(cr, version):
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
    # The old field's own record would otherwise linger in the model
    # definitions, offered in filters and exports with nothing behind it.
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = 'construction.ra.billing' AND name = %s
    """, (OLD,))
    _logger.info('aos_construction_ext: renamed %s.%s to %s.',
                 TABLE, OLD, NEW)
