"""Give each heading and total the bill it stands over.

19.0.1.56.0 gave every item line its bill, taken from the bill item it
measures. A heading and a total measure nothing, so they have no item
to take one from, and the sweep passed them by: they kept looking up
the group of lines with no bill, which that same sweep had just
emptied. Every bill's total went to zero.

They are placed by where they sit instead. The sheet is written bill by
bill -- heading, that bill's items, that bill's total -- so a heading
belongs to the first item under it and a total to the last item above
it. That is true however the names were spelled or translated, which a
match on the description was not.

Draft and approved alike: this is not a figure anybody agreed to, it is
a row's own label of which group it foots.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Line = env['construction.ra.billing.line']
    stranded = Line.search([
        ('display_type', '!=', False),
        ('boq_id', '=', False),
    ])
    if not stranded:
        _logger.info('aos_construction_ext: every heading and total already '
                     'knows its bill.')
        return

    placed = 0
    for certificate in stranded.billing_id:
        for kind in set(certificate.line_ids.mapped('kind')
                        + certificate.stockpile_ids.mapped('kind')):
            sheet = (certificate.line_ids if kind == 'work'
                     else certificate.stockpile_ids)
            rows = sheet.sorted(lambda line: (line.sequence, line.id))
            for position, line in enumerate(rows):
                if not line.display_type or line.boq_id:
                    continue
                if line.display_type == 'line_section':
                    # the first item below it
                    later = [r for r in rows[position + 1:]
                             if not r.display_type and r.boq_id]
                    bill = later[0].boq_id if later else None
                else:
                    # the last item above it
                    earlier = [r for r in rows[:position]
                               if not r.display_type and r.boq_id]
                    bill = earlier[-1].boq_id if earlier else None
                if not bill:
                    _logger.warning(
                        'aos_construction_ext: no item beside "%s" on %s; '
                        'left without a bill.',
                        line.boq_line_description,
                        certificate.display_name)
                    continue
                cr.execute(
                    'UPDATE construction_ra_billing_line SET boq_id = %s '
                    'WHERE id = %s', (bill.id, line.id))
                placed += 1

    env.invalidate_all()
    _logger.info('aos_construction_ext: placed %s of %s headings and totals '
                 'by where they sit.', placed, len(stranded))
