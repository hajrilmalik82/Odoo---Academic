from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCampusAnalyticsDashboard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.faculty = cls.env['academic.faculty'].create({
            'name': 'Analytics Faculty',
            'code': 'ANF',
        })
        cls.other_faculty = cls.env['academic.faculty'].create({
            'name': 'Other Analytics Faculty',
            'code': 'OAF',
        })
        cls.program = cls.env['academic.program'].create({
            'name': 'Analytics Program',
            'code': 'ANP',
            'faculty_id': cls.faculty.id,
        })
        cls.other_program = cls.env['academic.program'].create({
            'name': 'Other Analytics Program',
            'code': 'OAP',
            'faculty_id': cls.other_faculty.id,
        })
        cls.year = cls.env['academic.year'].create({
            'name': '2031/2032 Odd Analytics',
            'term_type': 'odd',
            'krs_start_date': date(2031, 8, 15),
            'krs_end_date': date(2031, 9, 15),
        })
        cls.building = cls.env['campus.building'].create({
            'name': 'Analytics Hall',
            'code': 'ANH',
        })
        cls.room = cls.env['campus.room'].create({
            'name': 'AN-101',
            'building_id': cls.building.id,
            'capacity': 1,
        })
        cls.subject = cls.env['academic.subject'].create({
            'name': 'Data Engineering',
            'code': 'ANDE101',
            'credits': 3,
            'program_id': cls.program.id,
            'term_type': 'odd',
        })
        cls.lecturer = cls.env['hr.employee'].create({
            'name': 'Dr. Analytics Lecturer',
        })
        cls.klass = cls.env['academic.class'].create({
            'subject_id': cls.subject.id,
            'academic_year_id': cls.year.id,
            'start_date': date(2031, 9, 1),
        })
        cls.schedule = cls.env['academic.class.schedule'].create({
            'class_id': cls.klass.id,
            'class_code': 'A',
            'day_of_week': '0',
            'start_time': 9.0,
            'end_time': 11.0,
            'room_id': cls.room.id,
            'lecturer_id': cls.lecturer.id,
        })

        cls.student_active = cls.env['res.partner'].create({
            'name': 'Analytics Active Student',
            'is_student': True,
            'nim': 'AN2031001',
            'program_id': cls.program.id,
            'student_status': 'active',
            'academic_advisor_id': cls.lecturer.id,
        })
        cls.student_grad = cls.env['res.partner'].create({
            'name': 'Analytics Graduated Student',
            'is_student': True,
            'nim': 'AN2031002',
            'program_id': cls.program.id,
            'student_status': 'graduated',
            'academic_advisor_id': cls.lecturer.id,
        })

        cls.krs = cls.env['academic.krs'].create({
            'student_id': cls.student_active.id,
            'academic_year_id': cls.year.id,
            'line_ids': [Command.create({
                'subject_id': cls.subject.id,
                'schedule_id': cls.schedule.id,
            })],
        })
        cls.krs.action_submit()

        group_admin = cls.env.ref('campus_core.group_campus_administrator')
        group_lecturer = cls.env.ref('campus_core.group_campus_lecturer')
        group_portal = cls.env.ref('base.group_portal')
        group_internal = cls.env.ref('base.group_user')

        cls.admin_user = cls.env['res.users'].create({
            'name': 'Analytics Admin',
            'login': 'analytics_admin_test',
            'email': 'analytics_admin@test.local',
            'group_ids': [Command.set([group_internal.id, group_admin.id])],
        })
        cls.lecturer_user = cls.env['res.users'].create({
            'name': 'Analytics Lecturer User',
            'login': 'analytics_lecturer_test',
            'email': 'analytics_lecturer@test.local',
            'group_ids': [Command.set([group_internal.id, group_lecturer.id])],
        })
        cls.portal_user = cls.env['res.users'].create({
            'name': 'Analytics Portal User',
            'login': 'analytics_portal_test',
            'email': 'analytics_portal@test.local',
            'group_ids': [Command.set([group_portal.id])],
        })

    def test_access_control_denies_non_staff_users(self):
        Dashboard = self.env['campus.analytics.dashboard']
        with self.assertRaises(AccessError):
            Dashboard.with_user(self.portal_user).get_dashboard_data()
        with self.assertRaises(AccessError):
            Dashboard.with_user(self.lecturer_user).get_dashboard_data()

    def test_admin_metrics_and_filters(self):
        Dashboard = self.env['campus.analytics.dashboard'].with_user(self.admin_user)
        data = Dashboard.get_dashboard_data(
            academic_year_id=self.year.id,
            faculty_id=self.faculty.id,
            program_id=self.program.id,
        )

        self.assertEqual(data['filters']['academic_year_id'], self.year.id)
        self.assertEqual(data['filters']['faculty_id'], self.faculty.id)
        self.assertEqual(data['filters']['program_id'], self.program.id)

        self.assertEqual(data['students']['active'], 1)
        self.assertEqual(data['students']['graduated'], 1)
        self.assertEqual(data['students']['total'], 2)

        self.assertEqual(data['krs']['total'], 1)
        self.assertEqual(data['krs']['pending_review'], 1)
        self.assertEqual(data['krs']['approved_or_locked'], 0)

        # Room capacity is 1 and 1 submitted KRS occupies it -> 100% full watchlist
        self.assertEqual(data['schedules']['total_sections'], 1)
        self.assertEqual(data['schedules']['total_enrolled'], 1)
        self.assertEqual(data['schedules']['total_capacity'], 1)
        self.assertEqual(data['schedules']['avg_occupancy_pct'], 100.0)
        self.assertEqual(len(data['schedules']['near_full_sections']), 1)
        self.assertEqual(data['schedules']['lecturer_load'][0]['id'], self.lecturer.id)
        self.assertEqual(data['schedules']['lecturer_load'][0]['section_count'], 1)

    def test_invalid_and_conflicting_filters_are_sanitized(self):
        Dashboard = self.env['campus.analytics.dashboard'].with_user(self.admin_user)
        # Overflow int4 IDs must not raise psycopg2 DataError
        data = Dashboard.get_dashboard_data(
            academic_year_id=9999999999999,
            faculty_id='invalid',
            program_id=-5,
        )
        self.assertFalse(data['filters']['academic_year_id'])
        self.assertFalse(data['filters']['faculty_id'])
        self.assertFalse(data['filters']['program_id'])

        # Conflicting faculty + program clears the stale program filter
        conflict = Dashboard.get_dashboard_data(
            academic_year_id=self.year.id,
            faculty_id=self.faculty.id,
            program_id=self.other_program.id,
        )
        self.assertEqual(conflict['filters']['faculty_id'], self.faculty.id)
        self.assertFalse(conflict['filters']['program_id'])

    def test_optional_module_flags_match_registry(self):
        Dashboard = self.env['campus.analytics.dashboard'].with_user(self.admin_user)
        # Initial load with default arguments (academic_year_id=None) must succeed
        initial = Dashboard.get_dashboard_data()
        self.assertTrue(initial['filters']['academic_year_id'])
        self.assertEqual(initial['pmb']['installed'], 'campus.admission' in self.env)
        self.assertEqual(initial['thesis']['installed'], 'campus.thesis' in self.env)
