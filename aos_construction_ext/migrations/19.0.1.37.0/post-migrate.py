"""Strike the net payable against the disbursement.

It was the total less the deductions -- the measured work less what is
withheld. It is the disbursement less the same deductions now: what the
contract owes for the period, read off the cumulative series, is what is
actually paid and what the invoice is drawn for.

The stored column is already full and Odoo will not revisit it: it fills
a stored computed column when it creates it and never again, so a
changed formula moves the code and leaves the numbers.

One certificate can refuse the new figure: the base forbids a negative
net payable, and a disbursement smaller than the deductions struck
against it crosses zero. That is a certificate needing a decision, not a
reason to abandon the upgrade, so the recount is tried on all of them at
once and, if that is refused, again one at a time -- each inside its own
savepoint, so a refusal rolls back only itself. What would not take the
new figure is named in the log and left on the old one.
"""
import logging

from odoo import api, SUPERUSER_ID
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']


def _recount(records):
    records.invalidate_recordset(AMOUNTS)
    records._compute_amounts()
    records.flush_recordset(AMOUNTS)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([])
    if not certificates:
        return
    try:
        with cr.savepoint():
            _recount(certificates)
    except ValidationError:
        refused = certificates.browse()
        for certificate in certificates:
            try:
                with cr.savepoint():
                    _recount(certificate)
            except ValidationError as error:
                refused |= certificate
                _logger.warning(
                    'aos_construction_ext: %s (id %s) kept its old net '
                    'payable: %s',
                    certificate.ref or certificate.name, certificate.id,
                    error)
        _logger.warning(
            'aos_construction_ext: %s of %s certificates would go negative '
            'on the disbursement and were left alone. Review them by hand.',
            len(refused), len(certificates))

    _logger.info('aos_construction_ext: struck the net payable against the '
                 'disbursement on %s certificates.', len(certificates))
