from odoo import Command
from odoo.tests.common import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestPortfolioDemo(HttpCase):
    """Verify the optional portfolio showcase module stays fail-closed and blocks privileged users."""

    def test_login_panel_requires_valid_non_system_user_and_stays_fail_closed(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.search([('key', '=like', 'campus_portfolio_demo.%')]).unlink()

        closed = self.url_open('/web/login')
        self.assertEqual(closed.status_code, 200)
        self.assertNotIn('portfolio-demo-box', closed.text)

        icp.set_param('campus_portfolio_demo.show_demo_login', '1')
        no_creds = self.url_open('/web/login')
        self.assertNotIn('portfolio-demo-box', no_creds.text)

        # Non-existent demo user must stay fail-closed (never leak plaintext password)
        icp.set_param('campus_portfolio_demo.demo_login_email', 'zz.missing.demo@kampus.test')
        icp.set_param('campus_portfolio_demo.demo_login_password', 'demo123')
        missing_resp = self.url_open('/web/login')
        self.assertNotIn('portfolio-demo-box', missing_resp.text)

        # System / ERP Manager accounts must never be exposed on the login sidebar
        erp_mgr = self.env['res.users'].sudo().create({
            'name': 'ZZTEST ERP Manager Demo',
            'login': 'zz.erp.mgr.demo@kampus.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('base.group_erp_manager').id,
            ])],
        })
        icp.set_param('campus_portfolio_demo.demo_login_email', erp_mgr.login)
        mgr_resp = self.url_open('/web/login')
        self.assertNotIn('portfolio-demo-box', mgr_resp.text)

        # Regular Campus Admin (non-system, non-ERP-manager) demo user is allowed
        campus_demo = self.env['res.users'].sudo().create({
            'name': 'ZZTEST Campus Demo Reviewer',
            'login': 'zz.campus.demo@kampus.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('campus_core.group_campus_administrator').id,
            ])],
        })
        icp.set_param('campus_portfolio_demo.demo_login_email', campus_demo.login)
        opened = self.url_open('/web/login')
        self.assertEqual(opened.status_code, 200)
        self.assertIn('portfolio-demo-box', opened.text)
        self.assertIn(campus_demo.login, opened.text)
