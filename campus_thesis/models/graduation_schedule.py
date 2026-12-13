from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL

_SCHEDULE_STATE_TOKEN = object()


class CampusGraduationSchedule(models.Model):
    """Scheduled graduation ceremony (Wisuda) batches."""

    _name = 'campus.graduation.schedule'
    _description = 'Graduation Schedule (Wisuda)'
    _order = 'graduation_date asc, id asc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Batch Name', required=True, tracking=True)
    academic_year_id = fields.Many2one(
        'academic.year', string='Academic Year', tracking=True,
        ondelete='restrict', index='btree_not_null',
    )
    graduation_date = fields.Date(
        string='Graduation Date', required=True, index=True, tracking=True,
    )
    registration_deadline = fields.Date(
        string='Registration Deadline', tracking=True,
        help="Latest date a student completing Yudisium can be assigned to this batch.",
    )
    location = fields.Char(string='Location / Venue', tracking=True)
    quota = fields.Integer(
        string='Participant Quota', default=0, tracking=True,
        help="Maximum participants allowed for this ceremony. Leave 0 for unlimited.",
    )
    state = fields.Selection([
        ('open', 'Open'),
        ('closed', 'Closed'),
        ('completed', 'Completed'),
    ], string='Status', default='open', required=True, tracking=True, index=True, copy=False)
    thesis_ids = fields.One2many(
        'campus.thesis', 'graduation_id', string='Graduating Theses',
    )
    participant_count = fields.Integer(
        string='Participants', compute='_compute_participant_count', store=True, copy=False,
    )

    _check_quota_non_negative = models.Constraint(
        'CHECK (quota >= 0)',
        "Graduation quota cannot be negative.",
    )
    _check_deadline_before_graduation = models.Constraint(
        'CHECK (registration_deadline IS NULL OR registration_deadline <= graduation_date)',
        "Registration deadline cannot be later than the graduation ceremony date.",
    )

    @api.depends('thesis_ids.state')
    def _compute_participant_count(self):
        for record in self:
            record.participant_count = 0
        saved = self.browse([sid for sid in self.ids if isinstance(sid, int)])
        if not saved:
            return
        counts = {
            schedule.id: count
            for schedule, count in self.env['campus.thesis'].sudo()._read_group(
                [('graduation_id', 'in', saved.ids), ('state', '!=', 'cancelled')],
                ['graduation_id'],
                ['__count'],
            )
            if schedule
        }
        for record in saved:
            record.participant_count = counts.get(record.id, 0)

    @api.depends('name', 'graduation_date')
    def _compute_display_name(self):
        for record in self:
            if record.graduation_date:
                record.display_name = f"{record.name} ({record.graduation_date})"
            else:
                record.display_name = record.name or ""

    def _lock_for_quota(self):
        """Serialize concurrent batch assignment under PostgreSQL REPEATABLE READ."""
        ids = tuple(sorted(self.ids))
        if not ids:
            return
        self.flush_recordset()
        self.env.cr.execute(SQL(
            "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE",
            SQL.identifier(self._table), ids,
        ))
        self.env.cr.execute(SQL(
            "UPDATE %s SET write_date = write_date WHERE id IN %s",
            SQL.identifier(self._table), ids,
        ))

    @api.constrains('graduation_date', 'registration_deadline', 'quota')
    def _check_schedule_validity(self):
        quota_checked = self.filtered(lambda r: r.quota > 0 and isinstance(r.id, int))
        if quota_checked:
            quota_checked._lock_for_quota()
            quota_checked.invalidate_recordset(['participant_count'])
        for record in self:
            if (
                record.registration_deadline
                and record.graduation_date
                and record.registration_deadline > record.graduation_date
            ):
                raise ValidationError(self.env._(
                    "Registration deadline cannot be after the graduation date."
                ))
            if record.quota < 0:
                raise ValidationError(self.env._("Participant quota cannot be negative."))
            if record.quota > 0 and record.participant_count > record.quota:
                raise ValidationError(self.env._(
                    "Participant quota cannot be lowered below active participants (%s).",
                    record.participant_count,
                ))

    @api.model_create_multi
    def create(self, vals_list):
        is_token = self.env.context.get('_schedule_state_token') is _SCHEDULE_STATE_TOKEN
        for vals in vals_list:
            if not self.env.su and 'participant_count' in vals:
                raise AccessError(self.env._("Participant count is computed automatically and cannot be set directly."))
            if not self.env.su and not is_token and vals.get('state') and vals['state'] != 'open':
                raise ValidationError(self.env._("New graduation schedules must start in Open status."))
        return super().create(vals_list)

    def write(self, vals):
        is_token = self.env.context.get('_schedule_state_token') is _SCHEDULE_STATE_TOKEN
        if not self.env.su and 'participant_count' in vals:
            raise AccessError(self.env._("Participant count is computed automatically and cannot be modified directly."))
        if 'state' in vals and not is_token:
            changing = self.filtered(lambda r: r.state != vals['state'])
            if changing:
                raise ValidationError(self.env._(
                    "Graduation schedule status cannot be changed directly; use the Close, Reopen, or Complete buttons."
                ))
        return super().write(vals)

    @api.model
    def _get_nearest_schedule(self, as_of=None, lock=False):
        """Return the earliest open graduation schedule accepting graduates."""
        today = as_of or self.env['academic.year']._campus_today()
        candidates = self.search([
            ('state', '=', 'open'),
            ('graduation_date', '>=', today),
            '|',
            ('registration_deadline', '=', False),
            ('registration_deadline', '>=', today),
        ], order='graduation_date asc, id asc')
        for schedule in candidates:
            if schedule.quota > 0 and schedule.participant_count >= schedule.quota:
                continue
            if lock:
                schedule._lock_for_quota()
                schedule.invalidate_recordset([
                    'participant_count', 'state', 'quota', 'graduation_date', 'registration_deadline',
                ])
                if (
                    schedule.state != 'open'
                    or not schedule.graduation_date
                    or schedule.graduation_date < today
                    or (schedule.registration_deadline and schedule.registration_deadline < today)
                ):
                    continue
            if schedule.quota > 0 and schedule.participant_count >= schedule.quota:
                continue
            return schedule
        return self.browse()

    def _require_schedule_manager(self):
        if not (
            self.env.su
            or self.env.user.has_group('campus_core.group_campus_academic_staff')
            or self.env.user.has_group('campus_core.group_campus_administrator')
        ):
            raise AccessError(self.env._(
                "Only Academic Staff or Campus Administrators can manage graduation schedules."
            ))

    def _set_schedule_state(self, new_state):
        return self.with_context(_schedule_state_token=_SCHEDULE_STATE_TOKEN).write({'state': new_state})

    def action_close(self):
        self._require_schedule_manager()
        if self.filtered(lambda r: r.state != 'open'):
            raise UserError(self.env._("Only Open graduation schedules can be closed."))
        self._set_schedule_state('closed')

    def action_reopen(self):
        self._require_schedule_manager()
        if self.filtered(lambda r: r.state != 'closed'):
            raise UserError(self.env._("Only Closed graduation schedules can be reopened."))
        self._set_schedule_state('open')

    def action_complete(self):
        self._require_schedule_manager()
        if self.filtered(lambda r: r.state not in ('open', 'closed')):
            raise UserError(self.env._("This graduation schedule is already completed."))
        self._set_schedule_state('completed')

    def unlink(self):
        self._require_schedule_manager()
        if self.filtered('thesis_ids'):
            raise ValidationError(self.env._(
                "Graduation schedules with assigned students cannot be deleted."
            ))
        return super().unlink()

    def action_open_participants(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Graduating Students"),
            'res_model': 'campus.thesis',
            'view_mode': 'list,form',
            'domain': [('graduation_id', '=', self.id), ('state', '!=', 'cancelled')],
            'context': dict(self.env.context, create=False),
        }
