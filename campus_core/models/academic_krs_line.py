from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class AcademicKrsLine(models.Model):
    _name = 'academic.krs.line'
    _description = 'Academic KRS Line'

    krs_id = fields.Many2one('academic.krs', string='KRS', required=True, ondelete='cascade', index=True)
    student_id = fields.Many2one(related='krs_id.student_id', string='Student', store=True, index=True)
    state = fields.Selection(related='krs_id.state', string='Status', store=True)
    # Indexed: every seat count groups academic_krs_line by this column, and
    # the student record rules filter on it. Restrict prevents deleting a class
    # or schedule that is referenced by an enrolled study plan.
    schedule_id = fields.Many2one(
        'academic.class.schedule', string='Schedule', ondelete='restrict', index=True,
    )
    class_id = fields.Many2one(related='schedule_id.class_id', store=True, index=True)
    subject_id = fields.Many2one(
        'academic.subject', string='Subject', compute='_compute_subject_id',
        store=True, readonly=False, ondelete='restrict', index=True,
    )
    # Snapshot, not a live related. Depending on subject_id alone means the SKS
    # is copied when the subject is chosen and never again, so editing a
    # subject's credits later cannot rewrite study plans that were already
    # approved; read-only so users/RPC cannot forge arbitrary credit totals.
    credits = fields.Integer(string='Credits', compute='_compute_credits', store=True, readonly=True)

    _credits_non_negative = models.Constraint(
        'CHECK (credits >= 0)',
        "KRS line credits cannot be negative.",
    )
    _unique_class_per_krs = models.UniqueIndex(
        "(krs_id, class_id) WHERE class_id IS NOT NULL",
        "A class can only appear once in the same KRS.",
    )
    _schedule_state_index = models.Index("(schedule_id, state)")

    _PROTECTED_RELATED_FIELDS = frozenset(('state', 'student_id', 'class_id'))

    @api.depends('schedule_id')
    def _compute_subject_id(self):
        for record in self:
            if record.schedule_id:
                record.subject_id = record.schedule_id.class_id.subject_id
            elif not record._origin and not record.subject_id:
                record.subject_id = False

    @api.depends('subject_id')
    def _compute_credits(self):
        for record in self:
            record.credits = record.subject_id.credits

    @api.constrains('subject_id', 'schedule_id', 'krs_id')
    def _check_schedule_subject(self):
        """Ensure every line names a subject and any assigned schedule matches it."""
        for record in self:
            if not record.subject_id:
                raise ValidationError(self.env._("Each KRS line must specify a subject."))
            if record.schedule_id and record.schedule_id.class_id.subject_id != record.subject_id:
                raise ValidationError(self.env._(
                    "Schedule '%(schedule)s' belongs to a different subject than '%(subject)s'."
                ) % {
                    'schedule': record.schedule_id.display_name,
                    'subject': record.subject_id.display_name,
                })

    @api.constrains('schedule_id', 'krs_id')
    def _check_schedule_academic_year(self):
        """A study plan may only hold classes offered in its own academic year."""
        for record in self:
            schedule = record.schedule_id
            if not schedule or not record.krs_id:
                continue
            if schedule.class_id.academic_year_id != record.krs_id.academic_year_id:
                raise ValidationError(self.env._(
                    "Schedule '%(schedule)s' belongs to a different academic year "
                    "than this KRS."
                ) % {'schedule': schedule.display_name})

    @api.onchange('subject_id')
    def _onchange_subject_id(self):
        if self.subject_id and self.schedule_id and self.schedule_id.class_id.subject_id != self.subject_id:
            self.schedule_id = False

    def _check_krs_editable(self):
        """Lines follow their KRS: once it is submitted, the content is frozen."""
        editable = self.env['academic.krs']._EDITABLE_STATES
        if self.filtered(lambda line: line.krs_id.state not in editable):
            raise ValidationError(self.env._(
                "KRS subjects can only be changed while the KRS is in Draft or Needs Revision."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        """Guard line creation against frozen KRS records and stored-field tampering."""
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not self.env.su and any(self._PROTECTED_RELATED_FIELDS.intersection(vals) for vals in vals_list):
            raise AccessError(self.env._("Stored KRS line status, student, and class fields cannot be set directly."))
        if not is_admin and any('credits' in vals for vals in vals_list):
            raise AccessError(self.env._("Only Campus Administrators can manually override KRS line credits."))
        krs_ids = {vals['krs_id'] for vals in vals_list if vals.get('krs_id')}
        if krs_ids:
            frozen = self.env['academic.krs'].browse(list(krs_ids)).filtered(
                lambda krs: krs.state not in krs._EDITABLE_STATES
            )
            if frozen:
                raise ValidationError(self.env._(
                    "KRS subjects can only be added while the KRS is in Draft or Needs Revision."
                ))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and self._PROTECTED_RELATED_FIELDS.intersection(vals):
            raise AccessError(self.env._("Stored KRS line status, student, and class fields cannot be modified directly."))
        self._check_krs_editable()
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not is_admin and 'credits' in vals:
            raise AccessError(self.env._("Only Campus Administrators can manually override KRS line credits."))
        if 'krs_id' in vals:
            target_krs = self.env['academic.krs'].browse(vals['krs_id']) if vals['krs_id'] else self.env['academic.krs']
            if not target_krs or target_krs.state not in self.env['academic.krs']._EDITABLE_STATES:
                raise ValidationError(self.env._(
                    "KRS subjects can only be moved to a KRS in Draft or Needs Revision."
                ))
            if not is_admin and any(line.student_id != target_krs.student_id for line in self):
                raise AccessError(self.env._("KRS lines cannot be moved to another student's KRS."))
        return super().write(vals)

    def unlink(self):
        self._check_krs_editable()
        return super().unlink()
