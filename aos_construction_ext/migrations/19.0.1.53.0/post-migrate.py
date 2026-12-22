"""Recount the retention, now that it leaves the stockpile out.

A retention is withheld against the work and released when the works
stand up. Material delivered to site has not been built into anything,
so there is nothing about it to guarantee: it is paid at the share
agreed on its own line and nothing further is held back from it.

The retention is stored, and so is the net payable struck against it,
so both are recounted here.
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
    carrying = certificates.filtered(lambda c: c.stockpile_total)
    _logger.info('aos_construction_ext: recounted the retention on %s '
                 'certificates; %s carry a stockpile and change: %s',
                 len(certificates), len(carrying),
                 ', '.join(carrying.mapped('display_name')) or 'none')
