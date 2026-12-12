"""Fill in the cumulative total now that it is a stored column.

It was computed on the fly until now, so the column is new and empty. Odoo
schedules a recompute for a freshly stored compute field on its own, but
this one is read off *other* records rather than off the row being
computed, so it is done here explicitly and in one pass: the upgrade then
leaves every certificate carrying the figure the list is about to sum.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].with_context(
        active_test=False).search([])
    if not certificates:
        return
    certificates.invalidate_recordset(['cumulative_total'])
    certificates._compute_cumulative_total()
    certificates.flush_recordset(['cumulative_total'])
    carrying = len(certificates.filtered('cumulative_total'))
    _logger.info(
        'aos_construction_ext: counted the cumulative total on %s '
        'certificate(s); %s of them follow an approved one.',
        len(certificates), carrying)
