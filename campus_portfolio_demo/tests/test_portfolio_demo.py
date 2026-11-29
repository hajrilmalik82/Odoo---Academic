from odoo.tests.common import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestPortfolioDemo(HttpCase):
    """Verify the optional portfolio showcase module stays fail-closed without demo params."""

    def test_login_panel_requires_explicit_params_and_has_no_hardcoded_fallback(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.search([('key', '=like', 'campus_portfolio_demo.%')]).unlink()

        closed = self.url_open('/web/login')
        self.assertEqual(closed.status_code, 200)
        self.assertNotIn('portfolio-demo-box', closed.text)

        icp.set_param('campus_portfolio_demo.show_demo_login', '1')
        no_creds = self.url_open('/web/login')
        self.assertNotIn('portfolio-demo-box', no_creds.text)

        icp.set_param('campus_portfolio_demo.demo_login_email', 'admin@kampus.test')
        icp.set_param('campus_portfolio_demo.demo_login_password', 'demo123')
        opened = self.url_open('/web/login')
        self.assertEqual(opened.status_code, 200)
        self.assertIn('portfolio-demo-box', opened.text)
        self.assertIn('admin@kampus.test', opened.text)
