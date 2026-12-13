from . import models


_DEMO_PARAM_KEYS = (
    'campus_portfolio_demo.show_demo_login',
    'campus_portfolio_demo.demo_login_email',
    'campus_portfolio_demo.demo_login_password',
)


def uninstall_hook(env):
    """Remove portfolio demo login parameters and deactivate the demo user on uninstall."""
    env['ir.config_parameter'].sudo().search([('key', 'in', _DEMO_PARAM_KEYS)]).unlink()
    demo_user = env.ref('campus_portfolio_demo.demo_user_portfolio_admin', raise_if_not_found=False)
    if demo_user and demo_user.active:
        demo_user.sudo().write({'active': False})
