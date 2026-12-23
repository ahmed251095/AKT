"""Give the remaining lines the bill their item belongs to.

Lines kept turning up with a bill item filled and the bill empty. On a
certificate measured against one bill nothing showed; on one measured
against two, every bill's total read the same figure -- the footing of
everything that belonged to no bill, which is what the groups collapse
to when the key is empty.

The field is settled on create and on write now, so this is the last
time it needs sweeping: anything made from here on carries its bill
whichever way it was made.

Written in SQL because most of these sit on approved certificates and
the module refuses a write to those. Nothing anybody agreed to moves:
the bill a line already belongs to is being written down where it was
dropped.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE construction_ra_billing_line line
           SET boq_id = item.boq_id
          FROM construction_boq_line item
         WHERE line.boq_line_id = item.id
           AND line.boq_id IS NULL
           AND item.boq_id IS NOT NULL
    """)
    _logger.info('aos_construction_ext: gave %s lines their bill.',
                 cr.rowcount)

    # What is left has no bill to find: the bill item itself belongs to
    # none. Named so it is a known list rather than a silent gap.
    cr.execute("""
        SELECT COUNT(*) FROM construction_ra_billing_line
         WHERE boq_id IS NULL AND display_type IS NULL
    """)
    left = cr.fetchone()[0]
    if left:
        _logger.warning(
            'aos_construction_ext: %s lines still have no bill; their bill '
            'item does not belong to one either.', left)
