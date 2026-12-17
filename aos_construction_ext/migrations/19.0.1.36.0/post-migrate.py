"""Close the series on itself.

`previous_cumulative_total` summed each earlier certificate's
`total_amount` -- what its lines were measured at. It sums their
`disbursement_total` now, which is the cumulative figure less what came
before. The two then telescope: what the series has released to date is
exactly what its certificates have claimed to date, counted one way
only.

Settled oldest first, one certificate at a time, and that order is the
whole of it. A certificate's cumulative figure is the sum of the
disbursements before it, and its own disbursement is read off that
figure -- so a certificate can only be counted once every certificate
ahead of it in the series already has been. Recomputing them as a batch
would have each read whatever its neighbours happened to be holding.

The certificates are taken in date order across the whole table rather
than series by series: a series is defined by project, type and
subcontract, and an older certificate of one series can never depend on
a newer certificate of another, so one pass in date order settles them
all.
"""
import logging
from datetime import date

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

FIELDS = ['previous_cumulative_total', 'disbursement_total']


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return

    ordered = certificates.sorted(
        lambda c: (c.billing_date or date.min, c.id))
    for certificate in ordered:
        certificate.invalidate_recordset(FIELDS)
        certificate._compute_previous_cumulative_total()
        certificate._compute_disbursement_total()
        certificate.flush_recordset(FIELDS)

    _logger.info('aos_construction_ext: settled the cumulative series on '
                 '%s certificates, oldest first.', len(ordered))
