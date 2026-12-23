"""Recount the cumulative release against the work only.

19.0.1.53.0 stopped withholding the retention against material on site,
and left this figure taking the percentage off the whole cumulative
total, stockpile included. The two then disagreed by exactly the share
of the material: on a first certificate, where the running release and
the net payable are the same money counted two ways, they read
differently and neither was wrong on its own terms.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

FIELD = ['cumulative_disbursement_total']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return
    certificates.invalidate_recordset(FIELD)
    certificates._compute_cumulative_disbursement_total()
    certificates.flush_recordset(FIELD)
    _logger.info('aos_construction_ext: recounted the cumulative release on '
                 '%s certificates.', len(certificates))
