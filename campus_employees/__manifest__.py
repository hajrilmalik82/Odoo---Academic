{
    'name': 'Campus Employees',
    'version': '19.0.1.0.0',
    'summary': 'Academic Profile for Employees (Lecturers)',
    'description': 'Extends HR Employee to include academic profiles and integrates with Campus Core.',
    'category': 'Education',
    'author': 'Hajril Malik',
    'depends': ['hr', 'campus_core'],
    'data': [
        'security/campus_security.xml',
        'security/ir.model.access.csv',
        'report/report_krs_templates.xml',
        'wizard/assign_advisee_views.xml',
        'views/hr_employee_views.xml',
        'views/hr_job_views.xml',
        'views/menus.xml',
    ],
    'demo': [
        'demo/campus_demo_roles.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'assets': {
        'web.assets_tests': [
            'campus_employees/static/tests/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
