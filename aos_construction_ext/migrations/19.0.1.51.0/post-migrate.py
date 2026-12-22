"""Empty the stockpile sheets that were filled from the bills.

Picking a bill used to lay its items out on both sheets: the work, and
the stockpile. That is right for the work, where every item is measured
sooner or later, and wrong for the stockpile, where a period delivers a
few items and most periods none at all. The lines nobody entered a
quantity against are hundreds of empty rows burying the two that matter.

So they go, and only they: a stockpile line carrying a quantity, a rate
or a share somebody changed is a line somebody meant, and it stays. The
headings and totals go with the lines they were drawn around, where no
line is left under them.

Draft certificates only. An approved certificate is a signed document,
and emptying rows off one is not a correction this module gets to make
on its own.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

CONFIRMED = ('approved', 'invoiced', 'paid')


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    certificates = env['construction.ra.billing'].search([
        ('state', 'not in', CONFIRMED),
    ])
    emptied = 0
    for certificate in certificates:
        untouched = certificate.stockpile_ids.filtered(
            lambda line: (
                not line.display_type
                and not line.qty_current
                and not line.qty_previous
                and not line.unit_rate
            )
        )
        if not untouched:
            continue
        untouched.unlink()
        emptied += len(untouched)
        # Whatever is left may no longer need headings around it.
        certificate._relayout_saved_lines('stockpile_ids', 'stockpile')

    _logger.info('aos_construction_ext: removed %s untouched stockpile lines '
                 'from %s draft certificates.', emptied, len(certificates))
