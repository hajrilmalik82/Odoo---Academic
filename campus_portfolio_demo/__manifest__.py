{
    'name': 'Campus Portfolio Demo Showcase',
    'version': '19.0.1.0.0',
    'summary': 'Optional portfolio reviewer login sidebar, showcase footer, and WhatsApp link helper',
    'description': """
        Optional showcase layer separated from production campus_website:
        - Portfolio developer attribution footer
        - Fail-closed reviewer quick-login sidebar (enabled only when demo data
          or explicit system parameters are configured, with zero hardcoded
          plaintext password fallbacks in templates)
        - Reversible header WhatsApp tel: link helper with cleanup for Website Builder
    """,
    'category': 'Education',
    'author': 'Hajril Malik',
    'depends': ['campus_core', 'campus_website'],
    'data': [
        'views/portfolio_footer_templates.xml',
        'views/portfolio_login_templates.xml',
    ],
    'demo': [
        'demo/portfolio_demo_data.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'campus_portfolio_demo/static/src/scss/portfolio_demo.scss',
            'campus_portfolio_demo/static/src/js/portfolio_demo.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'uninstall_hook': 'uninstall_hook',
    'license': 'LGPL-3',
}
