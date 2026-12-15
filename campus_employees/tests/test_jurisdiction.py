from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import tagged

from odoo.addons.campus_core.tests.common import TAG, CampusCommon


@tagged('post_install', '-at_install')
class TestAcademicJurisdiction(CampusCommon):
    """The eight jurisdiction fields ARE the access-control map.

    They decide which students' records an academic staff member reaches, so
    they are restricted to campus administrators and a change to them has to
    take effect at once.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff_group = cls.env.ref('campus_core.group_campus_academic_staff')
        cls.admin_group = cls.env.ref('campus_core.group_campus_administrator')
        internal = cls.env.ref('base.group_user')

        cls.staff_user = cls.env['res.users'].create({
            'name': '%s Staf TU' % TAG, 'login': 'zz.staf.tu.test',
            'group_ids': [Command.set([internal.id, cls.staff_group.id])],
        })
        cls.staff_employee = cls.env['hr.employee'].create({
            'name': '%s Staf TU' % TAG,
            'academic_role': 'academic',
            'user_id': cls.staff_user.id,
        })
        # A second faculty and programme, so "outside my jurisdiction" is a real
        # place and not just an empty set.
        cls.other_faculty = cls.env['academic.faculty'].create({
            'name': '%s Fakultas Lain' % TAG, 'code': 'ZFL',
        })
        cls.other_program = cls.env['academic.program'].create({
            'name': '%s Prodi Lain' % TAG, 'code': 'ZPL',
            'faculty_id': cls.other_faculty.id,
        })
        # An advisor of the OTHER programme: cls.advisor belongs to cls.program,
        # and an academic advisor shares their advisee's programme.
        cls.other_advisor = cls.env['hr.employee'].create({
            'name': '%s Dosen PA Lain' % TAG,
            'academic_role': 'lecturer',
            'faculty_id': cls.other_faculty.id,
            'program_id': cls.other_program.id,
        })
        cls.other_student = cls.env['res.partner'].create({
            'name': '%s Mahasiswa Lain' % TAG, 'is_student': True,
            'student_status': 'active', 'program_id': cls.other_program.id,
            'academic_advisor_id': cls.other_advisor.id,
        })

    def _visible_krs(self):
        return self.env['academic.krs'].with_user(self.staff_user).search([])

    def _assign(self, **values):
        """Give the staff member a jurisdiction, or change the one they have."""
        existing = self.staff_employee.sudo().jurisdiction_ids.filtered(
            lambda row: row.scope == 'academic',
        )
        if existing:
            existing.write(values)
            return existing
        return self.env['campus.jurisdiction'].sudo().create(dict(
            values, employee_id=self.staff_employee.id, scope='academic',
        ))

    def test_no_jurisdiction_means_nothing_rather_than_everything(self):
        """Fails closed. An unassigned staff member is granted nothing."""
        self._make_krs()
        self.assertFalse(self._visible_krs())

    def test_a_faculty_assignment_scopes_what_is_visible(self):
        mine = self._make_krs()
        theirs = self._make_krs(student=self.other_student, year=self.year_retake,
                                schedules=self.schedule_retake)
        self._assign(faculty_ids=[Command.set(self.faculty.ids)])
        visible = self._visible_krs()
        self.assertIn(mine, visible)
        self.assertNotIn(theirs, visible)

    def test_revoking_a_jurisdiction_takes_effect_at_once(self):
        """ir.rule._compute_domain is ormcached and the jurisdiction is not part
        of its key, so hr.employee.write has to clear the registry cache itself.
        Without that, a revoked assignment kept working until something
        unrelated happened to clear the cache."""
        krs = self._make_krs()
        assignment = self._assign(faculty_ids=[Command.set(self.faculty.ids)])
        self.assertIn(krs, self._visible_krs())

        assignment.write({'faculty_ids': [Command.set(self.other_faculty.ids)]})
        self.assertNotIn(krs, self._visible_krs(), "revocation must not be delayed")

    def test_staff_cannot_widen_their_own_jurisdiction(self):
        """Odoo grants hr.group_hr_user full write on hr.employee, so without a
        guard a staff member could tick All Faculties on their own record and
        reach every student in the university. The guard is now the ACL on
        campus.jurisdiction, which admits campus administrators only."""
        assignment = self._assign(faculty_ids=[Command.set(self.faculty.ids)])
        with self.assertRaises(AccessError):
            assignment.with_user(self.staff_user).write({'all_faculties': True})

    def test_staff_cannot_even_read_the_map(self):
        """It is the access-control map. Everything that consumes it sudoes."""
        self._assign(faculty_ids=[Command.set(self.faculty.ids)])
        self.assertFalse(
            self.env['campus.jurisdiction'].with_user(self.staff_user).has_access('read'),
        )

    def test_an_administrator_may_set_it(self):
        admin = self.env['res.users'].create({
            'name': '%s Admin Kampus' % TAG, 'login': 'zz.admin.kampus.test',
            'group_ids': [Command.set([self.env.ref('base.group_user').id, self.admin_group.id])],
        })
        assignment = self._assign()
        assignment.with_user(admin).write({'all_faculties': True})
        self.assertTrue(assignment.sudo().all_faculties)

    def test_one_row_per_scope_per_employee(self):
        self._assign()
        from psycopg2.errors import UniqueViolation
        from odoo.tools import mute_logger
        with mute_logger('odoo.sql_db'), self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['campus.jurisdiction'].sudo().create({
                'employee_id': self.staff_employee.id, 'scope': 'academic',
            })
            self.env.flush_all()

    def test_both_scopes_live_on_one_model(self):
        """Academic staff and PMB officers were two parallel sets of four fields
        on hr.employee. A third kind of officer is one selection value now."""
        scopes = dict(self.env['campus.jurisdiction']._fields['scope']._description_selection(self.env))
        self.assertIn('academic', scopes)
        if 'campus_pmb' in self.env['ir.module.module']._installed():
            self.assertIn('pmb', scopes)

    def test_the_jurisdiction_is_not_mirrored_onto_the_public_model(self):
        """hr.employee.public is readable by every internal user, so publishing
        the access-control map there was the wrong default."""
        public_fields = self.env['hr.employee.public']._fields
        self.assertNotIn('jurisdiction_ids', public_fields)
        for name in ('academic_all_faculties', 'pmb_all_faculties'):
            self.assertNotIn(name, public_fields)


@tagged('post_install', '-at_install')
class TestCampusRoles(CampusCommon):
    """Who may change what, matching how a campus is actually run.

    BAAK/TU processes study plans and opens the KRS period; curriculum belongs
    to the programme and academic policy to the rectorate. Staff can still READ
    everything, because they answer students' questions about it.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        internal = cls.env.ref('base.group_user')
        cls.staff = cls.env['res.users'].create({
            'name': '%s Staf Peran' % TAG, 'login': 'zz.staf.peran.test',
            'group_ids': [Command.set([
                internal.id, cls.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })

    def _as_staff(self, model):
        return self.env[model].with_user(self.staff)

    def test_staff_may_read_but_not_change_the_curriculum(self):
        self.assertTrue(self._as_staff('academic.subject').has_access('read'))
        self.assertFalse(self._as_staff('academic.subject').has_access('write'))

    def test_staff_may_read_but_not_change_academic_policy(self):
        for model in ('academic.credit.limit', 'academic.grade.scale'):
            with self.subTest(model=model):
                self.assertTrue(self._as_staff(model).has_access('read'))
                self.assertFalse(self._as_staff(model).has_access('write'))

    def test_staff_may_open_and_close_the_krs_period(self):
        """The academic calendar is BAAK's job."""
        self.assertTrue(self._as_staff('academic.year').has_access('write'))
        self.assertFalse(self._as_staff('academic.year').has_access('create'))
        self.assertFalse(self._as_staff('academic.year').has_access('unlink'))

    def test_staff_still_manage_rooms(self):
        self.assertTrue(self._as_staff('campus.room').has_access('create'))

    def test_the_configuration_menu_is_open_to_staff_and_closed_to_lecturers(self):
        menu = self.env.ref('campus_core.menu_academic_configuration')
        groups = menu.group_ids
        self.assertIn(self.env.ref('campus_core.group_campus_academic_staff'), groups)
        self.assertNotIn(self.env.ref('campus_core.group_campus_lecturer'), groups)


@tagged('post_install', '-at_install')
class TestJurisdictionConsistency(CampusCommon):
    """A jurisdiction row that reaches nothing at all.

    _domain_for AND's the two dimensions, so an assignment naming a faculty
    plus a programme outside it matches no record anywhere. The officer sees an
    empty screen that reads as a permissions bug, with nothing to say the
    assignment itself is the problem.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_faculty = cls.env['academic.faculty'].create({
            'name': '%s Fakultas Seberang' % TAG, 'code': 'ZFS',
        })
        cls.other_program = cls.env['academic.program'].create({
            'name': '%s Prodi Seberang' % TAG, 'code': 'ZPS',
            'faculty_id': cls.other_faculty.id,
        })
        cls.officer = cls.env['hr.employee'].create({
            'name': '%s Staf Yurisdiksi' % TAG, 'academic_role': 'academic',
        })

    def _jurisdiction(self, **vals):
        base = {'employee_id': self.officer.id, 'scope': 'academic'}
        base.update(vals)
        return self.env['campus.jurisdiction'].create(base)

    def test_a_programme_outside_the_assigned_faculties_is_refused(self):
        with self.assertRaises(ValidationError):
            self._jurisdiction(
                faculty_ids=[Command.set(self.faculty.ids)],
                program_ids=[Command.set(self.other_program.ids)],
            )

    def test_the_refusal_names_the_programme_and_the_faculties(self):
        """Fixing this means widening the faculty list or dropping the
        programme, so the message has to say which is which."""
        with self.assertRaises(ValidationError) as caught:
            self._jurisdiction(
                faculty_ids=[Command.set(self.faculty.ids)],
                program_ids=[Command.set(self.other_program.ids)],
            )
        message = str(caught.exception)
        self.assertIn(self.other_program.name, message)
        self.assertIn(self.faculty.name, message)

    def test_a_programme_of_an_assigned_faculty_is_accepted(self):
        row = self._jurisdiction(
            faculty_ids=[Command.set(self.faculty.ids)],
            program_ids=[Command.set(self.program.ids)],
        )
        self.assertTrue(row.program_ids)

    def test_a_programme_only_assignment_is_left_alone(self):
        """No faculty named means no restriction on that dimension, so any
        programme is legitimate - including one this test's faculty does not
        own."""
        row = self._jurisdiction(program_ids=[Command.set(self.other_program.ids)])
        self.assertTrue(row.program_ids)

    def test_all_faculties_lifts_the_check(self):
        row = self._jurisdiction(
            all_faculties=True,
            faculty_ids=[Command.set(self.faculty.ids)],
            program_ids=[Command.set(self.other_program.ids)],
        )
        self.assertTrue(row.program_ids)

    def test_the_picker_narrows_by_the_chosen_faculties(self):
        """The domain was ['|', ('faculty_id','in',faculty_ids), ('id','!=',0)].
        The second leaf is true of every row, so the OR made the whole thing
        true: it read as a filter and was not one."""
        domain = self.env['campus.jurisdiction']._fields['program_ids'].domain
        self.assertIn('faculty_ids', domain)
        self.assertNotIn("('id', '!=', 0)", domain)

    def test_all_faculties_with_all_programs_disabled_and_no_programs_fails_closed(self):
        """all_faculties=True with all_programs=False and empty program_ids must fail closed."""
        row = self._jurisdiction(
            all_faculties=True,
            all_programs=True,
        )
        row.write({'all_programs': False})
        self.assertEqual(row._domain_for('program_id'), [(0, '=', 1)])

    def test_all_programs_without_faculties_fails_closed(self):
        """Symmetric guard: all_programs=True with all_faculties=False and empty faculty_ids must fail closed."""
        row = self._jurisdiction(
            all_faculties=False,
            all_programs=True,
        )
        self.assertEqual(row._domain_for('program_id'), [(0, '=', 1)])
        self.assertFalse(row._covers_program(self.program))

    def test_empty_program_command_with_all_faculties_enables_all_programs(self):
        row = self._jurisdiction(
            all_faculties=True,
            program_ids=[Command.set([])],
        )
        self.assertTrue(row.all_programs)
        self.assertEqual(row._domain_for('program_id'), [(1, '=', 1)])


@tagged('post_install', '-at_install')
class TestStaffPartnerAndEmployeeSecurity(CampusCommon):
    """Academic Staff read access to hr.employee and partner write/create jurisdiction."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff_group = cls.env.ref('campus_core.group_campus_academic_staff')
        cls.lecturer_group = cls.env.ref('campus_core.group_campus_lecturer')
        internal = cls.env.ref('base.group_user')
        cls.staff_user = cls.env['res.users'].create({
            'name': '%s Staf Partner' % TAG, 'login': 'zz.staf.partner.test',
            'group_ids': [Command.set([internal.id, cls.staff_group.id])],
        })
        cls.staff_employee = cls.env['hr.employee'].create({
            'name': '%s Staf Partner' % TAG,
            'academic_role': 'academic',
            'user_id': cls.staff_user.id,
        })
        cls.other_faculty = cls.env['academic.faculty'].create({
            'name': '%s Fakultas Partner Lain' % TAG, 'code': 'ZPF',
        })
        cls.other_program = cls.env['academic.program'].create({
            'name': '%s Prodi Partner Lain' % TAG, 'code': 'ZPP',
            'faculty_id': cls.other_faculty.id,
        })
        cls.other_student = cls.env['res.partner'].create({
            'name': '%s Mahasiswa Partner Lain' % TAG,
            'is_student': True, 'student_status': 'active',
            'program_id': cls.other_program.id,
        })

    def test_academic_staff_can_read_hr_employee(self):
        self.assertTrue(self.env['hr.employee'].with_user(self.staff_user).has_access('read'))
        self.assertIn(self.advisor, self.env['hr.employee'].with_user(self.staff_user).search([
            ('id', '=', self.advisor.id),
        ]))

    def test_academic_staff_partner_write_and_create_scoped_to_jurisdiction(self):
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        self.student.with_user(self.staff_user).write({'name': '%s Budi Updated' % TAG})
        with self.assertRaises(AccessError):
            self.other_student.with_user(self.staff_user).write({'name': '%s Blocked' % TAG})
        with self.assertRaises(AccessError):
            self.student.with_user(self.staff_user).write({
                'program_id': self.other_program.id,
                'academic_advisor_id': False,
            })
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(self.staff_user).create({
                'name': '%s Outside Student' % TAG,
                'is_student': True,
                'program_id': self.other_program.id,
            })

    def test_uninstall_hook_restores_campus_core_partner_rules(self):
        from odoo.addons.campus_employees import (
            _USER_HOOK_DOMAINS_BY_RULE,
            post_init_hook,
            uninstall_hook,
        )

        # Simulate a legacy DB rule and verify post_init_hook migrates it to the
        # polymorphic res.users hook, which stays safe across uninstalls.
        sample_xmlid = 'campus_core.rule_academic_staff_krs_standalone'
        self.env.ref(sample_xmlid).sudo().write({'domain_force': "[(1, '=', 1)]"})
        post_init_hook(self.env)
        for xmlid, expected in _USER_HOOK_DOMAINS_BY_RULE.items():
            self.assertEqual(self.env.ref(xmlid).domain_force, expected)

        uninstall_hook(self.env)
        for xmlid, expected in _USER_HOOK_DOMAINS_BY_RULE.items():
            self.assertEqual(self.env.ref(xmlid).domain_force, expected)

    def test_revoking_employee_user_or_archiving_revokes_campus_groups(self):
        user = self.env['res.users'].create({
            'name': '%s Dosen Group' % TAG, 'login': 'zz.dosen.group.test',
            'group_ids': [Command.set([self.env.ref('base.group_user').id])],
        })
        employee = self.env['hr.employee'].create({
            'name': '%s Dosen Group' % TAG,
            'academic_role': 'lecturer',
            'user_id': user.id,
        })
        self.assertIn(self.lecturer_group, user.group_ids)

        employee.user_id = False
        user.invalidate_recordset(['group_ids'])
        self.assertNotIn(self.lecturer_group, user.group_ids)

        employee.user_id = user
        user.invalidate_recordset(['group_ids'])
        self.assertIn(self.lecturer_group, user.group_ids)

        employee.active = False
        user.invalidate_recordset(['group_ids'])
        self.assertNotIn(self.lecturer_group, user.group_ids)

        user_two = self.env['res.users'].create({
            'name': '%s Dosen Delete' % TAG, 'login': 'zz.dosen.delete.test',
            'group_ids': [Command.set([self.env.ref('base.group_user').id])],
        })
        emp_two = self.env['hr.employee'].create({
            'name': '%s Dosen Delete' % TAG,
            'academic_role': 'lecturer',
            'user_id': user_two.id,
        })
        user_two.invalidate_recordset(['group_ids'])
        self.assertIn(self.lecturer_group, user_two.group_ids)
        emp_two.unlink()
        user_two.invalidate_recordset(['group_ids'])
        self.assertNotIn(self.lecturer_group, user_two.group_ids)

    def test_hr_user_without_campus_role_can_open_lecturer_employee_form(self):
        """An HR officer without campus groups must open lecturer employees without AccessError."""
        hr_user = self.env['res.users'].create({
            'name': '%s HR Biasa' % TAG,
            'login': 'zz.hr.biasa.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('hr.group_hr_user').id,
            ])],
        })
        arch, values = self._open_form_as(
            self.advisor, hr_user, 'hr.view_employee_form',
        )
        self.assertEqual(values['name'], self.advisor.name)
        self.assertNotIn('faculty_id', arch)
        self.assertNotIn('program_id', arch)
        self.assertNotIn('jurisdiction_ids', arch)

    def test_lecturer_and_academic_staff_without_hr_group_can_open_employee_form(self):
        """Lecturers and Academic Staff without hr.group_hr_user must open kanban, list, and form."""
        lecturer_no_hr = self.env['res.users'].create({
            'name': '%s Dosen Tanpa HR' % TAG,
            'login': 'zz.dosen.nohr.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.lecturer_group.id,
            ])],
        })
        for user in (lecturer_no_hr, self.staff_user):
            with self.subTest(user=user.login):
                self.assertFalse(user.has_group('hr.group_hr_user'))
                for view_xmlid, view_type in (
                    ('hr.hr_kanban_view_employees', 'kanban'),
                    ('hr.view_employee_tree', 'list'),
                ):
                    arch_col, records = self._open_collection_as(
                        'hr.employee', user, view_xmlid, view_type,
                    )
                    self.assertTrue(arch_col)
                    self.assertTrue(records)
                arch, values = self._open_form_as(
                    self.advisor, user, 'hr.view_employee_form',
                )
                self.assertEqual(values['name'], self.advisor.name)
                self.assertIn('faculty_id', arch)
                chatter_data = self.advisor.with_user(user).web_read({
                    'activity_ids': {'fields': {}},
                    'message_ids': {'fields': {}},
                })
                self.assertEqual(len(chatter_data), 1)

    def test_moving_user_id_between_academic_staff_clears_rule_cache(self):
        """Reassigning user_id to another employee with pre-existing jurisdiction must clear ir.rule cache."""
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        other_emp = self.env['hr.employee'].create({
            'name': '%s Staf FEB B8' % TAG,
            'academic_role': 'academic',
        })
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': other_emp.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.other_faculty.id])],
            'all_programs': True,
        })
        krs_fti = self._make_krs(student=self.student)
        krs_feb = self._make_krs(student=self.other_student)

        visible_before = self.env['academic.krs'].with_user(self.staff_user).search([])
        self.assertIn(krs_fti, visible_before)
        self.assertNotIn(krs_feb, visible_before)

        self.staff_employee.user_id = False
        other_emp.user_id = self.staff_user

        visible_after = self.env['academic.krs'].with_user(self.staff_user).search([])
        self.assertNotIn(krs_fti, visible_after)
        self.assertIn(krs_feb, visible_after)

    def test_krs_transfer_outside_jurisdiction_and_hr_role_change_without_user_blocked(self):
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        krs = self._make_krs(student=self.student)
        with self.assertRaises(AccessError):
            krs.with_user(self.staff_user).write({'program_id': self.other_program.id})
        with self.assertRaises(AccessError):
            krs.with_user(self.staff_user).write({'student_id': self.other_student.id})

        hr_user = self.env['res.users'].create({
            'name': '%s HR Role Guard' % TAG,
            'login': 'zz.hr.roleguard.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('hr.group_hr_user').id,
            ])],
        })
        no_user_emp = self.env['hr.employee'].create({'name': '%s Tanpa User' % TAG})
        with self.assertRaises(AccessError):
            no_user_emp.with_user(hr_user).write({'academic_role': 'academic'})
        with self.assertRaises(AccessError):
            self.env['hr.employee'].with_user(hr_user).create({
                'name': '%s Baru Tanpa User' % TAG,
                'academic_role': 'lecturer',
            })

    def test_department_onchange_avoids_self_manager_loop(self):
        dean_emp = self.env['hr.employee'].create({
            'name': '%s Dekan Self Loop' % TAG,
            'academic_role': 'lecturer',
            'faculty_id': self.faculty.id,
            'program_id': self.program.id,
        })
        self.faculty.dean_id = dean_emp
        self.program.head_id = dean_emp
        form_rec = dean_emp.browse(dean_emp.id)
        form_rec.department_id = self.program.department_id
        form_rec._onchange_department_id_sync_manager()
        self.assertNotEqual(form_rec.parent_id, dean_emp)

    def test_linking_and_archiving_campus_admin_employee_keeps_admin_group(self):
        admin_group = self.env.ref('campus_core.group_campus_administrator')
        admin_user = self.env['res.users'].create({
            'name': '%s Admin Dosen' % TAG,
            'login': 'zz.admin.dosen.test',
            'group_ids': [Command.set([self.env.ref('base.group_user').id, admin_group.id])],
        })
        emp = self.env['hr.employee'].create({
            'name': '%s Admin Dosen' % TAG,
            'academic_role': 'lecturer',
            'user_id': admin_user.id,
        })
        admin_user.invalidate_recordset(['group_ids'])
        self.assertTrue(admin_user.has_group('campus_core.group_campus_administrator'))
        emp.active = False
        admin_user.invalidate_recordset(['group_ids'])
        self.assertTrue(admin_user.has_group('campus_core.group_campus_administrator'))

    def test_hr_officer_with_lecturer_group_cannot_hijack_unassigned_lecturer(self):
        hr_lecturer = self.env['res.users'].create({
            'name': '%s HR Lecturer' % TAG,
            'login': 'zz.hr.lecturer.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('hr.group_hr_user').id,
                self.lecturer_group.id,
            ])],
        })
        unassigned_dean = self.env['hr.employee'].create({
            'name': '%s Dekan Tanpa User' % TAG,
            'academic_role': 'lecturer',
            'faculty_id': self.faculty.id,
            'program_id': self.program.id,
        })
        with self.assertRaises(AccessError):
            unassigned_dean.with_user(hr_lecturer).write({'user_id': hr_lecturer.id})

    def test_non_academic_hr_employee_hidden_from_campus_staff(self):
        non_academic = self.env['hr.employee'].create({
            'name': '%s Finance Executive' % TAG,
        })
        visible = self.env['hr.employee'].with_user(self.staff_user).search([
            ('id', '=', non_academic.id),
        ])
        self.assertFalse(visible)

    def test_combined_faculty_and_program_jurisdiction_preserves_own_partner_and_non_students(self):
        sibling_program = self.env['academic.program'].create({
            'name': '%s Prodi Sibling FTI' % TAG,
            'code': 'ZSB',
            'faculty_id': self.faculty.id,
        })
        sibling_student = self.env['res.partner'].create({
            'name': '%s Mahasiswa Sibling' % TAG,
            'is_student': True,
            'student_status': 'active',
            'program_id': sibling_program.id,
        })
        vendor = self.env['res.partner'].create({'name': '%s PT Mitra' % TAG})
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'program_ids': [Command.set([self.program.id])],
        })

        # Officer can still edit their own res.partner and read non-students
        self.staff_user.partner_id.with_user(self.staff_user).write({'phone': '0812345000'})
        visible_partners = self.env['res.partner'].with_user(self.staff_user).search([
            ('id', 'in', [vendor.id, self.student.id, sibling_student.id]),
        ])
        self.assertIn(vendor, visible_partners)
        self.assertIn(self.student, visible_partners)
        self.assertNotIn(sibling_student, visible_partners)
        with self.assertRaises(AccessError):
            sibling_student.with_user(self.staff_user).write({'phone': '0899999'})

    def test_archived_employee_cannot_leak_jurisdiction_via_active_test_false(self):
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'all_faculties': True,
            'all_programs': True,
        })
        krs = self._make_krs(student=self.student)
        self.assertIn(krs, self.env['academic.krs'].with_user(self.staff_user).search([]))

        # Keep group manually on a second user/scenario while archiving the employee
        self.staff_employee.active = False
        self.staff_user.write({'group_ids': [Command.link(self.staff_group.id)]})
        leaked = (
            self.env['academic.krs']
            .with_user(self.staff_user)
            .with_context(active_test=False)
            .search([('id', '=', krs.id)])
        )
        self.assertFalse(leaked)

    def test_krs_without_advisor_blocks_staff_approval_and_dual_role_works(self):
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        # self.advisor has user_id=False (empty recordset): C-3 ensures Academic
        # Staff cannot approve on behalf of an unlinked advisor via empty-recordset `in`.
        krs = self._make_krs(student=self.student)
        krs.with_user(self.staff_user).action_submit()
        with self.assertRaises(AccessError):
            krs.with_user(self.staff_user).action_approve()

        # Even if academic_advisor_id is cleared after submission, staff approval stays blocked
        self.student.sudo().write({'academic_advisor_id': False})
        with self.assertRaises(AccessError):
            krs.with_user(self.staff_user).action_approve()
        self.student.sudo().write({'academic_advisor_id': self.advisor.id})

        # Dual-role Lecturer + Academic Staff retains full Staff KRS & Session access
        self.staff_user.write({'group_ids': [Command.link(self.lecturer_group.id)]})
        self.assertIn(krs, self.env['academic.krs'].with_user(self.staff_user).search([('id', '=', krs.id)]))
        sess = self.env['academic.class.session'].with_user(self.staff_user).create({
            'name': '%s Dual Role Session' % TAG,
            'class_id': self.schedule.class_id.id,
            'lecturer_id': self.advisor.id,
            'room_id': self.room.id,
            'start_datetime': '2026-10-10 08:00:00',
            'end_datetime': '2026-10-10 10:00:00',
        })
        self.assertTrue(sess.exists())

    def test_colleague_hr_chatter_is_masked_from_non_hr_campus_users(self):
        msg = self.advisor.message_post(body="CONFIDENTIAL HR DISCIPLINARY NOTE")
        attachment = self.env['ir.attachment'].sudo().create({
            'name': 'hr_secret.txt',
            'res_model': 'hr.employee',
            'res_id': self.advisor.id,
            'raw': b'CONFIDENTIAL',
        })
        data = self.advisor.with_user(self.staff_user).read(['message_ids', 'activity_ids'])
        self.assertEqual(data[0]['message_ids'], [])
        self.assertEqual(data[0]['activity_ids'], [])
        sr_data = self.env['hr.employee'].with_user(self.staff_user).search_read(
            [('id', '=', self.advisor.id)],
            ['message_ids', 'activity_ids', 'message_attachment_count', 'activity_summary'],
        )
        self.assertEqual(sr_data[0]['message_ids'], [])
        self.assertEqual(sr_data[0]['activity_ids'], [])
        self.assertEqual(sr_data[0]['message_attachment_count'], 0)
        self.assertFalse(sr_data[0]['activity_summary'])
        web_data = self.advisor.with_user(self.staff_user).web_read({'message_ids': {}, 'activity_summary': {}})
        self.assertEqual(web_data[0]['message_ids'], [])
        self.assertFalse(web_data[0]['activity_summary'])
        # Even if granted export rights, colleague chatter fields must remain masked.
        self.staff_user.sudo().write({
            'group_ids': [Command.link(self.env.ref('base.group_allow_export').id)],
        })
        exported = self.advisor.with_user(self.staff_user).export_data([
            'name', 'message_attachment_count', 'activity_summary',
        ])
        self.assertEqual(exported['datas'][0][1], '')
        self.assertEqual(exported['datas'][0][2], '')
        direct_msgs = self.env['mail.message'].with_user(self.staff_user).search([
            ('model', '=', 'hr.employee'),
            ('res_id', '=', self.advisor.id),
        ])
        self.assertFalse(direct_msgs)
        # Direct ID access (IDOR) must also be blocked by _check_access()
        with self.assertRaises(AccessError):
            msg.with_user(self.staff_user).read(['body'])
        with self.assertRaises(AccessError):
            attachment.with_user(self.staff_user).read(['datas'])

    def test_krs_create_blocks_foreign_student_even_with_in_scope_program(self):
        """Passing an in-scope program_id alongside an out-of-scope student_id must fail with AccessError."""
        self.env['campus.jurisdiction'].sudo().create({
            'employee_id': self.staff_employee.id,
            'scope': 'academic',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        with self.assertRaises(AccessError):
            self.env['academic.krs'].with_user(self.staff_user).create({
                'student_id': self.other_student.id,
                'program_id': self.program.id,
                'academic_year_id': self.year.id,
            })

    def test_campus_directory_routes_non_hr_users_to_employee_public(self):
        """Opsi B: non-HR Lecturers/Academic Staff open hr.employee.public; Admins open hr.employee."""
        PublicEmp = self.env['hr.employee.public']
        act_lecturers = self.env.ref('campus_employees.action_open_campus_lecturers')
        act_staff = self.env.ref('campus_employees.action_open_campus_academic_staff')

        # Run the actual ir.actions.server records (verifying group_ids bypasses
        # hr.employee.public's read-only write check in Odoo 19).
        staff_lec_action = act_lecturers.with_user(self.staff_user).run()
        staff_tu_action = act_staff.with_user(self.staff_user).run()
        self.assertEqual(staff_lec_action['res_model'], 'hr.employee.public')
        self.assertEqual(staff_tu_action['res_model'], 'hr.employee.public')

        admin_lec_action = act_lecturers.run()
        admin_tu_action = act_staff.run()
        self.assertEqual(admin_lec_action['res_model'], 'hr.employee')
        self.assertEqual(admin_tu_action['res_model'], 'hr.employee')

        pub_advisor = PublicEmp.with_user(self.staff_user).browse(self.advisor.id)
        arch, values = self._open_form_as(
            pub_advisor, self.staff_user, 'hr.hr_employee_public_view_form',
        )
        self.assertEqual(values['name'], self.advisor.name)
        self.assertIn('faculty_id', arch)
        self.assertIn('nidn', arch)
