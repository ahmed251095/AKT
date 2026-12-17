"""Recount the certificates the negative check turned away.

19.0.1.37.0 struck the net payable against the disbursement, and the
base's constraint refused the result wherever it came out below zero.
Those certificates were left on their old figures and named in the log;
every other one moved. The constraint is gone now -- a certificate that
claims back more than it adds is a real thing to say -- so the ones that
were held back are counted with the rest.

Recomputed across the board rather than against a list of which ones
refused: the figures are derived, so recounting one that is already
right costs a write and changes nothing.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return
    certificates.invalidate_recordset(AMOUNTS)
    certificates._compute_amounts()
    certificates.flush_recordset(AMOUNTS)
    negative = certificates.filtered(lambda c: c.net_payable < 0)
    _logger.info('aos_construction_ext: recounted %s certificates; %s now '
                 'carry a negative net payable: %s',
                 len(certificates), len(negative),
                 ', '.join(negative.mapped('display_name')) or 'none')
