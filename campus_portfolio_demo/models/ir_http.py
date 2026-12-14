from odoo import api, models
from odoo.tools import str2bool


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @api.model
    def _get_portfolio_demo_login_context(self):
        """Return safe demo-login sidebar parameters (fail-closed and never for system admins)."""
        icp = self.env['ir.config_parameter'].sudo()
        raw_show = (icp.get_param('campus_portfolio_demo.show_demo_login') or '').strip()
        try:
            enabled = str2bool(raw_show, default=False)
        except ValueError:
            enabled = False
        demo_email = (icp.get_param('campus_portfolio_demo.demo_login_email') or '').strip()
        demo_password = icp.get_param('campus_portfolio_demo.demo_login_password') or ''
        if not (enabled and demo_email and demo_password):
            return {'show': False, 'email': '', 'password': ''}

        # Fail closed if the configured demo user does not exist, is archived,
        # or holds system/access-rights administration privileges.
        escaped_email = demo_email.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        candidates = self.env['res.users'].sudo().search([('login', '=ilike', escaped_email)])
        target_user = candidates.filtered(lambda u: (u.login or '').lower() == demo_email.lower())[:1]
        if (
            not target_user
            or target_user.has_group('base.group_system')
            or target_user.has_group('base.group_erp_manager')
        ):
            return {'show': False, 'email': '', 'password': ''}

        return {'show': True, 'email': demo_email, 'password': demo_password}
