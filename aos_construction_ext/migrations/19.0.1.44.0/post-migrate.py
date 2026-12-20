"""Load the Arabic for the stockpile tab.

The tab went in with its columns reading Amount, Unit Rate and
Disbursement Amount on an Arabic screen. The .po carried those strings
already, for the certificate's own fields, but a field is translated by
its own reference: a string that exists against some other field does
not reach this one until its reference is listed too. The references
are listed now.

Odoo loads a module's translations on upgrade but leaves anything
already translated alone, which is the right default and the wrong one
here: these fields were reflected into the database in English by the
upgrade that created them, and that English is what "already
translated" means. Overwriting is asked for explicitly.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    module = env['ir.module.module'].search(
        [('name', '=', 'aos_construction_ext')], limit=1)
    if not module:
        return
    installed = env['res.lang'].get_installed()
    codes = [code for code, _name in installed if code != 'en_US']
    if not codes:
        _logger.info('aos_construction_ext: no translated language '
                     'installed; nothing to reload.')
        return
    # overwrite=True is the whole point: the English the upgrade just
    # reflected is what would otherwise be kept.
    module.with_context(overwrite=True)._update_translations(filter_lang=codes)
    _logger.info('aos_construction_ext: reloaded translations for %s.',
                 ', '.join(codes))
