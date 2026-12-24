"""Recount the series: the net payable is now a step, not a build-up.

What is payable on a certificate is what the contract has released by
it, less what it had released by the one before. Both sides of that are
the cumulative release, so it is settled oldest first: a certificate's
figure is read by the next one, and the next one cannot be right until
it is.

The cumulative release itself moved too. It carries the earlier
certificates' deliveries now, which it did not: material released in
one period was missing from every running figure after it, and the
difference between two of them came out short by exactly that
material.
"""
import logging
from datetime import date

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

RUNNING = ['cumulative_disbursement_gross', 'stockpile_total',
           'previous_cumulative_total', 'disbursement_total',
           'cumulative_disbursement_total']
AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return

    for certificate in certificates.sorted(
            lambda c: (c.billing_date or date.min, c.id)):
        certificate.invalidate_recordset(RUNNING)
        certificate._compute_stockpile_total()
        certificate._compute_cumulative_disbursement_gross()
        certificate._compute_previous_cumulative_total()
        certificate._compute_disbursement_total()
        certificate._compute_cumulative_disbursement_total()
        certificate.flush_recordset(RUNNING)
        # The net payable reads the certificate before it, which the
        # pass above has just settled.
        certificate.invalidate_recordset(AMOUNTS)
        certificate._compute_amounts()
        certificate.flush_recordset(AMOUNTS)

    _logger.info('aos_construction_ext: resettled %s certificates oldest '
                 'first.', len(certificates))
