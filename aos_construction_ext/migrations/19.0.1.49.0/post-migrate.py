"""Recount the certificates now that the stockpile counts.

What material on site releases is part of the total and part of the
cumulative figure now, where it was read beside them before. Every
stored figure that follows moves with it: the net, the retention, the
disbursement, and the cumulative total each earlier certificate carries
forward.

Settled oldest first, one certificate at a time. A certificate's
cumulative total is the sum of the disbursements before it, and its own
disbursement is read off that, so a certificate can only be counted once
every certificate ahead of it in the series already has been.
"""
import logging
from datetime import date

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

GROSS = ['cumulative_disbursement_gross', 'stockpile_total']
SERIES = ['previous_cumulative_total', 'disbursement_total']
AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return

    # What each certificate's own lines come to, independent of the
    # series, so it can be read in any order.
    certificates.invalidate_recordset(GROSS)
    certificates._compute_stockpile_total()
    certificates._compute_cumulative_disbursement_gross()
    certificates.flush_recordset(GROSS)

    # Then the series, oldest first.
    for certificate in certificates.sorted(
            lambda c: (c.billing_date or date.min, c.id)):
        certificate.invalidate_recordset(SERIES)
        certificate._compute_previous_cumulative_total()
        certificate._compute_disbursement_total()
        certificate.flush_recordset(SERIES)

    certificates.invalidate_recordset(AMOUNTS)
    certificates._compute_amounts()
    certificates.flush_recordset(AMOUNTS)

    carrying = certificates.filtered(lambda c: c.stockpile_total)
    _logger.info('aos_construction_ext: recounted %s certificates; %s carry '
                 'a stockpile: %s', len(certificates), len(carrying),
                 ', '.join(carrying.mapped('display_name')) or 'none')
