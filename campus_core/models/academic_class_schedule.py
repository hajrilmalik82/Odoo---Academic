from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import SQL


class AcademicClassSchedule(models.Model):
    _name = 'academic.class.schedule'
    _description = 'Academic Class Schedule'
    # The model has no `name` column, so _rec_name's default left name_search
    # with nothing to match on and every schedule dropdown returned the whole
    # table whatever was typed. _rec_names_search is what fixed that; _rec_name
    # is deliberately absent. Pointing it at display_name - a compute with no
    # inverse - would make the first quick-create from a schedule dropdown fail
    # with a required-field error on day_of_week and nothing naming _rec_name.
    # display_name itself is computed below.
    _rec_names_search = ['class_code', 'class_id.name', 'room_id.name']

    class_id = fields.Many2one('academic.class', string='Class', required=True, ondelete='restrict', index=True)
    class_program_id = fields.Many2one('academic.program', related='class_id.subject_id.program_id')
    class_faculty_id = fields.Many2one('academic.faculty', related='class_id.subject_id.faculty_id')
    class_code = fields.Char(string='Class Code (A/B/C)', required=True, default="A")
    day_of_week = fields.Selection([
        ('0', 'Monday'),
        ('1', 'Tuesday'),
        ('2', 'Wednesday'),
        ('3', 'Thursday'),
        ('4', 'Friday'),
        ('5', 'Saturday'),
        ('6', 'Sunday')
    ], string='Day of Week', required=True, index=True)
    start_time = fields.Float(string='Start Time', required=True)
    end_time = fields.Float(string='End Time', required=True)
    room_id = fields.Many2one('campus.room', string='Room', required=True, index=True)
    room_capacity = fields.Integer(related='room_id.capacity', string='Capacity', readonly=True)
    # No domain here on purpose. Filtering this to academic lecturers needs
    # academic_role, program_id and faculty_id on hr.employee, and those belong
    # to campus_employees. campus_employees depends on campus_core, so campus_core
    # cannot depend back on it; referencing those fields here made campus_core
    # impossible to install on its own. campus_employees re-applies the domain.
    lecturer_id = fields.Many2one(
        'hr.employee',
        string='Lecturer',
        index=True,
    )
    enrolled_count = fields.Integer(string='Enrolled', compute='_compute_capacity_display')
    capacity_display = fields.Char(string='Capacity (Filled/Max)', compute='_compute_capacity_display')

    @api.constrains('start_time', 'end_time')
    def _check_time_range(self):
        for record in self:
            if record.start_time < 0 or record.end_time < 0:
                raise ValidationError(self.env._("Schedule times cannot be negative."))
            if record.start_time >= record.end_time:
                raise ValidationError(self.env._("Schedule end time must be after start time."))
            if round(record.end_time * 60) <= round(record.start_time * 60):
                raise ValidationError(self.env._("Schedule duration must be at least one minute."))
            if record.end_time > 24:
                raise ValidationError(self.env._("Schedule end time cannot be later than 24:00."))

    @api.constrains('class_id')
    def _check_linked_krs_lines_consistency(self):
        linked = self.env['academic.krs.line'].sudo().search([('schedule_id', 'in', self.ids)])
        if linked:
            linked._check_schedule_subject()
            linked._check_schedule_academic_year()

    @api.constrains('room_id')
    def _check_room_capacity_not_below_enrolled(self):
        counts = self._enrolled_counts()
        for record in self:
            enrolled = counts.get(record.id, 0)
            if enrolled and record.room_capacity < enrolled:
                raise ValidationError(self.env._(
                    "Room '%(room)s' (capacity %(capacity)s) is too small for schedule "
                    "'%(schedule)s', which already has %(enrolled)s enrolled student(s)."
                ) % {
                    'room': record.room_id.display_name,
                    'capacity': record.room_capacity,
                    'schedule': record.display_name,
                    'enrolled': enrolled,
                })

    def unlink(self):
        krs_count = self.env['academic.krs.line'].sudo().search_count([('schedule_id', 'in', self.ids)])
        if krs_count:
            raise ValidationError(self.env._(
                "Cannot delete class schedule(s) referenced by %s student KRS line(s)."
            ) % krs_count)
        khs_count = self.env['academic.khs.line'].sudo().search_count([('schedule_ids', 'in', self.ids)])
        if khs_count:
            raise ValidationError(self.env._(
                "Cannot delete class schedule(s) referenced by %s student KHS grade line(s)."
            ) % khs_count)
        return super().unlink()

    # A seat is only taken once the student's KRS has left their own hands.
    # Draft and rejected plans must not hold places for everyone else.
    _ENROLLED_KRS_STATES = ('submitted', 'approved', 'locked')

    def _enrolled_counts(self, exclude_krs=None, states=None):
        """Seats taken, for the whole recordset, in ONE query.

        This is the single definition of "enrolled". It used to be spelled out
        three separate ways, so the figure the validator blocked on and the
        figure shown on screen disagreed.

        Grouped rather than counted per section. Both list views read this for
        every row on the page, so the per-record form issued one COUNT per
        section: 40 classes of 3 sections cost 123 queries to paint one page,
        and the Schedules list cost one per row. Each of those joined
        academic_krs_line to academic_krs on an unindexed column.

        sudo() because a seat count is a capacity figure, not confidential: a
        student has to see a truthful 35 / 40 even though record rules stop them
        reading anyone else's KRS lines.

        :return: {schedule_id: count}, with an entry for every record in self.
        """
        if not self:
            return {}
        # ('state', ...) not ('krs_id.state', ...): academic.krs.line carries a
        # stored copy of the KRS state, so the whole domain stays on one table
        # and the COUNT can use the (schedule_id, state) index instead of
        # joining academic_krs_line to academic_krs on every seat check.
        domain = [
            ('schedule_id', 'in', self.ids),
            ('state', 'in', states or self._ENROLLED_KRS_STATES),
        ]
        if exclude_krs:
            domain.append(('krs_id', 'not in', exclude_krs.ids))
        groups = self.env['academic.krs.line'].sudo()._read_group(
            domain, ['schedule_id'], ['__count'],
        )
        taken = {schedule.id: count for schedule, count in groups}
        return {record.id: taken.get(record.id, 0) for record in self}

    def _enrolled_count(self, exclude_krs=None, states=None):
        """Seats taken in this one section. See _enrolled_counts.

        `states` widens what counts as taking a seat. The default is the strict
        definition used by the submission check; the mass-assign wizard passes
        the draft states too, because it writes schedules onto draft lines and
        would otherwise not see its own earlier run.
        """
        self.ensure_one()
        return self._enrolled_counts(exclude_krs=exclude_krs, states=states)[self.id]

    def _lock_for_enrolment(self):
        """Serialize concurrent enrolment into the same sections.

        Counting free seats and then taking one is a check-then-act, so during
        the KRS rush thirty students read the same free seat and all pass.

        A plain SELECT ... FOR UPDATE does not fix it here: Odoo runs on
        REPEATABLE READ (odoo/sql_db.py), so a transaction that waits on the
        lock still counts against its own older snapshot and sees the seat free.
        Touching the row instead makes the second writer fail with a
        serialization error, which Odoo retries on a fresh snapshot
        (odoo/service/model.py, up to 5 attempts).
        """
        if not self.ids:
            return
        # Flushed first so pending ORM writes are not clobbered by the raw
        # statement, and the table name comes from _table instead of a literal
        # so renaming the model cannot silently disable the lock.
        self.flush_recordset()
        ordered_ids = tuple(sorted(self.ids))
        # Acquire row locks in deterministic primary-key order first so
        # concurrent multi-section submissions cannot deadlock, then touch the
        # rows to force REPEATABLE READ serialization conflict on races.
        self.env.cr.execute(SQL(
            "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE",
            SQL.identifier(self._table), ordered_ids,
        ))
        self.env.cr.execute(SQL(
            "UPDATE %s SET write_date = write_date WHERE id IN %s",
            SQL.identifier(self._table), ordered_ids,
        ))

    def _overlaps_with(self, other):
        """Return True when two weekly schedules fall on the same day with overlapping times."""
        self.ensure_one()
        other.ensure_one()
        if not (self.day_of_week and other.day_of_week and self.day_of_week == other.day_of_week):
            return False
        s_start = round((self.start_time or 0.0) * 60)
        s_end = round((self.end_time or 0.0) * 60)
        o_start = round((other.start_time or 0.0) * 60)
        o_end = round((other.end_time or 0.0) * 60)
        return s_start < o_end and s_end > o_start

    @api.depends('room_capacity', 'class_id.student_line_ids.schedule_id', 'class_id.student_line_ids.state')
    def _compute_capacity_display(self):
        counts = self._enrolled_counts()
        for record in self:
            enrolled = counts.get(record.id, 0)
            record.enrolled_count = enrolled
            record.capacity_display = f"{enrolled} / {record.room_capacity}"

    @staticmethod
    def _format_float_time(value):
        """Render a Float hour as HH:MM.

        Carries the minutes properly, so a value such as 23.999 reads 24:00
        rather than the 23:60 the previous formatting produced, and midnight
        reads 00:00 rather than disappearing on a falsy check.
        """
        minutes = round((value or 0.0) * 60)
        return '{:02d}:{:02d}'.format(minutes // 60, minutes % 60)

    @api.depends('class_code', 'day_of_week', 'start_time', 'end_time')
    def _compute_display_name(self):
        # Translated labels; see academic.year._compute_display_name for why
        # the raw .selection attribute is the wrong source here.
        day_dict = dict(self._fields['day_of_week']._description_selection(self.env))
        for record in self:
            day_name = day_dict.get(record.day_of_week, '')
            start = self._format_float_time(record.start_time)
            end = self._format_float_time(record.end_time)
            # "Kelas" was baked into the f-string, so it could never be
            # translated. Everything user-facing goes through _().
            record.display_name = self.env._("Class %(code)s - %(day)s (%(start)s - %(end)s)") % {
                'code': record.class_code,
                'day': day_name,
                'start': start,
                'end': end,
            }

    @api.constrains('day_of_week', 'start_time', 'end_time', 'room_id', 'lecturer_id', 'class_id')
    def _check_schedule_overlap(self):
        """Room and lecturer double-booking, for the whole batch in one query.

        This used to be two searches per record, each joining
        academic_class_schedule to academic_class to read the academic year, so
        importing a 500-section timetable cost a thousand queries. Here the
        candidates for every (year, day) pair in the batch are read once and
        compared in Python. That also closes a real gap: two sections created
        in the same batch were only ever compared against rows already in the
        table, so a single import could place two classes in one room.
        """
        relevant = self.filtered(lambda record: record.day_of_week and record.class_id)
        if not relevant:
            return
        years = relevant.class_id.academic_year_id
        # Serialize concurrent schedule edits on the same room or lecturer under
        # PostgreSQL REPEATABLE READ. Advisory locks alone do not refresh an
        # already-taken snapshot, so we lock and touch the contending room and
        # lecturer rows in deterministic table/ID order to force a 40001
        # serialization conflict and Odoo retry on races.
        self.flush_recordset()
        for model_name, raw_ids in (
            ('campus.room', relevant.room_id.ids),
            ('hr.employee', relevant.lecturer_id.ids),
        ):
            ordered_ids = tuple(sorted(set(raw_ids)))
            if not ordered_ids:
                continue
            target_model = self.env[model_name]
            target_model.flush_model(['write_date'])
            self.env.cr.execute(SQL(
                "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE",
                SQL.identifier(target_model._table), ordered_ids,
            ))
            self.env.cr.execute(SQL(
                "UPDATE %s SET write_date = write_date WHERE id IN %s",
                SQL.identifier(target_model._table), ordered_ids,
            ))
        candidates = self.sudo().search([
            ('day_of_week', 'in', list(set(relevant.mapped('day_of_week')))),
            ('class_id.academic_year_id', 'in', years.ids),
        ])
        by_slot = {}
        for schedule in candidates:
            key = (schedule.class_id.academic_year_id.id, schedule.day_of_week)
            by_slot.setdefault(key, []).append(schedule)

        for record in relevant:
            key = (record.class_id.academic_year_id.id, record.day_of_week)
            for other in by_slot.get(key, ()):
                if other.id == record.id or not record._overlaps_with(other):
                    continue
                if record.room_id and other.room_id == record.room_id:
                    raise ValidationError(self.env._(
                        "Room overlap detected on %(schedule)s with %(other_class)s (%(other_schedule)s)."
                    ) % {
                        'schedule': record.display_name,
                        'other_class': other.class_id.display_name,
                        'other_schedule': other.display_name,
                    })
                if record.lecturer_id and other.lecturer_id == record.lecturer_id:
                    raise ValidationError(self.env._(
                        "Lecturer overlap detected on %(schedule)s with %(other_class)s (%(other_schedule)s)."
                    ) % {
                        'schedule': record.display_name,
                        'other_class': other.class_id.display_name,
                        'other_schedule': other.display_name,
                    })

        # Also protect already-enrolled students: moving an existing schedule's
        # day/time must not create a timetable clash on any submitted/approved/locked KRS.
        saved_relevant = relevant.filtered(lambda rec: isinstance(rec.id, int))
        if saved_relevant:
            enrolled_lines = self.env['academic.krs.line'].sudo().search([
                ('schedule_id', 'in', saved_relevant.ids),
                ('state', 'in', self._ENROLLED_KRS_STATES),
            ])
            if enrolled_lines:
                sibling_lines = self.env['academic.krs.line'].sudo().search([
                    ('krs_id', 'in', enrolled_lines.krs_id.ids),
                    ('schedule_id', '!=', False),
                ])
                lines_by_krs = {}
                for line in sibling_lines:
                    lines_by_krs.setdefault(line.krs_id.id, []).append(line)
                for line in enrolled_lines:
                    sched = line.schedule_id
                    for other_line in lines_by_krs.get(line.krs_id.id, ()):
                        if other_line.id == line.id or other_line.schedule_id == sched:
                            continue
                        if sched._overlaps_with(other_line.schedule_id):
                            raise ValidationError(self.env._(
                                "Cannot move schedule %(schedule)s: enrolled student %(student)s "
                                "already has %(other)s at an overlapping time on KRS %(krs)s."
                            ) % {
                                'schedule': sched.display_name,
                                'student': line.student_id.display_name,
                                'other': other_line.schedule_id.display_name,
                                'krs': line.krs_id.name,
                            })
