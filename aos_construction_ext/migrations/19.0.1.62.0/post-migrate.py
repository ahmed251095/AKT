"""Carry the stockpile forward through the series.

The cumulative figure summed the work's cumulative quantities -- which
already hold the whole series -- and added only this certificate's own
deliveries. It is read against the previous cumulative total, which
holds the earlier certificates in full, deliveries included, so the
subtraction took last period's stockpile straight off: material paid
for in one certificate was deducted again in the next.

Settled oldest first. The cumulative figure feeds the disbursement, the
disbursement feeds the next certificate's previous cumulative total,
and that feeds its disbursement in turn, so a certificate can only be
counted once every certificate ahead of it has been.
"""
import logging
from datetime import date

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

GROSS = ['cumulative_disbursement_gross', 'cumulative_disbursement_total']
SERIES = ['previous_cumulative_total', 'disbursement_total']
AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return

    for certificate in certificates.sorted(
            lambda c: (c.billing_date or date.min, c.id)):
        certificate.invalidate_recordset(GROSS + SERIES)
        certificate._compute_cumulative_disbursement_gross()
        certificate._compute_previous_cumulative_total()
        certificate._compute_disbursement_total()
        certificate._compute_cumulative_disbursement_total()
        certificate.flush_recordset(GROSS + SERIES)

    certificates.invalidate_recordset(AMOUNTS)
    certificates._compute_amounts()
    certificates.flush_recordset(AMOUNTS)

    mismatched = certificates.filtered('cumulative_mismatch')
    _logger.info('aos_construction_ext: recounted %s certificates; %s still '
                 'read red: %s', len(certificates), len(mismatched),
                 ', '.join(mismatched.mapped('display_name')) or 'none')
