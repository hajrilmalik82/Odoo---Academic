from odoo import api, models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @api.model
    def _get_portfolio_demo_login_context(self):
        """Return safe demo-login sidebar parameters (fail-closed and never for system admins)."""
        icp = self.env['ir.config_parameter'].sudo()
        enabled = (icp.get_param('campus_portfolio_demo.show_demo_login') or '').strip().lower() in (
            '1', 'true', 'yes',
        )
        demo_email = (icp.get_param('campus_portfolio_demo.demo_login_email') or '').strip()
        demo_password = icp.get_param('campus_portfolio_demo.demo_login_password') or ''
        if not (enabled and demo_email and demo_password):
            return {'show': False, 'email': '', 'password': ''}

        # Never expose a base.group_system superuser account on the public login page.
        target_user = self.env['res.users'].sudo().search([('login', '=ilike', demo_email)], limit=1)
        if target_user and target_user.has_group('base.group_system'):
            return {'show': False, 'email': '', 'password': ''}

        return {'show': True, 'email': demo_email, 'password': demo_password}
