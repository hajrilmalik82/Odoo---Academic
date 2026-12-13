import logging

from odoo import Command

_logger = logging.getLogger(__name__)

CAMPUS_LANG = 'id_ID'

MAIN_MENU_LABEL = 'Guide'
MAIN_MENU_LABEL_ID = 'Panduan'
STOCK_MENU_LABEL = 'Home'
STOCK_MENU_LABEL_ID = 'Beranda'


def _offer_indonesian(env):
    """Add Indonesian to every site without making it the default."""
    lang = env['res.lang']._activate_lang(CAMPUS_LANG)
    if not lang:
        _logger.warning("Could not activate %s; the site stays English-only.", CAMPUS_LANG)
        return lang

    websites = env['website'].sudo().search([])
    if websites:
        websites.write({'language_ids': [Command.link(lang.id)]})
        _logger.info("Added %s to %d website(s).", CAMPUS_LANG, len(websites))
    return lang


def _label_main_menu(env, with_indonesian):
    """Rename stock '/' menus ('Home') to 'Guide' / 'Panduan', preserving custom labels."""
    menus = env['website.menu'].sudo().search([('url', '=', '/')])
    if not menus:
        return
    stock_menus = menus.filtered(
        lambda m: (m.with_context(lang='en_US').name or '') in ('', STOCK_MENU_LABEL, MAIN_MENU_LABEL)
    )
    if not stock_menus:
        return
    stock_menus.with_context(lang='en_US').write({'name': MAIN_MENU_LABEL})
    if with_indonesian:
        for menu in stock_menus:
            menu.update_field_translations('name', {CAMPUS_LANG: MAIN_MENU_LABEL_ID})
    _logger.info("Labelled %d main menu(s) as %s.", len(stock_menus), MAIN_MENU_LABEL)


def post_init_hook(env):
    """Install-time website configurator bypass, language, and guide menu setup."""
    websites = env['website'].sudo().search([('configurator_done', '=', False)])
    if websites:
        websites.write({'configurator_done': True})
    lang = _offer_indonesian(env)
    _label_main_menu(env, with_indonesian=bool(lang))


def uninstall_hook(env):
    """Restore '/' menus that still carry the Campus Website label back to stock."""
    menus = env['website.menu'].sudo().search([('url', '=', '/')])
    if not menus:
        return
    has_id = bool(env['res.lang'].sudo().search([('code', '=', CAMPUS_LANG), ('active', '=', True)], limit=1))
    for menu in menus:
        if menu.with_context(lang='en_US').name == MAIN_MENU_LABEL:
            menu.with_context(lang='en_US').write({'name': STOCK_MENU_LABEL})
        if has_id and menu.with_context(lang=CAMPUS_LANG).name == MAIN_MENU_LABEL_ID:
            menu.update_field_translations('name', {CAMPUS_LANG: STOCK_MENU_LABEL_ID})
