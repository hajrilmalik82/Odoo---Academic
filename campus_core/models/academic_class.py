import logging
from odoo import api, fields, models, Command
from odoo.exceptions import ValidationError
from datetime import datetime, time, timedelta
import pytz

from .campus_mixins import _lock_and_touch_rows

_logger = logging.getLogger(__name__)


class AcademicClass(models.Model):
    _name = 'academic.class'
    _description = 'Academic Class'
    _order = 'name'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Class Name', compute='_compute_class_name', store=True, tracking=True)
    subject_id = fields.Many2one('academic.subject', string='Subject', required=True, tracking=True, ondelete='restrict', index=True)
    academic_year_id = fields.Many2one('academic.year', string='Academic Year', required=True, tracking=True, ondelete='restrict', index=True)
    start_date = fields.Date(string='Start Date', required=True, tracking=True, help="Starting point for Generate Sessions. The number of meetings comes from Settings.")
    class_capacity_display = fields.Char(string='Total Class Capacity', compute='_compute_class_capacity_display')
    schedule_ids = fields.One2many('academic.class.schedule', 'class_id', string='Schedules')
    student_line_ids = fields.One2many('academic.krs.line', 'class_id', string='Students')
    session_ids = fields.One2many('academic.class.session', 'class_id', string='Sessions')

    _unique_subject_academic_year = models.Constraint(
        'UNIQUE (subject_id, academic_year_id)',
        "A class for this subject already exists in the selected academic year.",
    )

    @api.depends('subject_id.name', 'academic_year_id.name', 'academic_year_id.term_type')
    def _compute_class_name(self):
        for record in self:
            if record.subject_id and record.academic_year_id:
                canonical_year = record.academic_year_id.with_context(lang='en_US').display_name
                record.name = f"{record.subject_id.name} - {canonical_year}"
            else:
                record.name = "New Class"

    @api.depends('subject_id.name', 'academic_year_id.name', 'academic_year_id.term_type')
    @api.depends_context('lang')
    def _compute_display_name(self):
        for record in self:
            if record.subject_id and record.academic_year_id:
                record.display_name = f"{record.subject_id.name} - {record.academic_year_id.display_name}"
            else:
                record.display_name = self.env._("New Class")

    @api.constrains('subject_id', 'academic_year_id')
    def _check_academic_year_consistency(self):
        for record in self:
            if (
                record.subject_id.term_type
                and record.academic_year_id.term_type
                and record.subject_id.term_type not in ('both', record.academic_year_id.term_type)
            ):
                raise ValidationError(self.env._(
                    "Subject '%(subject)s' is not offered in %(year)s."
                ) % {
                    'subject': record.subject_id.display_name,
                    'year': record.academic_year_id.display_name,
                })
        schedules = self.sudo().schedule_ids
        if schedules:
            schedules._check_schedule_overlap()
        student_lines = self.sudo().student_line_ids
        if student_lines:
            student_lines._check_schedule_academic_year()
            student_lines._check_schedule_subject()

    @api.depends('schedule_ids.room_capacity', 'student_line_ids', 'student_line_ids.state', 'student_line_ids.schedule_id')
    def _compute_class_capacity_display(self):
        """Seats across every section of this class.

        Capacity is a property of each section's room, so the class total is the
        sum of its sections. It used to be min(), which reported the whole class
        as limited by its smallest room while counting students from all of them.
        """
        # One grouped query for every section on the page, instead of one COUNT
        # per section per class.
        counts = self.schedule_ids._enrolled_counts()
        for record in self:
            total_capacity = sum(record.schedule_ids.mapped('room_capacity'))
            total_students = sum(
                counts.get(schedule.id, 0) for schedule in record.schedule_ids
            )
            record.class_capacity_display = f"{total_students} / {total_capacity}"

    def action_generate_sessions(self):
        self.ensure_one()
        if not self.start_date:
            raise ValidationError(self.env._("Please set a Start Date to generate sessions."))
        if not self.schedule_ids:
            raise ValidationError(self.env._("Please define at least one schedule to generate sessions."))

        # Sessions that have already started are history: attendance, notes and
        # room changes may hang off them. Regenerating used to delete every
        # session without warning, so re-running this after the term began threw
        # that away silently.
        started = self.session_ids.filtered(
            lambda session: session.start_datetime and session.start_datetime <= fields.Datetime.now()
        )
        if started:
            raise ValidationError(self.env._(
                "%(count)s session(s) of this class have already started. Delete them "
                "manually first if you really mean to rebuild the schedule."
            ) % {'count': len(started)})
        self.session_ids.unlink()

        # The campus timezone, not the timezone of whoever happens to click the
        # button. Taking it from env.user.tz meant two administrators in
        # different timezones produced different UTC times for the same class.
        user_tz = pytz.timezone(self.env['academic.year']._campus_tz())

        # How many weekly meetings a term has is institution policy, not a
        # constant. It used to be range(14) buried in the loop below.
        sessions_per_term = self.env['res.config.settings']._get_sessions_per_term()

        sessions = []
        # fields.Date.from_string is a deprecated alias marked for removal in the
        # framework, and a no-op here: start_date is a Date field, so the ORM
        # already hands back a datetime.date. Read once, outside the loop.
        current_date = self.start_date
        for schedule in self.schedule_ids:
            # Find the first date matching schedule.day_of_week
            # weekday() returns 0 for Monday, 6 for Sunday
            target_weekday = int(schedule.day_of_week)
            days_ahead = target_weekday - current_date.weekday()
            if days_ahead < 0:
                days_ahead += 7
            first_session_date = current_date + timedelta(days=days_ahead)

            for i in range(sessions_per_term):
                session_date = first_session_date + timedelta(weeks=i)

                # Add minutes to midnight instead of building time(hour, minute).
                # A Float hour cannot be fed to time() safely: 24.0 is out of
                # range, and so is anything whose fraction rounds up to 60
                # minutes, such as 23.999 or 8.999. Both used to crash session
                # generation even though _check_time_range accepted them.
                # timedelta also gives the right answer for a class ending at
                # 24:00, which lands on midnight of the following day.
                day_start = datetime.combine(session_date, time())
                local_start_dt = day_start + timedelta(minutes=round(schedule.start_time * 60))
                local_end_dt = day_start + timedelta(minutes=round(schedule.end_time * 60))

                utc_start_dt = user_tz.localize(local_start_dt).astimezone(pytz.utc).replace(tzinfo=None)
                utc_end_dt = user_tz.localize(local_end_dt).astimezone(pytz.utc).replace(tzinfo=None)

                sessions.append(Command.create({
                    'name': self.env._("Session %(num)s (%(code)s): %(name)s") % {
                        'num': i + 1,
                        'code': schedule.class_code or '-',
                        'name': self.name,
                    },
                    'start_datetime': utc_start_dt,
                    'end_datetime': utc_end_dt,
                    'room_id': schedule.room_id.id,
                    'lecturer_id': schedule.lecturer_id.id,
                }))

        self.write({'session_ids': sessions})
        _logger.info("Generated %d sessions for class %s", len(sessions), self.name)

    def copy(self, default=None):
        raise ValidationError(self.env._(
            "Academic classes cannot be duplicated directly because each subject can only have one class per academic year."
        ))

    def unlink(self):
        # Invoke schedule_ids.unlink() explicitly before SQL cascade would run,
        # so AcademicClassSchedule.unlink() blocks deletion whenever KRS or KHS
        # grade lines still reference any schedule of this class.
        if self.schedule_ids:
            self.schedule_ids.unlink()
        return super().unlink()



