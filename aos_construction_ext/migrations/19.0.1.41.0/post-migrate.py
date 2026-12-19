"""Fill the bill on every line, and lay the sheets out around it.

19.0.1.40.0 carried the same backfill and left the table untouched --
262 lines knew their bill before that upgrade and the same 262 knew it
after, while 99 that should have been filled were not. The upgrade
completed and stamped its version, so the write was made and then lost.

Most likely lost to the cache. The backfill writes in raw SQL, and the
scaffolding pass immediately after it calls `search`, which flushes
first: anything the ORM was still holding for those lines gets written
out on top, and what it was holding is the row as it stood before the
UPDATE. The cache is invalidated between the passes here, which is the
one thing the previous version did not do.

Written to be safe to run twice either way: it only ever touches a line
whose bill is empty.

Then the sheets are laid out. A certificate measured against two bills
needs a heading over each and a total under it, and the lines that do
that are real rows: filling the bill does not create them. Only drafts
are laid out -- an approved certificate is frozen, and adding rows to
one would be this module rewriting a signed document on its own.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

MODEL = 'construction.ra.billing.line'
TABLE = 'construction_ra_billing_line'


def _has_column(cr, column):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
    """, (TABLE, column))
    return bool(cr.fetchone())


def _backfill_items(cr):
    """An item knows its bill through the bill item it measures."""
    cr.execute("""
        UPDATE construction_ra_billing_line line
           SET boq_id = item.boq_id
          FROM construction_boq_line item
         WHERE line.boq_line_id = item.id
           AND line.boq_id IS NULL
           AND item.boq_id IS NOT NULL
    """)
    filled = cr.rowcount
    _logger.info('aos_construction_ext: filled the bill on %s item lines.',
                 filled)
    return filled


def _backfill_scaffolding(cr, env):
    """A heading or a total is matched on the name it was written with."""
    lines = env[MODEL].search([
        ('display_type', '!=', False),
        ('boq_id', '=', False),
    ])
    matched = 0
    for line in lines:
        label = (line.boq_line_description or '').strip()
        if not label:
            continue
        candidates = line.billing_id.boq_ids
        hit = candidates.filtered(lambda b: b.display_name == label)
        if not hit:
            hit = candidates.filtered(lambda b: b.display_name in label)
        if len(hit) != 1:
            _logger.warning(
                'aos_construction_ext: could not place "%s" (line %s) '
                'against any one bill of %s; left without a bill.',
                label, line.id, line.billing_id.display_name)
            continue
        cr.execute(
            'UPDATE construction_ra_billing_line SET boq_id = %s '
            'WHERE id = %s', (hit.id, line.id))
        matched += 1
    _logger.info('aos_construction_ext: placed %s of %s headings and totals.',
                 matched, len(lines))


def _relayout_drafts(env):
    """Draw the headings and totals on every draft of several bills."""
    drafts = env['construction.ra.billing'].search([
        ('state', 'not in', ('approved', 'invoiced', 'paid')),
    ])
    laid_out = env['construction.ra.billing']
    for certificate in drafts:
        bills = certificate.line_ids.filtered(
            lambda line: not line.display_type).boq_id
        if len(bills) < 2:
            continue
        certificate._relayout_saved_lines()
        laid_out |= certificate
    _logger.info('aos_construction_ext: laid out %s draft certificates '
                 'measured against several bills: %s',
                 len(laid_out), ', '.join(laid_out.mapped('display_name'))
                 or 'none')


def _company_lang(env):
    """The language the sheet is actually read in.

    A heading and a total are written once and stored, so whatever
    language builds them is the language they keep. A migration runs as
    the superuser with no language in context, which is English -- and
    an Arabic sheet would be left with "Total of ..." across it. The
    company's own language is the one the people reading it use.
    """
    company = env['res.company'].search([], limit=1)
    return (company.partner_id.lang
            or env['res.users'].browse(SUPERUSER_ID).lang
            or 'en_US')


def migrate(cr, version):
    if not _has_column(cr, 'boq_id'):
        _logger.info('aos_construction_ext: no boq_id column; nothing to do.')
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env = env(context=dict(env.context, lang=_company_lang(env)))
    _backfill_items(cr)
    # The SQL above went round the ORM, so anything the cache is holding
    # for these lines is now a version of them that no longer exists.
    env.invalidate_all()
    _backfill_scaffolding(cr, env)
    env.invalidate_all()
    _relayout_drafts(env)
