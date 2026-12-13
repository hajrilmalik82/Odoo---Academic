from odoo import fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .thesis_constants import _STATE_TRANSITION_TOKEN


class CampusThesisWorkflow(models.Model):
    """State transitions, supervisor reviews, sequential Yudisium, and graduation assignment."""

    _inherit = 'campus.thesis'

    def _require_state(self, allowed_states):
        wrong = self.filtered(lambda record: record.state not in allowed_states)
        if wrong:
            raise UserError(self.env._(
                "This action is not allowed from the current thesis status."
            ))

    def _require_actor(self, get_employees, role_label):
        if self._is_admin():
            return
        for record in self:
            allowed_users = get_employees(record).mapped('user_id')
            if self.env.user not in allowed_users:
                raise AccessError(self.env._(
                    "Only the assigned %(role)s or a Campus Administrator may perform this action.",
                    role=role_label,
                ))

    def _require_staff_or_admin(self, action_label):
        if self._is_admin():
            return
        if not self.env.user.has_group('campus_core.group_campus_academic_staff'):
            raise AccessError(self.env._(
                "Only Academic Staff or Campus Administrators can %(action)s.",
                action=action_label,
            ))
        self._check_staff_program_jurisdiction()

    def _ensure_default_documents(self):
        Document = self.env['campus.thesis.document']
        specs = Document._default_document_specs()
        all_vals = []
        for record in self:
            existing_types = set(record.yudisium_document_ids.mapped('document_type'))
            for doc_type, required, sequence in specs:
                if doc_type not in existing_types:
                    all_vals.append({
                        'thesis_id': record.id,
                        'document_type': doc_type,
                        'required': required,
                        'sequence': sequence,
                    })
        if all_vals:
            Document.sudo().with_context(_thesis_state_token=_STATE_TRANSITION_TOKEN).create(all_vals)

    def _get_report_base_filename(self):
        self.ensure_one()
        return self.env._('Thesis - %s') % (self.student_id.name or self.name)

    def action_submit_supervisor(self):
        self._require_state({'draft'})
        self._require_staff_or_admin(self.env._("submit a thesis for supervisor approval from the backend"))
        passed_ids = self.env['res.partner']._students_passed_research_method(
            self.mapped('student_id').ids,
        )
        for record in self:
            if record.student_id.student_status != 'active':
                raise ValidationError(self.env._("Student status must be active to submit a thesis."))
            if record.student_id.id not in passed_ids:
                raise ValidationError(self.env._(
                    "Student %(student)s must pass a Research Methodology subject before submitting.",
                    student=record.student_id.display_name,
                ))
            record._workflow_write({
                'supervisor_approved': False,
                'co_supervisor_approved': False,
                'rejection_reason': False,
                'state': 'supervisor_approval',
            })
            supervisors = record.supervisor_id | record.co_supervisor_id
            record._schedule_thesis_activity(
                'campus_thesis.mail_activity_type_thesis_supervisor',
                supervisors,
                self.env._("Review thesis supervision request from %s") % record.student_id.name,
            )

    def action_supervisor_approve(self):
        self._require_state({'supervisor_approval'})
        self._require_actor(
            lambda record: record.supervisor_id | record.co_supervisor_id,
            self.env._("Thesis Supervisor"),
        )
        is_admin = self._is_admin()
        sup_act_type = self.env.ref(
            'campus_thesis.mail_activity_type_thesis_supervisor', raise_if_not_found=False,
        )
        for record in self:
            vals = {}
            if is_admin:
                vals['supervisor_approved'] = True
                if record.co_supervisor_id:
                    vals['co_supervisor_approved'] = True
            else:
                if record.supervisor_id.user_id == self.env.user and not record.supervisor_approved:
                    vals['supervisor_approved'] = True
                if (
                    record.co_supervisor_id
                    and record.co_supervisor_id.user_id == self.env.user
                    and not record.co_supervisor_approved
                ):
                    vals['co_supervisor_approved'] = True
                if not vals:
                    raise UserError(self.env._("Your supervision approval has already been recorded."))

            record._workflow_write(vals)
            all_approved = record.supervisor_approved and (
                not record.co_supervisor_id or record.co_supervisor_approved
            )
            if all_approved:
                record._close_thesis_activities(['campus_thesis.mail_activity_type_thesis_supervisor'])
                record._workflow_write({'state': 'proposal'})
                record.message_post(
                    body=self.env._("Supervisor(s) approved the supervision request. Thesis moved to Proposal Stage."),
                )
            else:
                if sup_act_type:
                    record.activity_ids.filtered(
                        lambda act: act.activity_type_id == sup_act_type and act.user_id == self.env.user
                    ).action_feedback()
                record.message_post(
                    body=self.env._("Supervision approval recorded by %s. Waiting for the other supervisor.") % self.env.user.name,
                )

    def _open_reject_wizard(self, title, mode):
        """Open the shared rejection/return reason wizard for this thesis."""
        if len(self) != 1:
            raise UserError(self.env._(
                "Please open a single thesis record to enter a rejection or return reason."
            ))
        return {
            'type': 'ir.actions.act_window',
            'name': title,
            'res_model': 'campus.thesis.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_thesis_id': self.id,
                'default_mode': mode,
            },
        }

    def action_supervisor_reject(self, reason=None):
        self._require_state({'supervisor_approval', 'proposal'})
        self._require_actor(
            lambda record: record.supervisor_id | record.co_supervisor_id,
            self.env._("Thesis Supervisor"),
        )
        if reason is None and not (self.env.su and self.env.context.get('_skip_reject_wizard')):
            return self._open_reject_wizard(self.env._("Reject / Return Thesis"), 'supervisor_reject')
        cleaned = (reason or '').strip()
        if reason is not None and not cleaned:
            raise ValidationError(self.env._("Please provide a non-empty rejection reason."))
        self._do_supervisor_reject(cleaned or self.env._("Rejected by supervisor."))

    def _do_supervisor_reject(self, reason):
        for record in self:
            record._close_thesis_activities(['campus_thesis.mail_activity_type_thesis_supervisor'])
            record._workflow_write({
                'supervisor_approved': False,
                'co_supervisor_approved': False,
                'rejection_reason': reason,
                'state': 'supervisor_rejected',
            })
            record.message_post(
                body=self.env._("Thesis rejected by supervisor. Reason: %s") % reason,
            )

    def action_reset_to_draft(self):
        self._require_state({'supervisor_rejected', 'cancelled'})
        cancelled_records = self.filtered(lambda record: record.state == 'cancelled')
        if cancelled_records:
            cancelled_records._require_staff_or_admin(self.env._("reopen a cancelled thesis"))
        rejected_records = self - cancelled_records
        if rejected_records and not self._is_admin():
            is_staff = self.env.user.has_group('campus_core.group_campus_academic_staff')
            for record in rejected_records:
                if self.env.user in (record.supervisor_id | record.co_supervisor_id).mapped('user_id'):
                    continue
                if is_staff:
                    record._check_staff_program_jurisdiction()
                    continue
                raise AccessError(self.env._(
                    "Only the assigned Thesis Supervisor, Academic Staff, or a Campus Administrator "
                    "can perform this action on %(thesis)s.",
                    thesis=record.name,
                ))
        self._check_supervisors_valid()
        if cancelled_records:
            student_ids = cancelled_records.mapped('student_id').ids
            program_ids = cancelled_records.mapped('program_id').ids
            passed_research_ids = self.env['res.partner']._students_passed_research_method(student_ids)
            active_rows = self.sudo().search_read([
                ('student_id', 'in', student_ids),
                ('program_id', 'in', program_ids),
                ('state', '!=', 'cancelled'),
            ], ['student_id', 'program_id'])
            active_by_pair = {}
            for row in active_rows:
                pair = (row['student_id'][0], row['program_id'][0])
                active_by_pair.setdefault(pair, set()).add(row['id'])
            for record in cancelled_records:
                self._validate_student_eligibility(
                    record.student_id, passed_research_ids=passed_research_ids,
                )
                pair = (record.student_id.id, record.program_id.id)
                other_ids = active_by_pair.get(pair, set()) - {record.id}
                if other_ids:
                    raise ValidationError(self.env._(
                        "Student %(student)s already has another active thesis record.",
                        student=record.student_id.display_name,
                    ))
                active_by_pair.setdefault(pair, set()).add(record.id)
        if cancelled_records:
            stale_docs = cancelled_records.mapped('yudisium_document_ids').filtered(
                lambda doc: doc.received or doc.submitted_by_student or doc.attachment
            )
            if stale_docs:
                stale_docs.sudo().with_context(_thesis_state_token=_STATE_TRANSITION_TOKEN).write({
                    'received': False,
                    'submitted_by_student': False,
                    'attachment': False,
                    'attachment_filename': False,
                })
        # Clear previous guidance progress logs on reset from both cancelled and
        # supervisor_rejected (a supervisor may reject during the proposal stage).
        stale_logs = self.mapped('progress_line_ids')
        if stale_logs:
            stale_logs.sudo().unlink()
        self._workflow_write({
            'supervisor_approved': False,
            'co_supervisor_approved': False,
            'rejection_reason': False,
            'proposal_approved_date': False,
            'thesis_approved_date': False,
            'yudisium_supervisor_approved': False,
            'yudisium_supervisor_by_id': False,
            'yudisium_supervisor_date': False,
            'yudisium_advisor_approved': False,
            'yudisium_advisor_by_id': False,
            'yudisium_advisor_date': False,
            'yudisium_dean_approved': False,
            'yudisium_dean_by_id': False,
            'yudisium_dean_date': False,
            'graduation_id': False,
            'state': 'draft',
        })

    def action_approve_proposal(self):
        self._require_state({'proposal'})
        self._require_actor(
            lambda record: record.supervisor_id,
            self.env._("Primary Thesis Supervisor"),
        )
        today = fields.Date.context_today(self)
        enrolled_ids = self.env['res.partner']._students_enrolled_thesis_subject(
            self.mapped('student_id').ids,
        )
        for record in self:
            if record.student_id.id in enrolled_ids:
                record._workflow_write({
                    'proposal_approved_date': today,
                    'state': 'thesis',
                })
                record.message_post(
                    body=self.env._("Proposal approved and Thesis course already enrolled in KRS. Advanced to Thesis Stage."),
                )
            else:
                record._workflow_write({
                    'proposal_approved_date': today,
                    'state': 'proposal_approved',
                })
                record.message_post(
                    body=self.env._("Proposal approved. Student must enroll in a Thesis course in an approved KRS before starting the Thesis Stage."),
                )

    def action_start_thesis(self):
        self._require_state({'proposal_approved'})
        self._require_staff_or_admin(self.env._("start the Thesis stage from the backend"))
        enrolled_ids = self.env['res.partner']._students_enrolled_thesis_subject(
            self.mapped('student_id').ids,
        )
        for record in self:
            if record.student_id.id not in enrolled_ids:
                raise ValidationError(self.env._(
                    "Cannot start Thesis stage: %(student)s has not enrolled in a Thesis "
                    "subject in an approved or locked KRS yet.",
                    student=record.student_id.display_name,
                ))
            record._workflow_write({'state': 'thesis'})
            record.message_post(body=self.env._("Thesis course KRS verified. Advanced to Thesis Stage."))

    def action_approve_thesis(self):
        self._require_state({'thesis'})
        self._require_actor(
            lambda record: record.supervisor_id,
            self.env._("Primary Thesis Supervisor"),
        )
        today = fields.Date.context_today(self)
        self._ensure_default_documents()
        for record in self:
            record._workflow_write({
                'thesis_approved_date': today,
                'state': 'yudisium_docs',
            })
            record.message_post(
                body=self.env._("Thesis approved by supervisor. Proceed to Yudisium document filing."),
            )

    def action_submit_yudisium(self):
        self._require_state({'yudisium_docs'})
        self._require_staff_or_admin(self.env._("submit Yudisium from the backend"))
        for record in self:
            if not record.documents_complete:
                raise UserError(self.env._(
                    "All required Yudisium documents must be verified before submitting for Yudisium approval."
                ))
            record._workflow_write({
                'state': 'yudisium_supervisor',
                'rejection_reason': False,
            })
            record._schedule_thesis_activity(
                'campus_thesis.mail_activity_type_yudisium_approval',
                record.supervisor_id,
                self.env._("Yudisium Step 1: Thesis Supervisor approval for %s") % record.student_id.name,
            )

    def _resolve_actual_yudisium_signer(self, expected_employee):
        """Return ``(signer_employee, is_admin_override)`` for audit accuracy.

        When a Campus Administrator overrides a Yudisium step without holding
        an ``hr.employee`` record of their own, returns an empty employee
        recordset rather than falsely attributing the signature to the
        assigned lecturer.
        """
        if expected_employee and self.env.user in expected_employee.mapped('user_id'):
            return expected_employee[:1], False
        return self.env.user.employee_id[:1], True

    def _advance_yudisium_step(
        self, approved_field, by_field, date_field, get_expected_signer,
        next_state, get_next_actor, missing_next_error_fn, next_summary_fn, message,
    ):
        """Record an intermediate Yudisium approval and notify the next approver."""
        now = fields.Datetime.now()
        for record in self:
            next_actor = get_next_actor(record)
            if not next_actor:
                raise ValidationError(missing_next_error_fn(record))
            record._close_thesis_activities(['campus_thesis.mail_activity_type_yudisium_approval'])
            expected = get_expected_signer(record)
            signer, is_override = record._resolve_actual_yudisium_signer(expected)
            record._workflow_write({
                approved_field: True,
                by_field: signer.id if signer else False,
                date_field: now,
                'state': next_state,
            })
            record._schedule_thesis_activity(
                'campus_thesis.mail_activity_type_yudisium_approval',
                next_actor,
                next_summary_fn(record),
            )
            audit_note = (
                self.env._(" (Administrative override by %s)") % self.env.user.name
                if is_override else ""
            )
            record.message_post(body=message + audit_note)

    def action_yudisium_approve_supervisor(self):
        self._require_state({'yudisium_supervisor'})
        self._require_actor(
            lambda record: record.supervisor_id,
            self.env._("Primary Thesis Supervisor"),
        )
        step2_tpl = self.env._("Yudisium Step 2: Academic Advisor approval for %s")
        self._advance_yudisium_step(
            'yudisium_supervisor_approved',
            'yudisium_supervisor_by_id',
            'yudisium_supervisor_date',
            lambda record: record.supervisor_id,
            'yudisium_advisor',
            lambda record: record.advisor_id,
            lambda record: self.env._(
                "Cannot forward Yudisium to Academic Advisor: student %(student)s has no Academic Advisor assigned.",
                student=record.student_id.display_name,
            ),
            lambda record: step2_tpl % record.student_id.name,
            self.env._("Yudisium Step 1 approved by Thesis Supervisor. Forwarded to Academic Advisor."),
        )

    def action_yudisium_approve_advisor(self):
        self._require_state({'yudisium_advisor'})
        self._require_actor(
            lambda record: record.advisor_id,
            self.env._("Academic Advisor (PA)"),
        )
        step3_tpl = self.env._("Yudisium Step 3: Dean approval for %s")
        self._advance_yudisium_step(
            'yudisium_advisor_approved',
            'yudisium_advisor_by_id',
            'yudisium_advisor_date',
            lambda record: record.advisor_id,
            'yudisium_dean',
            lambda record: record.dean_id,
            lambda record: self.env._(
                "Cannot forward Yudisium to Dean: Faculty %(faculty)s has no Dean assigned.",
                faculty=record.faculty_id.display_name,
            ),
            lambda record: step3_tpl % record.student_id.name,
            self.env._("Yudisium Step 2 approved by Academic Advisor. Forwarded to Dean of Faculty."),
        )

    def action_yudisium_approve_dean(self):
        self._require_state({'yudisium_dean'})
        self._require_actor(
            lambda record: record.dean_id,
            self.env._("Dean of Faculty"),
        )
        now = fields.Datetime.now()
        Schedule = self.env['campus.graduation.schedule'].sudo()
        self._close_thesis_activities(['campus_thesis.mail_activity_type_yudisium_approval'])
        for record in self:
            signer, is_override = record._resolve_actual_yudisium_signer(record.dean_id)
            graduation = record.graduation_id or Schedule._get_nearest_schedule(lock=True)
            record._workflow_write({
                'yudisium_dean_approved': True,
                'yudisium_dean_by_id': signer.id if signer else False,
                'yudisium_dean_date': now,
                'graduation_id': graduation.id if graduation else False,
                'state': 'graduated',
            })
            grad_msg = (
                self.env._("Assigned to nearest graduation schedule: %s.") % graduation.display_name
                if graduation
                else self.env._("No upcoming open graduation schedule found yet; assign once scheduled.")
            )
            audit_note = (
                self.env._(" (Administrative override by %s)") % self.env.user.name
                if is_override else ""
            )
            record.message_post(
                body=(self.env._("Yudisium Step 3 approved by Dean! Student status set to Graduated. %s") % grad_msg) + audit_note,
            )
        students = self.mapped('student_id').sudo()
        if students:
            students.write({'student_status': 'graduated'})

    def action_yudisium_return_to_docs(self, reason=None):
        self._require_state({'yudisium_supervisor', 'yudisium_advisor', 'yudisium_dean'})
        if not self._is_admin():
            for record in self:
                if record.state == 'yudisium_supervisor':
                    expected = record.supervisor_id
                    label = self.env._("Primary Thesis Supervisor")
                elif record.state == 'yudisium_advisor':
                    expected = record.advisor_id
                    label = self.env._("Academic Advisor (PA)")
                else:
                    expected = record.dean_id
                    label = self.env._("Dean of Faculty")
                if self.env.user not in expected.mapped('user_id'):
                    raise AccessError(self.env._(
                        "Only the assigned %(role)s or a Campus Administrator may return this Yudisium.",
                        role=label,
                    ))
        if reason is None and not (self.env.su and self.env.context.get('_skip_reject_wizard')):
            return self._open_reject_wizard(self.env._("Return Yudisium for Revision"), 'yudisium_return')
        cleaned = (reason or '').strip()
        if reason is not None and not cleaned:
            raise ValidationError(self.env._("Please provide a non-empty return reason."))
        self._do_yudisium_return(cleaned or self.env._("Returned for document revision."))

    def _do_yudisium_return(self, reason):
        for record in self:
            record._close_thesis_activities(['campus_thesis.mail_activity_type_yudisium_approval'])
            record._workflow_write({
                'yudisium_supervisor_approved': False,
                'yudisium_supervisor_by_id': False,
                'yudisium_supervisor_date': False,
                'yudisium_advisor_approved': False,
                'yudisium_advisor_by_id': False,
                'yudisium_advisor_date': False,
                'yudisium_dean_approved': False,
                'yudisium_dean_by_id': False,
                'yudisium_dean_date': False,
                'rejection_reason': reason,
                'state': 'yudisium_docs',
            })
            record.message_post(
                body=self.env._("Yudisium returned to filing stage. Reason: %s") % reason,
            )

    def action_assign_nearest_graduation(self):
        self._require_state({'graduated'})
        self._require_staff_or_admin(self.env._("assign a graduation schedule"))
        if self.filtered('graduation_id'):
            raise UserError(self.env._(
                "A graduation schedule is already assigned. Update the Graduation Schedule field directly if you need to reassign it."
            ))
        Schedule = self.env['campus.graduation.schedule'].sudo()
        for record in self:
            nearest = Schedule._get_nearest_schedule(lock=True)
            if not nearest:
                raise UserError(self.env._("No open upcoming graduation schedule is available."))
            record._workflow_write({'graduation_id': nearest.id})
            record.message_post(
                body=self.env._("Assigned to nearest graduation schedule: %s.") % nearest.display_name,
            )

    def action_cancel(self):
        self._require_staff_or_admin(self.env._("cancel a thesis"))
        if self.filtered(lambda record: record.state in ('graduated', 'cancelled')):
            raise UserError(self.env._("Graduated or already cancelled theses cannot be cancelled."))
        self._close_thesis_activities([
            'campus_thesis.mail_activity_type_thesis_supervisor',
            'campus_thesis.mail_activity_type_yudisium_approval',
        ])
        self._workflow_write({'state': 'cancelled'})

    # --- Shared Activity & Supervisor Sync Helpers ------------------------

    def _schedule_thesis_activity(self, xmlid, employees, summary):
        self.ensure_one()
        activity_type = self.env.ref(xmlid, raise_if_not_found=False)
        if not activity_type:
            return
        for user in employees.mapped('user_id'):
            self.activity_schedule(xmlid, user_id=user.id, summary=summary)

    def _close_thesis_activities(self, xmlids):
        if xmlids:
            self.activity_feedback(list(xmlids))

    def _sync_supervisor_approval_after_change(self):
        """Re-evaluate activities and auto-transition if supervisors change in supervisor_approval."""
        for record in self.filtered(lambda r: r.state == 'supervisor_approval'):
            record._close_thesis_activities(['campus_thesis.mail_activity_type_thesis_supervisor'])
            all_approved = record.supervisor_approved and (
                not record.co_supervisor_id or record.co_supervisor_approved
            )
            if all_approved:
                record._workflow_write({'state': 'proposal'})
                record.message_post(
                    body=self.env._("All required supervisors have approved. Thesis moved to Proposal Stage."),
                )
            else:
                pending = self.env['hr.employee']
                if not record.supervisor_approved and record.supervisor_id:
                    pending |= record.supervisor_id
                if record.co_supervisor_id and not record.co_supervisor_approved:
                    pending |= record.co_supervisor_id
                if pending:
                    record._schedule_thesis_activity(
                        'campus_thesis.mail_activity_type_thesis_supervisor',
                        pending,
                        self.env._(
                            "Review thesis supervision request from %(student)s",
                            student=record.student_id.name,
                        ),
                    )
