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
    # The field was renamed to previous_cumulative_total in 19.0.1.21.0.
    # A server upgrading across both runs this step first, with the new
    # code already loaded, so the name is read off the model rather than
    # written in here.
    name = ('cumulative_total' if 'cumulative_total' in certificates._fields
            else 'previous_cumulative_total')
    certificates.invalidate_recordset([name])
    getattr(certificates, '_compute_%s' % name)()
    certificates.flush_recordset([name])
    carrying = len(certificates.filtered(name))
    _logger.info(
        'aos_construction_ext: counted the cumulative total on %s '
        'certificate(s); %s of them follow an approved one.',
        len(certificates), carrying)
