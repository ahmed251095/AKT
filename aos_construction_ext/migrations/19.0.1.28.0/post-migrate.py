"""Recount what each item is owed, now that the correction is negative.

`disbursement_due` added the earlier periods' unreleased share to the
line; it now takes off what those periods were overpaid instead. Same
field, opposite sign on its second half.

The line column goes first and the certificates after it. 19.0.1.27.0
created `disbursement_due` and Odoo filled it then, which is the only
time Odoo fills a stored computed column: a formula that changes
afterwards moves the code and leaves the numbers. So the lines are
recounted by hand here, and only once they are right can the totals that
foot them be recounted in turn, followed by the cumulative figure that
sums those totals.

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

DUE = ['disbursement_due']
AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']
CUMULATIVE = ['previous_cumulative_total']


def _recount(records, fields_, method):
    records.invalidate_recordset(fields_)
    getattr(records, method)()
    records.flush_recordset(fields_)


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

    lines = env['construction.ra.billing.line'].search([])
    if lines:
        _recount(lines, DUE, '_compute_disbursement_due')
        _logger.info('aos_construction_ext: recounted %s certificate lines.',
                     len(lines))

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

    _logger.info('aos_construction_ext: recounted %s certificates on what '
                 'they release.', len(certificates))
