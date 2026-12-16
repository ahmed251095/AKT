"""Recount the cumulative disbursement, now that it is net of retention.

The column is already full. Odoo recomputes a stored field when it first
creates the column and not afterwards, so changing what the compute
returns leaves every existing certificate reading the old gross figure --
the formula moves, the numbers do not.

Invalidate before recomputing: the values are in the cache as the
database still holds them, and the compute would be skipped as already up
to date.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

FIELD = 'cumulative_disbursement_total'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return
    certificates.invalidate_recordset([FIELD])
    certificates._compute_cumulative_disbursement_total()
    certificates.flush_recordset([FIELD])
    _logger.info('aos_construction_ext: recounted %s on %s certificates.',
                 FIELD, len(certificates))
