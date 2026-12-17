"""Recount every certificate on what it releases.

The total is now the period's quantity at the rate at the item's
disbursement percentage, plus the previous quantity at the rate at the
share earlier periods held back, where it used to be the period at the
rate and nothing else. The columns are already full of the old figures
and Odoo will not revisit them: it recomputes a stored field when it
first creates the column and never again, so a changed formula moves the
code and leaves the numbers.

Four figures move together -- the total, the net, the retention and the
net payable -- because each of the last three is read off the one before
it. `previous_cumulative_total` is recounted after them, and only after:
it sums the earlier certificates' totals, so it cannot be right until
every total it reads has been.

Certificates already approved, invoiced or paid are recounted too.
Leaving them on the old basis would make a series disagree with itself,
the cumulative figures reading one rule before a date and another after
it.

One certificate can refuse the new figures: the base forbids a negative
net payable, and a total that has come down while the advance recovery
and the other deductions stayed where they were can cross zero. That is
a certificate needing a decision, not a reason to abandon the upgrade,
so the recount is tried on all of them at once and, if that is refused,
again one at a time -- each inside its own savepoint, so a refusal rolls
back only itself. What would not take the new figures is named in the
log and left on the old ones.
"""
import logging

from odoo import api, SUPERUSER_ID
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']
CUMULATIVE = ['previous_cumulative_total']


def _recount(certificates, fields_, method):
    certificates.invalidate_recordset(fields_)
    getattr(certificates, method)()
    certificates.flush_recordset(fields_)


def _recount_one_by_one(certificates, fields_, method):
    """Returns the certificates that refused the new figures."""
    refused = certificates.browse()
    for certificate in certificates:
        try:
            with certificate.env.cr.savepoint():
                _recount(certificate, fields_, method)
        except ValidationError as error:
            refused |= certificate
            _logger.warning(
                'aos_construction_ext: %s (id %s) kept its old figures: %s',
                certificate.ref or certificate.name, certificate.id, error)
    return refused


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return

    try:
        with cr.savepoint():
            _recount(certificates, AMOUNTS, '_compute_amounts')
    except ValidationError:
        refused = _recount_one_by_one(certificates, AMOUNTS,
                                      '_compute_amounts')
        _logger.warning(
            'aos_construction_ext: %s of %s certificates would go negative '
            'on the new basis and were left alone. Review them by hand.',
            len(refused), len(certificates))

    _recount(certificates, CUMULATIVE, '_compute_previous_cumulative_total')

    _logger.info('aos_construction_ext: recounted %s certificates on '
                 'what they release.', len(certificates))
