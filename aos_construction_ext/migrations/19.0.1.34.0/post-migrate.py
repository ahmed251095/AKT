"""Put the total back on the base's own footing, and settle what follows.

`total_amount` is this period's quantities at their rates again, the way
the base always computed it. The override that totalled what is released
is gone, and so the stored columns are carrying figures no formula in the
code produces any more -- Odoo fills a stored computed column when it
creates it and never revisits it, so a formula that goes away leaves its
numbers behind.

Three passes, in this order and no other:

1. the total and the three figures read off it -- the net, the retention
   and the net payable;
2. `previous_cumulative_total`, which sums the earlier certificates'
   totals and cannot be right until every total it reads is;
3. `disbursement_total`, new in this version. Odoo computes a new column as
   it creates it, which happens before this file runs -- off the
   cumulative total it finds at that moment, which is the old one. It is
   recomputed here against the settled figures.

One certificate can refuse the new figures: the base forbids a negative
net payable, and a total that moves while the advance recovery and the
other deductions stay where they are can cross zero. That is a
certificate needing a decision, not a reason to abandon the upgrade, so
the recount is tried on all of them at once and, if that is refused,
again one at a time -- each inside its own savepoint, so a refusal rolls
back only itself.
"""
import logging

from odoo import api, SUPERUSER_ID
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

AMOUNTS = ['total_amount', 'net_amount', 'retention_amount', 'net_payable']
CUMULATIVE = ['previous_cumulative_total']
EXPECTED = ['disbursement_total']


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
            'on the restored total and were left alone. Review them by hand.',
            len(refused), len(certificates))

    _recount(certificates, CUMULATIVE, '_compute_previous_cumulative_total')
    _recount(certificates, EXPECTED, '_compute_disbursement_total')

    _logger.info('aos_construction_ext: restored the total on %s '
                 'certificates and settled the expected total.',
                 len(certificates))
