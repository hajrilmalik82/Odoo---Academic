from odoo.tests.common import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestCampusSite(HttpCase):
    """Production public website checks: guide tabs, clean chrome, and menu localization."""

    def test_the_homepage_renders_all_documentation_tabs(self):
        response = self.url_open('/')
        self.assertEqual(response.status_code, 200)
        for tab_id in ('tab-core', 'tab-employee', 'tab-pmb', 'tab-portal', 'tab-thesis'):
            with self.subTest(tab=tab_id):
                self.assertIn(tab_id, response.text)

    def test_the_homepage_keeps_an_editor_drop_zone(self):
        html = self.url_open('/').text
        self.assertIn('oe_structure_campus_homepage_top', html)
        self.assertIn('oe_structure_campus_homepage_bottom', html)
        self.assertIn(self.env.company.name, html)

    def test_production_login_page_is_clean_without_demo_credentials(self):
        if 'campus_portfolio_demo' in self.env['ir.module.module']._installed():
            self.skipTest("campus_portfolio_demo is installed on this database")
        resp = self.url_open('/web/login')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('portfolio-demo-box', resp.text)
        self.assertNotIn('admincampus@gmail.com', resp.text)

    def test_the_main_menu_is_renamed_on_every_website_and_restored_on_uninstall(self):
        from odoo.addons.campus_website import post_init_hook, uninstall_hook

        menus = self.env['website.menu'].search([('url', '=', '/')])
        self.assertTrue(menus)
        for menu in menus:
            with self.subTest(website=menu.website_id.name or 'template'):
                self.assertEqual(menu.name, 'Guide')

        uninstall_hook(self.env)
        menus.invalidate_recordset()
        for menu in menus:
            self.assertEqual(menu.name, 'Home')

        post_init_hook(self.env)
        menus.invalidate_recordset()
        for menu in menus:
            self.assertEqual(menu.name, 'Guide')

    def test_the_main_menu_carries_its_indonesian_label(self):
        menus = self.env['website.menu'].search([('url', '=', '/')])
        self.assertTrue(menus)
        for menu in menus:
            with self.subTest(website=menu.website_id.name or 'template'):
                self.assertEqual(menu.with_context(lang='id_ID').name, 'Panduan')

    def test_every_website_offers_indonesian_without_defaulting_to_it(self):
        for website in self.env['website'].search([]):
            with self.subTest(website=website.name):
                codes = website.language_ids.mapped('code')
                self.assertIn('id_ID', codes)
                self.assertIn('en_US', codes)
                self.assertEqual(website.default_lang_id.code, 'en_US')

    def test_the_configurator_is_marked_done(self):
        for website in self.env['website'].search([]):
            with self.subTest(website=website.name):
                self.assertTrue(website.configurator_done)

    def test_the_footer_preserves_language_selector_and_indonesian_route_renders(self):
        resp_en = self.url_open('/')
        self.assertEqual(resp_en.status_code, 200)
        self.assertIn('data-name="Copyright"', resp_en.text)
        self.assertIn('js_language_selector', resp_en.text)
        resp_id = self.url_open('/id/')
        self.assertEqual(resp_id.status_code, 200)

    def test_uninstall_hook_preserves_custom_admin_renamed_menu(self):
        from odoo.addons.campus_website import uninstall_hook

        menu = self.env['website.menu'].search([('url', '=', '/')], limit=1)
        self.assertTrue(menu)
        menu.with_context(lang='en_US').write({'name': 'Portal'})
        uninstall_hook(self.env)
        menu.invalidate_recordset()
        self.assertEqual(menu.with_context(lang='en_US').name, 'Portal')
