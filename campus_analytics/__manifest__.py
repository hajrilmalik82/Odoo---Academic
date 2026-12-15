{
    'name': 'Campus Analytics & Executive Dashboard',
    'version': '19.0.1.0.0',
    'summary': 'Executive KPI Dashboard for Academic Operations, Enrollment, Occupancy & Outcomes',
    'description': (
        'Interactive OWL 2 executive dashboard for university leadership and academic staff. '
        'Aggregates students, CGPA distribution, KRS workflow, class room occupancy, '
        'lecturer teaching load, and optional PMB admissions & thesis progress.'
    ),
    'category': 'Education',
    'author': 'Hajril Malik',
    'depends': ['campus_core', 'web'],
    'data': [
        'views/campus_analytics_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'campus_analytics/static/src/dashboard/campus_dashboard.scss',
            'campus_analytics/static/src/dashboard/campus_dashboard.xml',
            'campus_analytics/static/src/dashboard/campus_dashboard.js',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
