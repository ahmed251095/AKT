"""Recount the previous certificate, now that it is one certificate.

It summed every approved certificate of the series whatever its date.
It is the one that came immediately before, by date. The column is
stored and Odoo fills a stored computed column once, when it creates
it, so the old sums are still sitting in it.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return
    certificates.invalidate_recordset(['previous_billed'])
    certificates._compute_previous()
    certificates.flush_recordset(['previous_billed'])
    _logger.info('aos_construction_ext: recounted the previous certificate '
                 'on %s certificates.', len(certificates))
