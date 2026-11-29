{
    'name': 'Campus PMB (Student Admission)',
    'version': '19.0.1.0.0',
    'summary': 'Penerimaan Mahasiswa Baru (PMB)',
    'description': """
        This module manages new student admissions.
        When a candidate is passed, the system automatically creates their
        Partner profile and Portal User account.
    """,
    'category': 'Education',
    'author': 'Hajril Malik',
    'depends': ['mail', 'hr', 'auth_signup', 'portal', 'campus_core', 'campus_employees'],
    'data': [
        'security/pmb_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/mail_activity_type_data.xml',
        'data/admission_requirement_data.xml',
        'data/admission_fee_data.xml',
        'views/hr_employee_views.xml',
        'views/res_partner_views.xml',
        'views/admission_views.xml',
        'views/admission_requirement_views.xml',
        'views/admission_fee_views.xml',
    ],
    'demo': [
        'demo/campus_demo_admissions.xml',
    ],
    'assets': {
        'web.assets_tests': [
            'campus_pmb/static/tests/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
