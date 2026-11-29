{
    'name': 'Campus Website',
    'version': '19.0.1.0.0',
    'summary': 'Public site and user documentation for the campus suite',
    'description': """
        Production public website layer for the Campus Academic SIAKAD suite:
        - Clean university copyright bar respecting Website Builder settings
        - Complete multi-module user guide on '/' without forcing backend modules
          (campus_employees, campus_pmb, campus_thesis, campus_portal) to depend
          on campus_website
        - Automatic Indonesian language availability on websites while preserving
          English as default
    """,
    'category': 'Education',
    'author': 'Hajril Malik',
    'depends': ['campus_core', 'website'],
    'data': [
        'data/website_configurator_bypass.xml',
        'views/website_homepage_core.xml',
        'views/website_homepage_employees.xml',
        'views/website_homepage_pmb.xml',
        'views/website_homepage_portal.xml',
        'views/website_homepage_thesis.xml',
        'views/website_layout_core.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'campus_website/static/src/scss/campus_website.scss',
        ],
        'web.assets_tests': [
            'campus_website/static/tests/**/*',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
