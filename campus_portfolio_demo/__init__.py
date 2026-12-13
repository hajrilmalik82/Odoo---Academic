from . import models


_DEMO_PARAM_KEYS = (
    'campus_portfolio_demo.show_demo_login',
    'campus_portfolio_demo.demo_login_email',
    'campus_portfolio_demo.demo_login_password',
)


def uninstall_hook(env):
    """Remove portfolio demo login parameters when the demo module is uninstalled."""
    env['ir.config_parameter'].sudo().search([('key', 'in', _DEMO_PARAM_KEYS)]).unlink()
