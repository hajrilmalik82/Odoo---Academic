from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import tagged

from .common import TAG, CampusCommon


@tagged('post_install', '-at_install')
class TestCampusSecurity(CampusCommon):
    """Who may see and change what. Each test pins one hole the audit found."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lecturer_group = cls.env.ref('campus_core.group_campus_lecturer')
        cls.admin_group = cls.env.ref('campus_core.group_campus_administrator')
        cls.internal_group = cls.env.ref('base.group_user')

        cls.lecturer_user = cls.env['res.users'].create({
            'name': 'Dosen Lain', 'login': 'dosen.lain.test',
            'group_ids': [Command.set([cls.internal_group.id, cls.lecturer_group.id])],
        })
        cls.portal_user = cls.env['res.users'].create({
            'name': 'Budi Santoso', 'login': 'budi.test',
            'partner_id': cls.student.id,
            'group_ids': [Command.set([cls.env.ref('base.group_portal').id])],
        })

    def test_portal_cannot_write_its_own_krs(self):
        """Read-only by ACL: the portal controller mutates with sudo instead.

        While portal users held write access they could call write({'state':
        'submitted'}) over /web/dataset/call_kw and skip every submission rule.
        """
        krs = self._make_krs()
        self.assertTrue(krs.with_user(self.portal_user).has_access('read'))
        self.assertFalse(krs.with_user(self.portal_user).has_access('write'))
        with self.assertRaises(AccessError):
            krs.with_user(self.portal_user).write({'state': 'submitted'})

    def test_portal_sees_only_its_own_krs(self):
        other_student = self.env['res.partner'].create({
            'name': 'Citra', 'is_student': True, 'student_status': 'active',
            'program_id': self.program.id,
        })
        mine = self._make_krs()
        self._make_krs(student=other_student)
        visible = self.env['academic.krs'].with_user(self.portal_user).search([])
        self.assertEqual(visible, mine)

    def test_lecturer_sees_only_their_own_advisees(self):
        """A lecturer used to read and write every KRS in the university."""
        krs = self._make_krs()
        visible = self.env['academic.krs'].with_user(self.lecturer_user).search([])
        self.assertNotIn(krs, visible, "not this lecturer's advisee")

        self.advisor.user_id = self.lecturer_user
        self.student.invalidate_recordset()
        visible = self.env['academic.krs'].with_user(self.lecturer_user).search([])
        self.assertIn(krs, visible, "their own advisee must be visible")

    def test_administrator_sees_every_grade_line(self):
        """group_campus_administrator implies the lecturer group, so without an
        admin rule of its own the lecturer rule narrowed administrators to the
        classes they personally teach, which is usually none."""
        krs = self._make_krs()
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        admin = self.env['res.users'].create({
            'name': '%s Pure Campus Admin' % TAG,
            'login': 'zz.pure.campus.admin.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_administrator').id,
            ])],
        })
        total = self.env['academic.khs.line'].sudo().search_count([])
        visible = self.env['academic.khs.line'].with_user(admin).search_count([])
        self.assertEqual(visible, total)

    def test_lecturer_cannot_edit_arbitrary_contacts(self):
        vendor = self.env['res.partner'].create({'name': 'Vendor ATK'})
        self.assertFalse(vendor.with_user(self.lecturer_user).has_access('write'))

    def test_academic_staff_cannot_delete_contacts(self):
        staff_user = self.env['res.users'].create({
            'name': 'Staf TU', 'login': 'staf.tu.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        vendor = self.env['res.partner'].create({'name': 'Vendor ATK'})
        self.assertFalse(vendor.with_user(staff_user).has_access('unlink'))

    def test_prerequisite_cycle_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.subject_a.prerequisite_ids = self.subject_a

    def test_non_advisor_lecturer_cannot_reject_or_request_revision(self):
        other_lecturer_user = self.env['res.users'].create({
            'name': 'Dosen Penguji', 'login': 'dosen.penguji.test',
            'group_ids': [Command.set([self.internal_group.id, self.lecturer_group.id])],
        })
        self.advisor.user_id = self.lecturer_user
        krs = self._make_krs()
        krs.action_submit()
        with self.assertRaises(AccessError):
            krs.with_user(other_lecturer_user).action_request_revision()
        with self.assertRaises(AccessError):
            krs.with_user(other_lecturer_user).action_reject()
        with self.assertRaises(AccessError):
            krs.with_user(other_lecturer_user).write({'state': 'rejected'})

    def test_advisor_can_read_advisee_khs_lines_not_write(self):
        self.advisor.user_id = self.lecturer_user
        krs = self._make_krs()
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        khs_lines = self.env['academic.khs.line'].with_user(self.lecturer_user).search([
            ('khs_id.student_id', '=', self.student.id),
        ])
        self.assertEqual(len(khs_lines), 1)
        with self.assertRaises(AccessError):
            khs_lines.with_user(self.lecturer_user).write({'numeric_grade': 95.0})

    def test_teaching_lecturer_can_grade_via_khs_form_and_not_edit_header(self):
        self.schedule.lecturer_id = self.advisor
        self.advisor.user_id = self.lecturer_user
        krs = self._make_krs()
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        khs = self.env['academic.khs'].with_user(self.lecturer_user).search([
            ('student_id', '=', self.student.id),
            ('academic_year_id', '=', self.year.id),
        ], limit=1)
        self.assertTrue(khs)
        arch = khs.get_view(self.env.ref('campus_core.view_academic_khs_form').id, 'form')['arch']
        self.assertNotIn('edit="False"', arch)

        line = khs.line_ids[:1]
        khs.with_user(self.lecturer_user).write({'line_ids': [Command.update(line.id, {'numeric_grade': 85.0})]})
        self.assertEqual(line.numeric_grade, 85.0)
        self.assertTrue(line.is_graded)
        self.assertGreater(khs.term_gpa, 0.0)

        with self.assertRaises(AccessError):
            khs.with_user(self.lecturer_user).write({'name': 'HACK'})
        with self.assertRaises(AccessError):
            khs.with_user(self.lecturer_user).write({'line_ids': [Command.delete(line.id)]})

    def test_lecturer_can_read_course_packages_and_cannot_spoof_khs_credits(self):
        package = self.env['academic.course.package'].create({
            'name': 'Paket Test ACL', 'program_id': self.program.id,
            'academic_year_id': self.year.id, 'semester': '1',
            'line_ids': [Command.create({'subject_id': self.subject_a.id})],
        })
        self.assertEqual(
            self.env['academic.course.package'].with_user(self.lecturer_user).search([('id', '=', package.id)]),
            package,
        )
        self.schedule.lecturer_id = self.advisor
        self.advisor.user_id = self.lecturer_user
        krs = self._make_krs()
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        line = self.env['academic.khs.line'].search([('khs_id.student_id', '=', self.student.id)], limit=1)
        with self.assertRaises(AccessError):
            line.with_user(self.lecturer_user).write({'credits': 99})

    def test_krs_line_move_and_credit_override_guards(self):
        frozen_krs = self._make_krs()
        frozen_krs.action_submit()
        other_student = self.env['res.partner'].create({
            'name': 'Mahasiswa Lain KRS', 'is_student': True, 'student_status': 'active',
            'program_id': self.program.id, 'academic_advisor_id': self.advisor.id,
        })
        draft_krs = self.env['academic.krs'].create({
            'student_id': other_student.id, 'academic_year_id': self.year.id,
            'line_ids': [Command.create({'subject_id': self.subject_b.id})],
        })
        staff_user = self.env['res.users'].create({
            'name': 'Staf Guard', 'login': 'staf.guard.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        if 'campus.jurisdiction' in self.env:
            staff_emp = self.env['hr.employee'].create({
                'name': 'Staf Guard',
                'academic_role': 'academic',
                'user_id': staff_user.id,
            })
            self.env['campus.jurisdiction'].create({
                'employee_id': staff_emp.id,
                'scope': 'academic',
                'all_faculties': True,
                'all_programs': True,
            })
        with self.assertRaises(ValidationError):
            draft_krs.line_ids.with_user(staff_user).write({'krs_id': frozen_krs.id})
        with self.assertRaises(AccessError):
            draft_krs.line_ids.with_user(staff_user).write({'credits': 99})

    def test_plain_internal_user_can_open_student_and_company_contacts(self):
        """An internal user without campus roles must open Contacts without AccessError."""
        accountant = self.env['res.users'].create({
            'name': 'Akuntan Test', 'login': 'akuntan.sec.test',
            'group_ids': [Command.set([self.internal_group.id])],
        })
        company_contact = self.env['res.partner'].create({
            'name': 'PT Mitra Kampus', 'is_company': True,
        })
        for partner in (self.student, company_contact):
            with self.subTest(partner=partner.name):
                arch, values = self._open_form_as(
                    partner, accountant, 'base.view_partner_form',
                )
                self.assertEqual(values['name'], partner.name)
                self.assertNotIn('krs_count', arch)
                self.assertNotIn('khs_count', arch)
                self.assertNotIn('program_id', arch)
                self.assertEqual(partner.with_user(accountant).krs_count, 0)
                self.assertEqual(partner.with_user(accountant).khs_count, 0)

    def test_lecturer_can_read_rooms_and_buildings_and_cannot_inject_foreign_sessions(self):
        self.assertTrue(self.room.with_user(self.lecturer_user).has_access('read'))
        self.assertTrue(self.building.with_user(self.lecturer_user).has_access('read'))
        emp_vals = {
            'name': 'ZZTEST Dosen Lain Session',
            'user_id': self.lecturer_user.id,
        }
        if 'academic_role' in self.env['hr.employee']._fields:
            emp_vals.update({
                'academic_role': 'lecturer',
                'faculty_id': self.faculty.id,
                'program_id': self.program.id,
            })
        foreign_emp = self.env['hr.employee'].create(emp_vals)
        with self.assertRaises(AccessError):
            self.env['academic.class.session'].with_user(self.lecturer_user).create({
                'name': 'Injected Session',
                'class_id': self.klass.id,
                'start_datetime': '2026-09-01 08:00:00',
                'end_datetime': '2026-09-01 10:00:00',
                'room_id': self.room.id,
                'lecturer_id': foreign_emp.id,
            })

    def test_computed_totals_and_direct_lock_are_protected(self):
        krs = self._make_krs()
        with self.assertRaises(ValidationError):
            self.env['academic.krs'].create({
                'student_id': self.student.id,
                'academic_year_id': self.year_next.id,
                'state': 'approved',
            })
        krs.action_submit()
        krs.action_approve()
        with self.assertRaises(ValidationError):
            krs.write({'state': 'locked'})
        krs.action_lock()
        khs = self.env['academic.khs'].search([
            ('student_id', '=', self.student.id),
            ('academic_year_id', '=', self.year.id),
        ], limit=1)
        staff_user = self.env['res.users'].create({
            'name': 'ZZTEST Staf Computed', 'login': 'zz.staf.computed.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        if 'campus.jurisdiction' in self.env:
            staff_emp = self.env['hr.employee'].create({
                'name': 'ZZTEST Staf Computed Emp',
                'academic_role': 'academic',
                'user_id': staff_user.id,
            })
            self.env['campus.jurisdiction'].create({
                'employee_id': staff_emp.id,
                'scope': 'academic',
                'all_faculties': True,
                'all_programs': True,
            })
        with self.assertRaises(AccessError):
            khs.with_user(staff_user).write({'term_gpa': 4.0})
        with self.assertRaises(AccessError):
            khs.line_ids[:1].with_user(staff_user).write({'letter_grade': 'A'})
        with self.assertRaises(AccessError):
            self.student.with_user(staff_user).write({'cgpa': 4.0})
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(staff_user).create({
                'name': '%s Mahasiswa CGPA Palsu' % TAG,
                'is_student': True,
                'program_id': self.program.id,
                'cgpa': 4.0,
            })
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(staff_user).create({
                'name': '%s Mahasiswa SKS Palsu' % TAG,
                'is_student': True,
                'program_id': self.program.id,
                'graded_credits': 144,
            })

        # Moving a KHS line into a locked KHS or another student's KHS must be blocked
        krs_retake = self._make_krs(year=self.year_retake, schedules=self.schedule_retake)
        krs_retake.action_submit()
        krs_retake.action_approve()
        krs_retake.action_lock()
        locked_khs = self.env['academic.khs'].search([
            ('student_id', '=', self.student.id),
            ('academic_year_id', '=', self.year_retake.id),
        ], limit=1)
        locked_khs.action_lock_khs()
        with self.assertRaises(ValidationError):
            khs.line_ids[:1].with_user(staff_user).write({'khs_id': locked_khs.id})

        other_student = self.env['res.partner'].create({
            'name': '%s Mahasiswa KHS Lain' % TAG,
            'is_student': True,
            'student_status': 'active',
            'program_id': self.program.id,
            'academic_advisor_id': self.advisor.id,
        })
        other_krs = self._make_krs(student=other_student, year=self.year_retake, schedules=self.schedule_retake)
        other_krs.action_submit()
        other_krs.action_approve()
        other_krs.action_lock()
        other_khs = self.env['academic.khs'].search([
            ('student_id', '=', other_student.id),
            ('academic_year_id', '=', self.year_retake.id),
        ], limit=1)
        with self.assertRaises(AccessError):
            khs.line_ids[:1].with_user(staff_user).write({'khs_id': other_khs.id})

    def test_staff_and_lecturer_master_data_boundaries(self):
        """Staff TU is read-only on curriculum/policy master data; lecturers cannot alter master data."""
        staff_user = self.env['res.users'].create({
            'name': '%s Staf Master ACL' % TAG,
            'login': 'zz.staf.master.acl.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        for model_name in ('academic.subject', 'academic.credit.limit', 'academic.grade.scale'):
            Model = self.env[model_name].with_user(staff_user)
            self.assertTrue(Model.has_access('read'), "%s should be readable by staff" % model_name)
            self.assertFalse(Model.has_access('write'), "%s must be read-only for staff" % model_name)
            self.assertFalse(Model.has_access('create'), "%s must not be creatable by staff" % model_name)
        for model_name in ('academic.faculty', 'academic.program', 'academic.subject'):
            Model = self.env[model_name].with_user(self.lecturer_user)
            self.assertFalse(Model.has_access('write'), "%s must not be writable by lecturer" % model_name)
            self.assertFalse(Model.has_access('create'), "%s must not be creatable by lecturer" % model_name)

    def test_academic_staff_partner_write_and_create_rules(self):
        """Academic staff can edit students & own profile, but cannot edit/create non-student contacts."""
        staff_user = self.env['res.users'].create({
            'name': '%s Staf Partner Rule' % TAG,
            'login': 'zz.staf.partner.rule.test',
            'group_ids': [Command.set([
                self.internal_group.id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        if 'campus.jurisdiction' in self.env:
            staff_emp = self.env['hr.employee'].create({
                'name': '%s Staf Partner Rule Emp' % TAG,
                'academic_role': 'academic',
                'user_id': staff_user.id,
            })
            self.env['campus.jurisdiction'].create({
                'employee_id': staff_emp.id,
                'scope': 'academic',
                'all_faculties': True,
                'all_programs': True,
            })
        vendor = self.env['res.partner'].create({
            'name': '%s Vendor Kampus' % TAG,
            'is_student': False,
        })
        # Allowed: edit own partner and in-scope student
        staff_user.partner_id.with_user(staff_user).write({'phone': '08123456789'})
        self.student.with_user(staff_user).write({'phone': '08129999999'})
        # Blocked: edit non-student contact and create non-student contact
        with self.assertRaises(AccessError):
            vendor.with_user(staff_user).write({'phone': '08120000000'})
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(staff_user).create({
                'name': '%s Kontak Non Mahasiswa' % TAG,
                'is_student': False,
            })
