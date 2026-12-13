from odoo import api, fields, models
from odoo.exceptions import ValidationError


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    _unique_nidn = models.UniqueIndex(
        "(nidn) WHERE nidn IS NOT NULL AND nidn <> ''",
        "NIDN must be unique across employees.",
    )

    _HR_OR_CAMPUS_GROUPS = (
        "hr.group_hr_user,"
        "campus_core.group_campus_lecturer,"
        "campus_core.group_campus_academic_staff"
    )

    # Odoo 19 delegates organizational fields (department_id, job_id,
    # work_location_id, resource_calendar_id) to hr.version via version_id,
    # and gates mail/activity chatter fields on hr.group_hr_user. Sensitive
    # private and contract fields keep their own hr.group_hr_user/manager
    # guards, while colleague chatter is masked in hr_employee_chatter_security.py.
    version_id = fields.Many2one(groups=_HR_OR_CAMPUS_GROUPS)
    message_main_attachment_id = fields.Many2one(groups=_HR_OR_CAMPUS_GROUPS)
    activity_ids = fields.One2many(groups=_HR_OR_CAMPUS_GROUPS)
    activity_state = fields.Selection(groups=_HR_OR_CAMPUS_GROUPS)
    activity_user_id = fields.Many2one(groups=_HR_OR_CAMPUS_GROUPS)
    activity_type_id = fields.Many2one(groups=_HR_OR_CAMPUS_GROUPS)
    activity_type_icon = fields.Char(groups=_HR_OR_CAMPUS_GROUPS)
    activity_date_deadline = fields.Date(groups=_HR_OR_CAMPUS_GROUPS)
    my_activity_date_deadline = fields.Date(groups=_HR_OR_CAMPUS_GROUPS)
    activity_summary = fields.Char(groups=_HR_OR_CAMPUS_GROUPS)
    activity_exception_decoration = fields.Selection(groups=_HR_OR_CAMPUS_GROUPS)
    activity_exception_icon = fields.Char(groups=_HR_OR_CAMPUS_GROUPS)
    message_is_follower = fields.Boolean(groups=_HR_OR_CAMPUS_GROUPS)
    message_follower_ids = fields.One2many(groups=_HR_OR_CAMPUS_GROUPS)
    message_partner_ids = fields.Many2many(groups=_HR_OR_CAMPUS_GROUPS)
    message_ids = fields.One2many(groups=_HR_OR_CAMPUS_GROUPS)
    message_needaction = fields.Boolean(groups=_HR_OR_CAMPUS_GROUPS)
    message_needaction_counter = fields.Integer(groups=_HR_OR_CAMPUS_GROUPS)
    message_has_error = fields.Boolean(groups=_HR_OR_CAMPUS_GROUPS)
    message_has_error_counter = fields.Integer(groups=_HR_OR_CAMPUS_GROUPS)
    message_attachment_count = fields.Integer(groups=_HR_OR_CAMPUS_GROUPS)

    academic_role = fields.Selection([
        ('lecturer', 'Lecturer'),
        ('academic', 'Academic Staff (TU)'),
    ], string="Academic Role", store=True, tracking=True, index=True, copy=False)
    nidn = fields.Char(
        string="NIDN",
        copy=False,
        index='btree_not_null',
        help="National lecturer identification number (Nomor Induk Dosen Nasional).",
    )
    academic_rank = fields.Selection([
        ('asisten_ahli', 'Asisten Ahli'),
        ('lektor', 'Lektor'),
        ('lektor_kepala', 'Lektor Kepala'),
        ('guru_besar', 'Guru Besar'),
    ], string="Academic Rank", copy=False)
    faculty_id = fields.Many2one(
        'academic.faculty', string="Faculty", ondelete='set null', index=True, copy=False,
    )
    program_id = fields.Many2one(
        'academic.program',
        string="Program",
        domain="[('faculty_id', '=', faculty_id)]",
        ondelete='set null',
        index=True,
        copy=False,
    )
    jurisdiction_ids = fields.One2many(
        'campus.jurisdiction', 'employee_id', string='Jurisdiction',
        help="Which faculties and programmes this employee may reach, per purpose.",
    )

    advisee_count = fields.Integer(
        string="Students Advised", compute='_compute_campus_links', compute_sudo=True,
    )
    schedule_count = fields.Integer(
        string="Weekly Schedules", compute='_compute_campus_links', compute_sudo=True,
    )
    session_count = fields.Integer(
        string="Class Sessions", compute='_compute_campus_links', compute_sudo=True,
    )
    dean_of_faculty_id = fields.Many2one(
        'academic.faculty', string="Dean of",
        compute='_compute_campus_links', compute_sudo=True,
    )
    head_of_program_id = fields.Many2one(
        'academic.program', string="Head of Programme",
        compute='_compute_campus_links', compute_sudo=True,
    )

    def _count_pointing_here(self, model, field_name, employees):
        """How many records of `model` point at each employee, in one query."""
        groups = self.env[model].sudo()._read_group(
            [(field_name, 'in', employees.ids)],
            groupby=[field_name],
            aggregates=['__count'],
        )
        return {employee.id: count for employee, count in groups}

    def _compute_campus_links(self):
        for employee in self:
            employee.advisee_count = 0
            employee.schedule_count = 0
            employee.session_count = 0
            employee.dean_of_faculty_id = False
            employee.head_of_program_id = False

        saved = self.browse([eid for eid in self.ids if isinstance(eid, int)])
        if not saved:
            return

        advisees = self._count_pointing_here('res.partner', 'academic_advisor_id', saved)
        schedules = self._count_pointing_here('academic.class.schedule', 'lecturer_id', saved)
        sessions = self._count_pointing_here('academic.class.session', 'lecturer_id', saved)
        deans = {
            faculty.dean_id.id: faculty.id
            for faculty in self.env['academic.faculty'].sudo().search([('dean_id', 'in', saved.ids)])
        }
        heads = {
            program.head_id.id: program.id
            for program in self.env['academic.program'].sudo().search([('head_id', 'in', saved.ids)])
        }

        for employee in saved:
            employee.advisee_count = advisees.get(employee.id, 0)
            employee.schedule_count = schedules.get(employee.id, 0)
            employee.session_count = sessions.get(employee.id, 0)
            employee.dean_of_faculty_id = deans.get(employee.id, False)
            employee.head_of_program_id = heads.get(employee.id, False)

    def _action_pointing_here(self, name, model, field_name):
        """Open the records behind a counter, read-and-edit but never create."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': model,
            'view_mode': 'list,form',
            'domain': [(field_name, '=', self.id)],
            'context': {'create': False},
        }

    def action_open_advisees(self):
        return self._action_pointing_here(
            self.env._("Students Advised"), 'res.partner', 'academic_advisor_id',
        )

    def action_assign_advisees(self):
        """Open the wizard to assign existing students to this advisor."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Assign Students"),
            'res_model': 'campus.advisee.assign',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_advisor_id': self.id},
        }

    def action_open_schedules(self):
        return self._action_pointing_here(
            self.env._("Weekly Schedules"), 'academic.class.schedule', 'lecturer_id',
        )

    def action_open_sessions(self):
        return self._action_pointing_here(
            self.env._("Class Sessions"), 'academic.class.session', 'lecturer_id',
        )

    @api.onchange('faculty_id')
    def _onchange_faculty_id_clear_program(self):
        if self.program_id and self.program_id.faculty_id != self.faculty_id:
            self.program_id = False

    @api.constrains('faculty_id', 'program_id')
    def _check_program_belongs_to_faculty(self):
        for employee in self:
            if employee.program_id and not employee.faculty_id:
                raise ValidationError(self.env._(
                    "Faculty is required when assigning Program '%(program)s'.",
                    program=employee.program_id.display_name,
                ))
            if (
                employee.program_id
                and employee.faculty_id
                and employee.program_id.faculty_id != employee.faculty_id
            ):
                raise ValidationError(self.env._(
                    "Program '%(program)s' does not belong to Faculty '%(faculty)s'.",
                    program=employee.program_id.display_name,
                    faculty=employee.faculty_id.display_name,
                ))

    @api.onchange('job_id')
    def _onchange_job_id_academic(self):
        self.academic_role = self.job_id.academic_role or False

    @api.onchange('department_id')
    def _onchange_department_id_sync_manager(self):
        if self.department_id:
            dept_manager = self.department_id.manager_id
            if dept_manager and dept_manager._origin != self._origin:
                self.parent_id = dept_manager
            elif dept_manager and dept_manager._origin == self._origin:
                parent_mgr = self.department_id.parent_id.manager_id
                if parent_mgr and parent_mgr._origin != self._origin:
                    self.parent_id = parent_mgr

    @api.model
    def _infer_faculty_in_vals_list(self, vals_list):
        """Fill omitted `faculty_id` from `program_id` when `program_id` is written.

        An explicit `faculty_id: False` is preserved so `_check_program_belongs_to_faculty`
        catches attempts to clear the faculty while keeping a study program.
        """
        program_ids = {
            vals['program_id']
            for vals in vals_list
            if vals.get('program_id') and 'faculty_id' not in vals
        }
        if not program_ids:
            return vals_list
        programs = self.env['academic.program'].browse(list(program_ids)).grouped('id')
        result = []
        for vals in vals_list:
            if vals.get('program_id') and 'faculty_id' not in vals:
                prog = programs.get(vals['program_id'])
                if prog and prog.faculty_id:
                    vals = dict(vals, faculty_id=prog.faculty_id.id)
            result.append(vals)
        return result

    def _check_write_academic_permissions(self, vals):
        if 'academic_role' in vals:
            target_role = vals['academic_role'] or False
            if any((emp.academic_role or False) != target_role for emp in self):
                self._check_may_grant_academic_groups()
        if {'user_id', 'active'}.intersection(vals):
            if self.filtered('academic_role') or self.sudo().jurisdiction_ids:
                self._check_may_grant_academic_groups()

    def _revalidate_active_teaching_units(self):
        assigned_schedules = self.env['academic.class.schedule'].sudo().search([
            ('lecturer_id', 'in', self.ids),
            ('class_id.academic_year_id.active', '=', True),
        ])
        if assigned_schedules:
            assigned_schedules._check_lecturer_eligible()
        assigned_sessions = self.env['academic.class.session'].sudo().search([
            ('lecturer_id', 'in', self.ids),
            '|',
            ('class_id.academic_year_id.active', '=', True),
            ('end_datetime', '>=', fields.Datetime.now()),
        ])
        if assigned_sessions:
            assigned_sessions._check_lecturer_eligible()

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('academic_role') for vals in vals_list):
            self._check_may_grant_academic_groups()
        employees = super().create(self._infer_faculty_in_vals_list(vals_list))
        academic_employees = employees.filtered('academic_role')
        academic_employees._sync_academic_user_role()
        if academic_employees.filtered('user_id'):
            self.env.registry.clear_cache('default')
        return employees

    def write(self, vals):
        vals = self._infer_faculty_in_vals_list([vals])[0]
        self._check_write_academic_permissions(vals)

        moving = self._filtered_moving(vals)
        moving._assert_nothing_still_attached(action='move')
        if 'active' in vals and not vals['active']:
            (self.filtered('active') - moving)._assert_nothing_still_attached(action='archive')

        sync_needed = {'academic_role', 'user_id', 'active'}.intersection(vals)
        cache_needed = sync_needed or ('company_id' in vals)
        had_role = self.filtered('academic_role') if cache_needed else self.browse()
        had_jurisdiction = (
            self.sudo().jurisdiction_ids.mapped('employee_id')
            if cache_needed else self.browse()
        )
        previous_users = (had_role | had_jurisdiction).mapped('user_id') if cache_needed else self.env['res.users']

        stale = self.browse()
        if 'faculty_id' in vals and 'program_id' not in vals:
            target_faculty = vals['faculty_id'] or False
            stale = self.filtered(
                lambda emp: emp.program_id and emp.program_id.faculty_id.id != target_faculty
            )

        if stale:
            rest = self - stale
            res = super(HrEmployee, stale).write(dict(vals, program_id=False))
            if rest:
                res = res and super(HrEmployee, rest).write(vals)
        else:
            res = super().write(vals)

        if 'academic_role' in vals:
            new_role = vals['academic_role']
            if new_role in (False, 'lecturer'):
                stale_juris = self.sudo().jurisdiction_ids
            else:
                stale_juris = self.sudo().jurisdiction_ids.filtered(lambda j: j.scope != new_role)
            if stale_juris:
                stale_juris.unlink()

        if 'faculty_id' in vals or 'program_id' in vals:
            self._revalidate_active_teaching_units()

        if sync_needed:
            affected = had_role | self.filtered('academic_role')
            affected._sync_academic_user_role(extra_users=previous_users)
        if cache_needed and (had_role or had_jurisdiction or self.filtered('academic_role')):
            self.env.registry.clear_cache('default')
        return res

    def unlink(self):
        had_academic_or_juris = bool(self.filtered('academic_role') or self.sudo().jurisdiction_ids)
        if had_academic_or_juris:
            self._check_may_grant_academic_groups()
        self.with_context(_campus_unlink_check=True)._assert_nothing_still_attached(action='delete')
        affected_users = self.filtered('academic_role').mapped('user_id')
        res = super().unlink()
        if affected_users:
            self.env['hr.employee']._sync_academic_user_role(extra_users=affected_users)
        if had_academic_or_juris:
            self.env.registry.clear_cache('default')
        return res

    # Odoo 19's hr / hr_homeworking computes read hr.group_hr_user-gated fields
    # (birthday, exceptional_location_id) without sudo() on kanban/list/form views.
    def _compute_birthday_public_display_string(self):
        return super(HrEmployee, self.sudo())._compute_birthday_public_display_string()

    def _compute_work_location_name(self):
        if hasattr(super(), '_compute_work_location_name'):
            return super(HrEmployee, self.sudo())._compute_work_location_name()

    def _compute_work_location_type(self):
        if hasattr(super(), '_compute_work_location_type'):
            return super(HrEmployee, self.sudo())._compute_work_location_type()
