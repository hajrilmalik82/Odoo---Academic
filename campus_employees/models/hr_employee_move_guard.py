from odoo import fields, models
from odoo.exceptions import ValidationError


class HrEmployeeMoveGuard(models.Model):
    """Prevent moving, archiving, or deleting academic employees with active commitments."""

    _inherit = 'hr.employee'

    _MOVE_FIELDS = ('faculty_id', 'program_id', 'academic_role')

    def _filtered_moving(self, vals):
        """Return employees in ``self`` whose faculty, programme, or academic role changes.

        Filling a profile in for the first time (empty -> set) is not treated as a move.
        """
        moving = self.browse()
        for employee in self:
            for name in self._MOVE_FIELDS:
                if name not in vals:
                    continue
                current = employee[name]
                if not current:
                    continue
                before = current.id if name.endswith('_id') else current
                if vals[name] != before:
                    moving |= employee
                    break
        return moving

    def _what_still_points_by_employee(self):
        """Return ``{employee_id: [messages]}`` across ``self`` using batched queries.

        During moves or archiving, only active commitments block (active academic
        years for schedules, active/future sessions, and non-graduated/non-dropout
        advisees). During permanent deletion (``_campus_unlink_check``), all
        historical references block to preserve referential integrity.
        """
        saved = self.browse([eid for eid in self.ids if isinstance(eid, int)])
        if not saved:
            return {}
        include_history = bool(self.env.context.get('_campus_unlink_check'))
        by_emp = {emp.id: [] for emp in saved}

        for faculty in self.env['academic.faculty'].sudo().search_read(
            [('dean_id', 'in', saved.ids)], ['dean_id', 'name'],
        ):
            by_emp[faculty['dean_id'][0]].append(
                self.env._("Dean of %(faculty)s", faculty=faculty['name'])
            )

        for program in self.env['academic.program'].sudo().search_read(
            [('head_id', 'in', saved.ids)], ['head_id', 'name'],
        ):
            by_emp[program['head_id'][0]].append(
                self.env._("Head of %(program)s", program=program['name'])
            )

        schedule_domain = [('lecturer_id', 'in', saved.ids)]
        if not include_history:
            schedule_domain.append(('class_id.academic_year_id.active', '=', True))
        schedules = self.env['academic.class.schedule'].sudo().search(schedule_domain)
        schedules_by_emp = {}
        for schedule in schedules:
            schedules_by_emp.setdefault(schedule.lecturer_id.id, []).append(schedule)
        for emp_id, emp_schedules in schedules_by_emp.items():
            subjects = sorted({
                sched.class_id.subject_id.name
                for sched in emp_schedules
                if sched.class_id.subject_id.name
            })
            by_emp[emp_id].append(self.env._(
                "Teaching %(count)s weekly schedule(s): %(subjects)s",
                count=len(emp_schedules),
                subjects=", ".join(subjects) or "-",
            ))

        session_domain = [('lecturer_id', 'in', saved.ids)]
        if not include_history:
            session_domain += [
                '|',
                ('class_id.academic_year_id.active', '=', True),
                ('end_datetime', '>=', fields.Datetime.now()),
            ]
        session_groups = self.env['academic.class.session'].sudo()._read_group(
            session_domain, groupby=['lecturer_id'], aggregates=['__count'],
        )
        for emp, count in session_groups:
            if count:
                by_emp[emp.id].append(self.env._("Named on %(count)s class session(s)", count=count))

        partner_domain = [('academic_advisor_id', 'in', saved.ids)]
        if not include_history:
            partner_domain.append(('student_status', 'in', ('active', 'leave')))
        archived_aware_partners = self.env['res.partner'].sudo().with_context(active_test=False)
        advisee_counts = {
            emp.id: count
            for emp, count in archived_aware_partners._read_group(
                partner_domain, groupby=['academic_advisor_id'], aggregates=['__count'],
            )
            if emp
        }
        if advisee_counts:
            sample_names = {}
            for row in archived_aware_partners.search_read(
                partner_domain, ['academic_advisor_id', 'name'],
            ):
                emp_id = row['academic_advisor_id'][0]
                names = sample_names.setdefault(emp_id, [])
                if len(names) < 5:
                    names.append(row['name'] or '-')
            for emp_id, count in advisee_counts.items():
                names = sample_names.get(emp_id, [])
                by_emp[emp_id].append(self.env._(
                    "Academic advisor to %(count)s student(s): %(names)s",
                    count=count,
                    names=", ".join(names) + ("..." if count > 5 else ""),
                ))

        return by_emp

    def _what_still_points_here(self):
        """Return every active/historical commitment pointing at this single employee."""
        self.ensure_one()
        return self._what_still_points_by_employee().get(self.id, [])

    def _assert_nothing_still_attached(self, action='move'):
        """Refuse a move/archive/delete while anything still points at the employee."""
        if not self:
            return
        by_emp = self._what_still_points_by_employee()
        for employee in self:
            attached = by_emp.get(employee.id, [])
            if not attached:
                continue
            items_text = "\n".join("  - %s" % item for item in attached)
            if action == 'archive':
                raise ValidationError(self.env._(
                    "%(person)s cannot be archived yet."
                    " These still point at them:\n\n%(items)s\n\n"
                    "Reassign or clear them first, then make this change.",
                    person=employee.name,
                    items=items_text,
                ))
            if action == 'delete':
                raise ValidationError(self.env._(
                    "%(person)s cannot be deleted yet."
                    " These still point at them:\n\n%(items)s\n\n"
                    "Reassign or clear them first, then make this change.",
                    person=employee.name,
                    items=items_text,
                ))
            raise ValidationError(self.env._(
                "%(person)s cannot be moved to another faculty or programme yet."
                " These still point at them:\n\n%(items)s\n\n"
                "Reassign or clear them first, then make this change.",
                person=employee.name,
                items=items_text,
            ))