class AcademicClassSession(models.Model):
    _name = 'academic.class.session'
    _description = 'Academic Class Session'
    _order = 'start_datetime'

    name = fields.Char(string='Name', required=True)
    class_id = fields.Many2one('academic.class', string='Class', required=True, ondelete='cascade', index=True)
    start_datetime = fields.Datetime(string='Start Datetime', required=True, index=True)
    end_datetime = fields.Datetime(string='End Datetime', required=True, index=True)
    room_id = fields.Many2one('campus.room', string='Room', index=True)
    lecturer_id = fields.Many2one('hr.employee', string='Lecturer', index=True)

    _room_window_index = models.Index("(room_id, start_datetime, end_datetime)")
    _lecturer_window_index = models.Index("(lecturer_id, start_datetime, end_datetime)")
    # Carried for the dynamic domain campus_employees puts on lecturer_id, the
    # same way academic.class.schedule carries them. A dynamic domain is
    # evaluated by the client against the form, so a field it reads has to be
    # present there - which is why both appear, invisible, in the session form.
    class_program_id = fields.Many2one('academic.program', related='class_id.subject_id.program_id')
    class_faculty_id = fields.Many2one('academic.faculty', related='class_id.subject_id.faculty_id')

    @api.constrains('start_datetime', 'end_datetime')
    def _check_session_datetime(self):
        for record in self:
            if (
                record.start_datetime
                and record.end_datetime
                and record.end_datetime <= record.start_datetime
            ):
                raise ValidationError(self.env._("Session end datetime must be after start datetime."))

    @api.constrains('start_datetime', 'end_datetime', 'room_id', 'lecturer_id')
    def _check_session_overlap(self):
        """Room and lecturer double-booking on a single session.

        academic.class.schedule already refuses this for the weekly pattern, so
        generated sessions start out sound. But the session form is editable -
        a stand-in lecturer for one week and a room change are both real needs -
        and nothing re-checked an edited session. Moving one meeting into a room
        that another class occupies went through silently, and the clash only
        showed up when two groups arrived at the same door.

        Batched the same way _check_schedule_overlap is: the candidates for the
        whole window are read once and compared in Python, so importing or
        regenerating a term does not cost two queries per session. Comparing in
        Python also catches two sessions created in the SAME batch, which a
        per-record search against the table never would.
        """
        relevant = self.filtered(lambda s: s.start_datetime and s.end_datetime)
        if not relevant:
            return
        # Serialize concurrent session bookings for the same room or lecturer
        # under PostgreSQL REPEATABLE READ. Advisory locks alone do not refresh
        # an already-taken snapshot, so we lock and touch the contending room
        # and lecturer rows in deterministic table/ID order to force a 40001
        # serialization conflict and Odoo retry on races.
        self.flush_recordset()
        for model_name, raw_ids in (
            ('campus.room', relevant.room_id.ids),
            ('hr.employee', relevant.lecturer_id.ids),
        ):
            _lock_and_touch_rows(self.env, model_name, raw_ids)
        # One window covering the batch. Narrower than "every session", and it
        # cannot miss a clash: anything overlapping a record in self must start
        # before the latest end and end after the earliest start.
        candidates = self.sudo().search([
            ('start_datetime', '<', max(relevant.mapped('end_datetime'))),
            ('end_datetime', '>', min(relevant.mapped('start_datetime'))),
            '|', ('room_id', 'in', relevant.room_id.ids),
            ('lecturer_id', 'in', relevant.lecturer_id.ids),
        ])
        by_room = {}
        by_lecturer = {}
        for other in candidates:
            if other.room_id:
                by_room.setdefault(other.room_id.id, []).append(other)
            if other.lecturer_id:
                by_lecturer.setdefault(other.lecturer_id.id, []).append(other)
        for record in relevant:
            if record.room_id:
                for other in by_room.get(record.room_id.id, ()):
                    if other.id != record.id and record.start_datetime < other.end_datetime and record.end_datetime > other.start_datetime:
                        raise ValidationError(self.env._(
                            "Room %(room)s is already taken by %(other)s at that time."
                        ) % {'room': record.room_id.display_name, 'other': other.name})
            if record.lecturer_id:
                for other in by_lecturer.get(record.lecturer_id.id, ()):
                    if other.id != record.id and record.start_datetime < other.end_datetime and record.end_datetime > other.start_datetime:
                        raise ValidationError(self.env._(
                            "%(lecturer)s is already teaching %(other)s at that time."
                        ) % {'lecturer': record.lecturer_id.name, 'other': other.name})
