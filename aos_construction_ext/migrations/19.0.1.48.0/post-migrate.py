"""Recount what each stockpile line was delivered before.

A stockpile line opened at whatever the work had reached on the same
item: an item built to 360 cubic metres produced a stockpile line
reading 360 delivered, on a sheet where nobody had entered a delivery at
all. The two running quantities are unrelated, and the lookup that
answers "how much of this item came before" now asks which sheet it is
answering for.

The lines already entered are corrected here. A stockpile line's
previous quantity is what the earlier approved certificates of the same
series entered on *their* stockpile sheets for that item, which for most
of them is nothing.

Only the previous quantity is touched. What somebody typed as this
period's delivery is theirs, and a correction that moved it would be
this module rewriting a measurement it did not take.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

CONFIRMED = ('approved', 'invoiced', 'paid')


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Line = env['construction.ra.billing.line']
    stockpile = Line.search([
        ('kind', '=', 'stockpile'),
        ('display_type', '=', False),
        ('boq_line_id', '!=', False),
    ])
    if not stockpile:
        _logger.info('aos_construction_ext: no stockpile lines to recount.')
        return

    corrected = 0
    for line in stockpile:
        certificate = line.billing_id
        domain = [
            ('boq_line_id', '=', line.boq_line_id.id),
            ('kind', '=', 'stockpile'),
            ('billing_id', '!=', certificate.id),
            ('billing_id.state', 'in', CONFIRMED),
            ('billing_id.billing_type', '=', certificate.billing_type),
        ]
        if certificate.billing_type == 'subcontractor' \
                and certificate.subcontract_id:
            domain.append(('billing_id.subcontract_id', '=',
                           certificate.subcontract_id.id))
        delivered = sum(Line.search(domain).mapped('qty_current'))
        if line.qty_previous == delivered:
            continue
        # Straight to the column: these lines sit on certificates that
        # are mostly approved, and the module refuses a write to an
        # approved certificate's lines. This is not someone editing the
        # document; it is a figure that was read off the wrong sheet
        # being read off the right one.
        cr.execute(
            'UPDATE construction_ra_billing_line SET qty_previous = %s '
            'WHERE id = %s', (delivered, line.id))
        corrected += 1

    if corrected:
        env.invalidate_all()
        stockpile.modified(['qty_previous'])
        env.flush_all()
    _logger.info('aos_construction_ext: recounted %s of %s stockpile lines '
                 'against their own sheet.', corrected, len(stockpile))
