import logging

from odoo import api, fields, models, Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

from .campus_mixins import _lock_and_touch_rows

_logger = logging.getLogger(__name__)

# Unforgeable per-process sentinel: guarantees that transitioning a KRS into
# 'locked' happens exclusively through action_lock() so the corresponding KHS
# and grade-entry activities are always generated.
_KRS_LOCK_TOKEN = object()


class AcademicKrs(models.Model):
    _name = 'academic.krs'
    _description = 'Academic KRS'
    _order = 'create_date desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='KRS Number', required=True, copy=False, readonly=True, default='New')
    student_id = fields.Many2one('res.partner', string='Student', required=True, domain=[('is_student', '=', True)], ondelete='restrict', index=True)
    academic_year_id = fields.Many2one('academic.year', string='Academic Year', required=True, ondelete='restrict', index=True)
    advisor_id = fields.Many2one('hr.employee', related='student_id.academic_advisor_id', string='Academic Advisor', readonly=True)

    # Snapshot fields: copied from student_id when created, preserving history
    # if the student later transfers study programs.
    faculty_id = fields.Many2one(
        'academic.faculty', string='Faculty', compute='_compute_student_info',
        store=True, readonly=False, ondelete='restrict', index=True,
    )
    program_id = fields.Many2one(
        'academic.program', string='Program', compute='_compute_student_info',
        store=True, readonly=False, ondelete='restrict', index=True,
    )

    package_id = fields.Many2one(
        'academic.course.package', string='Course Package',
        ondelete='set null', index='btree_not_null',
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Waiting for Approval'),
        ('approved', 'Approved'),
        ('revision', 'Needs Revision'),
        ('rejected', 'Rejected'),
        ('locked', 'Locked'),
    ], string='Status', default='draft', group_expand=True, tracking=True, index=True, copy=False)

    total_credits = fields.Integer(string='Total Credits', compute='_compute_total_credits', store=True)
    line_ids = fields.One2many('academic.krs.line', 'krs_id', string='KRS Lines')

    _unique_student_academic_year_term = models.Constraint(
        'UNIQUE (student_id, academic_year_id)',
        "A student can only have one KRS per academic year.",
    )

    @api.depends('student_id')
    def _compute_student_info(self):
        for record in self:
            record.program_id = record.student_id.program_id
            record.faculty_id = record.student_id.faculty_id

    @api.constrains('student_id')
    def _check_student_is_student(self):
        for record in self:
            if record.student_id and not record.student_id.is_student:
                raise ValidationError(self.env._("A KRS can only be assigned to a contact marked as Student."))

    @api.constrains('student_id', 'program_id', 'faculty_id')
    def _check_program_faculty_consistency(self):
        """Prevent cross-faculty spoofing and ensure program/faculty match the student."""
        for record in self:
            if record.faculty_id and not record.program_id:
                raise ValidationError(self.env._(
                    "KRS cannot specify a Faculty without a Study Program."
                ))
            if record.program_id and not record.faculty_id:
                raise ValidationError(self.env._(
                    "KRS must specify the Faculty matching Study Program '%s'."
                ) % record.program_id.display_name)
            if record.program_id and record.faculty_id and record.program_id.faculty_id != record.faculty_id:
                raise ValidationError(self.env._(
                    "Program '%(program)s' does not belong to Faculty '%(faculty)s'."
                ) % {
                    'program': record.program_id.display_name,
                    'faculty': record.faculty_id.display_name,
                })
            if (
                record.state in self._EDITABLE_STATES
                and record.student_id.program_id
                and record.program_id != record.student_id.program_id
            ):
                raise ValidationError(self.env._(
                    "KRS study program '%(krs_program)s' must match student %(student)s's "
                    "study program '%(student_program)s'."
                ) % {
                    'krs_program': record.program_id.display_name or '-',
                    'student': record.student_id.display_name,
                    'student_program': record.student_id.program_id.display_name,
                })

    def _get_report_base_filename(self):
        """Filename for a KRS downloaded from the portal."""
        self.ensure_one()
        return 'KRS - %s' % (self.student_id.name or self.name)

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        cleaned = []
        for raw_vals in vals_list:
            vals = dict(raw_vals)
            if not is_admin and 'total_credits' in vals:
                raise AccessError(self.env._("Total credits are computed automatically and cannot be overridden."))
            if vals.get('state') and vals['state'] != 'draft':
                raise ValidationError(self.env._("New KRS records must start in draft status."))
            if not vals.get('name') or vals.get('name') == 'New':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('academic.krs') or 'New'
            elif not is_admin:
                raise AccessError(self.env._("KRS numbers are assigned automatically."))
            cleaned.append(vals)
        return super().create(cleaned)

    def copy(self, default=None):
        raise UserError(self.env._(
            "KRS records cannot be duplicated. Create a new KRS for the target student and academic year instead."
        ))

    @api.depends('line_ids.credits')
    def _compute_total_credits(self):
        for record in self:
            record.total_credits = sum(record.line_ids.mapped('credits'))

    def _get_max_credits_allowed(self, bands=None):
        """Credit cap for this student, from the configured CGPA bands.

        First-term freshmen (with zero graded credits) qualify for the top
        configured band rather than the < 2.00 academic-probation floor.
        """
        self.ensure_one()
        lookup_cgpa = 4.0 if not self.student_id.graded_credits else (self.student_id.cgpa or 0.0)
        max_credits = self.env['academic.credit.limit'].sudo()._get_max_credits(lookup_cgpa, bands=bands)
        if max_credits is None:
            raise ValidationError(self.env._(
                "No credit limit bands are configured. Set them under "
                "Academic System > Configuration > Credit Limits before students "
                "can submit a KRS."
            ))
        return max_credits

    def _is_krs_period_open(self):
        """Return whether this KRS's academic year currently has an open registration window."""
        self.ensure_one()
        year = self.academic_year_id
        today = year._campus_today()
        return bool(
            year.active
            and year.krs_start_date
            and year.krs_end_date
            and year.krs_start_date <= today <= year.krs_end_date
        )

    def _ensure_krs_period_open(self):
        """Raise UserError unless this KRS's academic year currently has an open KRS window."""
        self.ensure_one()
        year = self.academic_year_id
        if not year.active or not year.krs_start_date or not year.krs_end_date:
            raise UserError(self.env._("Academic year KRS period is not configured."))
        today = year._campus_today()
        if not (year.krs_start_date <= today <= year.krs_end_date):
            raise UserError(self.env._("Current date is outside the allowed KRS period."))

    def _offerable_schedule_domain(self):
        """Domain of schedules this KRS may take, matching _check_subjects_valid()."""
        self.ensure_one()
        domain = [('class_id.academic_year_id', '=', self.academic_year_id.id)]
        if self.academic_year_id.term_type in ('odd', 'even'):
            domain.append(('class_id.subject_id.term_type', 'in', ('both', self.academic_year_id.term_type)))
        effective_program = self.student_id.program_id or self.program_id
        if effective_program:
            domain += [
                '|',
                ('class_id.subject_id.program_id', '=', False),
                ('class_id.subject_id.program_id', '=', effective_program.id),
            ]
        else:
            domain.append(('class_id.subject_id.program_id', '=', False))
        return domain

    def _add_schedule_line_for_portal(self, schedule):
        """Transactionally validate and add/assign ``schedule`` on this KRS from the student portal."""
        self.ensure_one()
        if not schedule or not schedule.exists():
            raise UserError(self.env._("Please choose a valid schedule."))
        Schedule = self.env['academic.class.schedule'].sudo()
        if not Schedule.search_count(self._offerable_schedule_domain() + [('id', '=', schedule.id)]):
            raise UserError(self.env._(
                "That class is not offered for your study programme in this academic year."
            ))

        # Lock & touch KRS before schedule so concurrent add_line requests from
        # the same student force a 40001 serialization conflict under REPEATABLE READ.
        self.flush_recordset()
        _lock_and_touch_rows(self.env, self._name, self.ids)
        self.invalidate_recordset(['state', 'line_ids'])
        if self.state not in self._EDITABLE_STATES:
            raise UserError(self.env._("You can only add subjects while the KRS is in Draft or Needs Revision."))

        subject = schedule.class_id.subject_id
        existing_subject_lines = self.line_ids.filtered(lambda line: line.subject_id == subject)
        if existing_subject_lines.filtered('schedule_id'):
            raise UserError(self.env._(
                "Subject '%s' is already in your KRS. Remove the existing section first if you want to switch classes."
            ) % subject.name)
        unscheduled_line = existing_subject_lines[:1]

        schedule._lock_for_enrolment()
        capacity = schedule.room_capacity
        taken = schedule._enrolled_count(exclude_krs=self)
        if capacity <= 0 or taken >= capacity:
            raise UserError(self.env._(
                "Class '%(name)s' is full (%(taken)s / %(capacity)s seats taken)."
            ) % {'name': schedule.display_name, 'taken': taken, 'capacity': capacity})

        for line in self.line_ids:
            if line == unscheduled_line or not line.schedule_id:
                continue
            existing_sched = line.schedule_id
            if existing_sched._overlaps_with(schedule):
                raise UserError(self.env._(
                    "Schedule overlap detected between %(first)s and %(second)s."
                ) % {'first': schedule.display_name, 'second': existing_sched.display_name})

        if unscheduled_line:
            unscheduled_line.sudo().write({'schedule_id': schedule.id})
        else:
            self.env['academic.krs.line'].sudo().create({
                'krs_id': self.id,
                'schedule_id': schedule.id,
            })

    def _remove_line_for_portal(self, line):
        """Transactionally lock this KRS and remove ``line`` from the student portal."""
        self.ensure_one()
        self.flush_recordset()
        _lock_and_touch_rows(self.env, self._name, self.ids)
        self.invalidate_recordset(['state', 'line_ids'])
        if self.state not in self._EDITABLE_STATES:
            raise UserError(self.env._("You can only remove subjects while the KRS is in Draft or Needs Revision."))
        if not line or not line.exists() or line.krs_id != self:
            raise UserError(self.env._("That subject is not part of this KRS."))
        line.sudo().unlink()

    _EDITABLE_STATES = ('draft', 'revision')

    def _check_content_write_allowed(self, vals):
        """Block content changes once the KRS has left the student's hands,
        and prevent non-administrators from forging sequence numbers or computed totals.
        """
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        is_registrar = is_admin or self.env.user.has_group('campus_core.group_campus_academic_staff')
        if not self.env.su and 'total_credits' in vals:
            raise AccessError(self.env._("Total credits are computed automatically and cannot be modified directly."))
        if not is_admin and 'name' in vals:
            raise AccessError(self.env._("Only Campus Administrators can modify a KRS number."))
        if not is_registrar and self.env.user.has_group('base.group_user'):
            disallowed = set(vals) - {'state', 'message_main_attachment_id'}
            if disallowed:
                raise AccessError(self.env._(
                    "Lecturers cannot modify KRS details (%s); only Academic Staff or "
                    "Campus Administrators may edit study plan content."
                ) % ', '.join(sorted(disallowed)))
        protected_fields = {
            'student_id',
            'faculty_id',
            'program_id',
            'academic_year_id',
            'package_id',
            'line_ids',
        }
        if protected_fields.intersection(vals):
            frozen = self.filtered(lambda record: record.state not in self._EDITABLE_STATES)
            if frozen:
                raise ValidationError(self.env._(
                    "A KRS can only be edited while it is in Draft or Needs Revision."
                ))

    _STATE_TRANSITIONS = {
        'draft': {'submitted'},
        'submitted': {'approved', 'revision', 'rejected'},
        'approved': {'locked', 'draft'},
        'revision': {'submitted', 'draft'},
        'rejected': {'draft'},
        'locked': {'approved'},
    }
    _PORTAL_STATE_TRANSITIONS = {('draft', 'submitted'), ('revision', 'submitted')}
    _ADMIN_STATE_TRANSITIONS = {
        ('approved', 'locked'),
        ('locked', 'approved'),
        ('approved', 'draft'),
        ('revision', 'draft'),
        ('rejected', 'draft'),
    }
    _ADVISOR_REVIEW_TRANSITIONS = {
        ('submitted', 'approved'),
        ('submitted', 'revision'),
        ('submitted', 'rejected'),
    }

    def _is_assigned_advisor(self, user):
        """Return True iff ``user`` has an active employee record equal to ``self.advisor_id``.

        Avoids ``record.advisor_id in user.employee_ids`` directly because in
        Odoo ORM an empty recordset ``hr.employee()`` is considered a subset of
        every recordset (`set().issubset(...) == True`).
        """
        self.ensure_one()
        if not self.advisor_id:
            return False
        active_employees = user.with_context(active_test=True).employee_ids.sudo().filtered('active')
        return self.advisor_id.id in active_employees.ids

    def _check_state_transition_allowed(self, new_state):
        for record in self:
            if record.state == new_state:
                continue
            if new_state not in self._STATE_TRANSITIONS.get(record.state, set()):
                raise ValidationError(self.env._(
                    "Invalid KRS status change from '%(old_state)s' to '%(new_state)s'."
                ) % {'old_state': record.state, 'new_state': new_state})
            if new_state == 'locked' and self.env.context.get('_krs_lock_token') is not _KRS_LOCK_TOKEN:
                raise ValidationError(self.env._(
                    "Use the 'Lock & Generate KHS' action to lock an approved KRS."
                ))

        if self.env.su:
            return
        user = self.env.user
        if user.has_group('campus_core.group_campus_administrator'):
            return
        is_internal = user.has_group('base.group_user')
        is_staff = user.has_group('campus_core.group_campus_academic_staff')
        for record in self:
            if record.state == new_state:
                continue
            transition = (record.state, new_state)
            if not is_internal and transition not in self._PORTAL_STATE_TRANSITIONS:
                raise AccessError(self.env._("Students can only submit their KRS for approval."))
            if is_internal and transition in self._PORTAL_STATE_TRANSITIONS and not is_staff:
                raise AccessError(self.env._(
                    "Only Academic Staff or Campus Administrators can submit a student's KRS from the backend."
                ))
            if transition in self._ADMIN_STATE_TRANSITIONS:
                raise AccessError(self.env._("Only Campus Administrators can perform this KRS status change."))
            if transition in self._ADVISOR_REVIEW_TRANSITIONS and not record._is_assigned_advisor(user):
                raise AccessError(self.env._("Only the assigned Academic Advisor or Academic Admin can review this KRS."))

    def write(self, vals):
        self._check_content_write_allowed(vals)
        if 'state' in vals:
            self._check_state_transition_allowed(vals['state'])
            if vals['state'] == 'draft':
                self.filtered(lambda record: record.state != 'draft')._check_no_orphan_khs(
                    self.env._("returning this KRS to draft")
                )
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda record: record.state == 'locked'):
            raise ValidationError(self.env._("Locked KRS records cannot be deleted."))
        if not self.env.su and not self.env.user.has_group('campus_core.group_campus_administrator'):
            protected = self.filtered(lambda record: record.state not in ('draft', 'rejected'))
            if protected:
                raise ValidationError(self.env._(
                    "Only Draft or Rejected KRS records can be deleted. Ask a Campus Administrator to reset it to Draft first."
                ))
        self._check_no_orphan_khs(self.env._("deleting this KRS"))
        return super().unlink()

    @api.constrains('state')
    def _check_submission_requirements(self):
        submitted = self.filtered(lambda record: record.state == 'submitted')
        if submitted:
            submitted._validate_for_submission()

    # --- submission rules -------------------------------------------------

    def _passed_subject_ids(self):
        """Subjects each student has already passed, in one query for the batch."""
        pass_grade_point = self.env['res.config.settings']._get_pass_grade_point()
        khs_lines = self.env['academic.khs.line'].sudo().search([
            ('khs_id.student_id', 'in', self.mapped('student_id.id')),
            ('is_graded', '=', True),
        ])
        passed = {}
        for line in khs_lines:
            if float_compare(line.grade_points, pass_grade_point, precision_digits=2) >= 0:
                passed.setdefault(line.khs_id.student_id.id, set()).add(line.subject_id.id)
        return passed

    def _check_lines_ready(self):
        self.ensure_one()
        if not self.line_ids:
            raise ValidationError(self.env._("Please add at least one class before submitting the KRS."))
        if any(not line.schedule_id for line in self.line_ids):
            raise ValidationError(self.env._("All subjects must have a selected schedule before submitting."))

    def _check_student_active(self):
        self.ensure_one()
        if not self.student_id.is_student or self.student_id.student_status != 'active':
            raise ValidationError(self.env._("Student status must be active to submit a KRS."))

    def _check_registration_period(self):
        """Enforced for students only, evaluated in the institution's timezone."""
        self.ensure_one()
        if self.env.user.has_group('base.group_user'):
            return
        year = self.academic_year_id
        if not year.active or not year.krs_start_date or not year.krs_end_date:
            raise ValidationError(self.env._("Academic year KRS period is not configured."))
        today = self.env['academic.year']._campus_today()
        if not (year.krs_start_date <= today <= year.krs_end_date):
            raise ValidationError(self.env._("Current date is outside the allowed KRS period."))

    def _check_advisor_assigned(self):
        self.ensure_one()
        if not self.advisor_id and not self.env.user.has_group('campus_core.group_campus_administrator'):
            raise ValidationError(self.env._("The student must have an assigned Academic Advisor."))

    def _check_credit_limit(self, bands=None):
        self.ensure_one()
        max_credits = self._get_max_credits_allowed(bands=bands)
        actual_credits = sum(self.line_ids.mapped('credits'))
        if actual_credits > max_credits:
            raise ValidationError(
                self.env._("Total credits cannot exceed %(max_credits)s SKS for this student.") % {
                    'max_credits': max_credits,
                }
            )

    def _check_subjects_valid(self, passed_subject_ids):
        """Programme match, term match, no duplicate subject, prerequisites met."""
        self.ensure_one()
        effective_program = self.student_id.program_id or self.program_id
        seen_subjects = set()
        for line in self.line_ids:
            subject = line.subject_id
            if subject.program_id and (not effective_program or subject.program_id != effective_program):
                raise ValidationError(self.env._("Subject '%s' does not belong to the student's program.") % subject.name)
            if (
                subject.term_type
                and self.academic_year_id.term_type
                and subject.term_type not in ('both', self.academic_year_id.term_type)
            ):
                raise ValidationError(self.env._(
                    "Subject '%(subject)s' is not offered in the %(term)s term."
                ) % {
                    'subject': subject.display_name,
                    'term': self.academic_year_id.display_name,
                })
            if subject.id in seen_subjects:
                raise ValidationError(self.env._("Student cannot take the same subject '%s' twice in one KRS.") % subject.name)
            seen_subjects.add(subject.id)
            missing_prerequisites = subject.prerequisite_ids.filtered(
                lambda prerequisite: prerequisite.id not in passed_subject_ids
            )
            if missing_prerequisites:
                raise ValidationError(
                    self.env._("Missing prerequisite(s) for %(subject)s: %(prerequisites)s") % {
                        'subject': subject.name,
                        'prerequisites': ', '.join(missing_prerequisites.mapped('name')),
                    }
                )

    def _check_section_quota(self, all_enrolled_counts=None):
        """Seats belong to the section's room, not to the class as a whole."""
        self.ensure_one()
        schedules = self.line_ids.mapped('schedule_id')
        if all_enrolled_counts is None:
            taken_by_schedule = schedules._enrolled_counts(exclude_krs=self)
            subtract_self = False
        else:
            taken_by_schedule = all_enrolled_counts
            subtract_self = self.state in self.env['academic.class.schedule']._ENROLLED_KRS_STATES

        for line in self.line_ids:
            schedule = line.schedule_id
            capacity = schedule.room_capacity
            if capacity <= 0:
                raise ValidationError(
                    self.env._("Schedule '%s' has no room capacity set.") % schedule.display_name
                )
            taken = taken_by_schedule.get(schedule.id, 0) - (1 if subtract_self else 0)
            if taken >= capacity:
                raise ValidationError(
                    self.env._("Class '%(name)s' is full (%(taken)s / %(capacity)s seats taken).") % {
                        'name': schedule.display_name,
                        'taken': taken,
                        'capacity': capacity,
                    }
                )

    def _check_no_schedule_overlap(self):
        self.ensure_one()
        schedules = self.line_ids.mapped('schedule_id')
        for index, first in enumerate(schedules):
            for second in schedules[index + 1:]:
                if first._overlaps_with(second):
                    raise ValidationError(
                        self.env._("Schedule overlap detected between:\n%(first)s\n%(second)s") % {
                            'first': first.display_name,
                            'second': second.display_name,
                        }
                    )

    def _validate_for_submission(self):
        """Validate cheap invariants first, then acquire seat locks & verify quotas."""
        passed_by_student = self._passed_subject_ids()
        credit_bands = self.env['academic.credit.limit'].sudo().search([], order='min_cgpa desc, id desc')
        for record in self:
            record._check_lines_ready()
            record._check_student_active()
            record._check_registration_period()
            record._check_advisor_assigned()
            record._check_credit_limit(bands=credit_bands)
            record._check_subjects_valid(passed_by_student.get(record.student_id.id, set()))
            record._check_no_schedule_overlap()

        # Acquire row locks only after local checks pass to minimize contention
        # during peak KRS registration, then compute seat counts once for the batch.
        all_schedules = self.mapped('line_ids.schedule_id')
        all_schedules._lock_for_enrolment()
        batch_counts = all_schedules._enrolled_counts()
        added_per_schedule = {}
        for record in self:
            record._check_section_quota(all_enrolled_counts=batch_counts)
            # Account for seats claimed earlier in the same multi-record batch
            # when two students in one batch submit into the same section.
            if record.state not in self.env['academic.class.schedule']._ENROLLED_KRS_STATES:
                for sched in record.line_ids.mapped('schedule_id'):
                    added_per_schedule[sched.id] = added_per_schedule.get(sched.id, 0) + 1
                    if batch_counts.get(sched.id, 0) + added_per_schedule[sched.id] > sched.room_capacity:
                        raise ValidationError(
                            self.env._("Class '%(name)s' is full (%(taken)s / %(capacity)s seats taken).") % {
                                'name': sched.display_name,
                                'taken': sched.room_capacity,
                                'capacity': sched.room_capacity,
                            }
                        )

    def action_submit(self):
        if any(record.state not in ('draft', 'revision') for record in self):
            raise ValidationError(self.env._("Only draft or revision KRS records can be submitted."))
        self.write({'state': 'submitted'})
        self.activity_feedback(['campus_core.mail_activity_type_krs_revision'])
        self._schedule_advisor_review()

    def _schedule_advisor_review(self):
        activity_type = self.env.ref('campus_core.mail_activity_type_krs_review', raise_if_not_found=False)
        if not activity_type:
            return
        for record in self:
            advisor_user = record.advisor_id.user_id
            if not advisor_user:
                continue
            student_name = record.student_id.name or '-'
            record.activity_schedule(
                'campus_core.mail_activity_type_krs_review',
                user_id=advisor_user.id,
                summary=self.env._("Review the KRS submitted by %s") % student_name,
            )

    def _check_advisor_review_rights(self):
        """Restrict Approve / Request Revision / Reject strictly to the advisor or Admin."""
        user = self.env.user
        if self.env.su or user.has_group('campus_core.group_campus_administrator'):
            return
        for record in self:
            if not record._is_assigned_advisor(user):
                raise AccessError(self.env._(
                    "Only the assigned Academic Advisor or Academic Admin can review this KRS."
                ))

    def action_approve(self):
        if any(record.state != 'submitted' for record in self):
            raise ValidationError(self.env._("Only submitted KRS records can be approved."))
        self._check_advisor_review_rights()
        self.write({'state': 'approved'})
        self.activity_feedback(['campus_core.mail_activity_type_krs_review'])

    def action_request_revision(self):
        if any(record.state != 'submitted' for record in self):
            raise ValidationError(self.env._("Only submitted KRS records can be sent for revision."))
        self._check_advisor_review_rights()
        revision_type = self.env.ref('campus_core.mail_activity_type_krs_revision', raise_if_not_found=False)
        self.write({'state': 'revision'})
        self.activity_feedback(['campus_core.mail_activity_type_krs_review'])
        for record in self:
            student_user = record.student_id.user_ids[:1]
            if student_user and revision_type and student_user._is_internal():
                record.activity_schedule(
                    'campus_core.mail_activity_type_krs_revision',
                    user_id=student_user.id,
                    summary=self.env._("Revise and resubmit your KRS"),
                )
            else:
                record.message_post(
                    body=self.env._("KRS returned to student for revision."),
                    partner_ids=record.student_id.ids,
                )

    def action_reject(self):
        if any(record.state != 'submitted' for record in self):
            raise ValidationError(self.env._("Only submitted KRS records can be rejected."))
        self._check_advisor_review_rights()
        self.write({'state': 'rejected'})
        self.activity_feedback(['campus_core.mail_activity_type_krs_review'])

    def action_lock(self):
        if any(record.state != 'approved' for record in self):
            raise ValidationError(self.env._("Only approved KRS records can be locked."))
        self.with_context(_krs_lock_token=_KRS_LOCK_TOKEN).write({'state': 'locked'})
        if not self:
            return

        existing_pairs = {
            (khs.student_id.id, khs.academic_year_id.id)
            for khs in self.env['academic.khs'].sudo().search([
                ('student_id', 'in', self.mapped('student_id').ids),
                ('academic_year_id', 'in', self.mapped('academic_year_id').ids),
            ])
        }
        to_create = []
        records_creating = self.browse()
        for record in self:
            pair = (record.student_id.id, record.academic_year_id.id)
            if pair in existing_pairs:
                continue
            khs_lines = [
                Command.create({
                    'subject_id': krs_line.subject_id.id,
                    'credits': krs_line.credits,
                    'schedule_ids': [Command.set([krs_line.schedule_id.id])] if krs_line.schedule_id else False,
                })
                for krs_line in record.line_ids
            ]
            to_create.append({
                'student_id': record.student_id.id,
                'academic_year_id': record.academic_year_id.id,
                'line_ids': khs_lines,
            })
            records_creating |= record
            existing_pairs.add(pair)

        if to_create:
            created_khs = self.env['academic.khs'].create(to_create)
            for record, khs in zip(records_creating, created_khs, strict=True):
                khs._schedule_grade_entry(record.line_ids.schedule_id.lecturer_id)
                _logger.info(
                    "Successfully generated KHS for student %s, academic year %s",
                    record.student_id.name,
                    record.academic_year_id.name,
                )

    def action_unlock(self):
        if not self.env.su and not self.env.user.has_group('campus_core.group_campus_administrator'):
            raise AccessError(self.env._("Only Campus Administrators can unlock a KRS record."))
        for record in self:
            if record.state != 'locked':
                raise ValidationError(self.env._(
                    "Only locked KRS records can be unlocked. '%(name)s' is currently '%(state)s'."
                ) % {'name': record.name, 'state': record.state})
        if self:
            self.write({'state': 'approved'})

    def action_set_draft(self):
        if any(record.state == 'locked' for record in self):
            raise ValidationError(self.env._("Locked KRS records cannot be reset to draft."))
        if not self.env.su and not self.env.user.has_group('campus_core.group_campus_administrator'):
            raise AccessError(self.env._("Only Campus Administrators can reset a KRS to draft."))
        if self:
            self.write({'state': 'draft'})

    def _check_no_orphan_khs(self, action_phrase):
        if not self:
            return
        existing_pairs = {
            (khs.student_id.id, khs.academic_year_id.id)
            for khs in self.env['academic.khs'].sudo().search([
                ('student_id', 'in', self.mapped('student_id').ids),
                ('academic_year_id', 'in', self.mapped('academic_year_id').ids),
            ])
        }
        for record in self:
            if (record.student_id.id, record.academic_year_id.id) in existing_pairs:
                raise ValidationError(self.env._(
                    "A KHS already exists for %(student)s in %(year)s. Delete it before "
                    "%(action)s, otherwise its grades would keep counting towards the "
                    "CGPA with no study plan behind them."
                ) % {
                    'student': record.student_id.display_name,
                    'year': record.academic_year_id.display_name,
                    'action': action_phrase,
                })

    @api.onchange('package_id')
    def _onchange_package_id(self):
        if self.package_id:
            if self.package_id.program_id:
                self.faculty_id = self.package_id.program_id.faculty_id
                self.program_id = self.package_id.program_id
            if self.package_id.academic_year_id:
                self.academic_year_id = self.package_id.academic_year_id
            lines = [Command.clear()]
            for pkg_line in self.package_id.line_ids:
                lines.append(Command.create({'subject_id': pkg_line.subject_id.id}))
            self.line_ids = lines
