from odoo import api, models
from odoo.exceptions import AccessError
from odoo.addons.campus_core.portal_utils import is_valid_pg_int4_id


class CampusAnalyticsDashboard(models.AbstractModel):
    """Read-only aggregation service powering the Campus Executive Dashboard.

    All queries run under the caller's own permissions (no blanket ``sudo()``),
    so record rules — including faculty/program jurisdiction rules from
    ``campus_employees`` — automatically scope every KPI, chart, and drill-down.
    Optional modules (``campus_pmb``, ``campus_thesis``) are detected dynamically
    so ``campus_analytics`` stays decoupled and installable with ``campus_core`` alone.
    """

    _name = 'campus.analytics.dashboard'
    _description = 'Campus Analytics Dashboard Service'

    _KRS_STATE_ORDER = ('draft', 'submitted', 'revision', 'approved', 'locked', 'rejected')
    _STUDENT_STATUS_ORDER = ('active', 'leave', 'graduated', 'dropout')
    _PMB_STATE_ORDER = ('draft', 'submitted', 'verified', 'accepted', 'rejected')
    _THESIS_STAGE_GROUPS = (
        ('proposal', ('draft', 'supervisor_approval', 'supervisor_rejected', 'proposal', 'proposal_approved')),
        ('thesis', ('thesis',)),
        ('yudisium', ('yudisium_docs', 'yudisium_supervisor', 'yudisium_advisor', 'yudisium_dean')),
        ('graduated', ('graduated',)),
        ('cancelled', ('cancelled',)),
    )

    @api.model
    def _check_dashboard_access(self):
        if self.env.su:
            return
        if not (
            self.env.user.has_group('campus_core.group_campus_administrator')
            or self.env.user.has_group('campus_core.group_campus_academic_staff')
        ):
            raise AccessError(self.env._(
                "Only Campus Administrators and Academic Staff can access the Campus Analytics Dashboard."
            ))

    @api.model
    def _parse_filter_id(self, raw_id, model_name):
        if not raw_id:
            return False
        try:
            rec_id = int(raw_id)
        except (TypeError, ValueError):
            return False
        if not is_valid_pg_int4_id(rec_id):
            return False
        rec = self.env[model_name].browse(rec_id).exists()
        return rec.id if rec else False

    @api.model
    def _get_filter_options(self, faculty_id=False):
        years = self.env['academic.year'].search_read(
            [], ['id', 'name', 'display_name', 'term_type'], order='name desc, term_type asc, id desc',
        )
        faculties = self.env['academic.faculty'].search_read(
            [], ['id', 'name', 'code'], order='name asc',
        )
        prog_domain = [('faculty_id', '=', faculty_id)] if faculty_id else []
        programs = self.env['academic.program'].search_read(
            prog_domain, ['id', 'name', 'code', 'faculty_id'], order='name asc',
        )
        return {
            'academic_years': years,
            'faculties': faculties,
            'programs': programs,
        }

    @api.model
    def _build_org_domain(self, faculty_id, program_id, faculty_field='faculty_id', program_field='program_id'):
        domain = []
        if faculty_id:
            domain.append((faculty_field, '=', faculty_id))
        if program_id:
            domain.append((program_field, '=', program_id))
        return domain

    @api.model
    def _get_student_metrics(self, faculty_id, program_id):
        Partner = self.env['res.partner']
        base_domain = [('is_student', '=', True)] + self._build_org_domain(faculty_id, program_id)

        status_counts = {key: 0 for key in self._STUDENT_STATUS_ORDER}
        for status, count in Partner._read_group(base_domain, ['student_status'], ['__count']):
            if status in status_counts:
                status_counts[status] = count

        total_students = sum(status_counts.values())
        active_students = status_counts['active']

        graded_domain = base_domain + [('graded_credits', '>', 0)]
        cgpa_avg = 0.0
        graded_count = 0
        for (avg_val, count) in Partner._read_group(graded_domain, [], ['cgpa:avg', '__count']):
            cgpa_avg = round(avg_val or 0.0, 2)
            graded_count = count or 0

        cgpa_bands = [
            {
                'key': 'probation',
                'label': self.env._('< 2.00 (Probation)'),
                'count': Partner.search_count(graded_domain + [('cgpa', '<', 2.0)]),
            },
            {
                'key': 'fair',
                'label': self.env._('2.00 - 2.74'),
                'count': Partner.search_count(graded_domain + [('cgpa', '>=', 2.0), ('cgpa', '<', 2.75)]),
            },
            {
                'key': 'good',
                'label': self.env._('2.75 - 3.49'),
                'count': Partner.search_count(graded_domain + [('cgpa', '>=', 2.75), ('cgpa', '<', 3.5)]),
            },
            {
                'key': 'cum_laude',
                'label': self.env._('>= 3.50 (Cum Laude)'),
                'count': Partner.search_count(graded_domain + [('cgpa', '>=', 3.5)]),
            },
        ]

        program_breakdown = []
        active_domain = base_domain + [('student_status', '=', 'active')]
        prog_rows = Partner._read_group(
            active_domain, ['program_id'], ['__count', 'cgpa:avg'], order='__count desc', limit=10,
        )
        for program, count, avg_cgpa in prog_rows:
            program_breakdown.append({
                'id': program.id if program else False,
                'name': program.name if program else self.env._('Unassigned'),
                'student_count': count,
                'avg_cgpa': round(avg_cgpa or 0.0, 2),
            })

        return {
            'total': total_students,
            'active': active_students,
            'graduated': status_counts['graduated'],
            'leave': status_counts['leave'],
            'dropout': status_counts['dropout'],
            'graded_count': graded_count,
            'avg_cgpa': cgpa_avg,
            'probation_count': cgpa_bands[0]['count'],
            'cgpa_bands': cgpa_bands,
            'by_program': program_breakdown,
        }

    @api.model
    def _get_krs_metrics(self, academic_year_id, faculty_id, program_id):
        Krs = self.env['academic.krs']
        domain = self._build_org_domain(faculty_id, program_id)
        if academic_year_id:
            domain.append(('academic_year_id', '=', academic_year_id))

        state_labels = dict(Krs._fields['state']._description_selection(self.env))
        counts_by_state = {state: 0 for state in self._KRS_STATE_ORDER}
        for state, count in Krs._read_group(domain, ['state'], ['__count']):
            if state in counts_by_state:
                counts_by_state[state] = count

        total = sum(counts_by_state.values())
        finalized = counts_by_state['approved'] + counts_by_state['locked']
        approval_rate = round((finalized / total) * 100.0, 1) if total else 0.0

        return {
            'total': total,
            'pending_review': counts_by_state['submitted'],
            'approved_or_locked': finalized,
            'approval_rate': approval_rate,
            'by_state': [
                {
                    'state': state,
                    'label': state_labels.get(state, state),
                    'count': counts_by_state[state],
                }
                for state in self._KRS_STATE_ORDER
            ],
        }

    @api.model
    def _get_schedule_and_lecturer_metrics(self, academic_year_id, faculty_id, program_id):
        Schedule = self.env['academic.class.schedule']
        domain = []
        if academic_year_id:
            domain.append(('class_id.academic_year_id', '=', academic_year_id))
        if faculty_id:
            domain.append(('class_id.subject_id.faculty_id', '=', faculty_id))
        if program_id:
            domain.append(('class_id.subject_id.program_id', '=', program_id))

        schedules = Schedule.search(domain)
        enrolled_map = schedules._enrolled_counts() if schedules else {}

        total_capacity = 0
        total_enrolled = 0
        near_full = []
        for sched in schedules:
            cap = sched.room_capacity or 0
            taken = enrolled_map.get(sched.id, 0)
            total_capacity += cap
            total_enrolled += taken
            if cap > 0:
                pct = round((taken / cap) * 100.0, 1)
                if pct >= 85.0:
                    near_full.append({
                        'id': sched.id,
                        'name': sched.display_name,
                        'room': sched.room_id.name or '-',
                        'enrolled': taken,
                        'capacity': cap,
                        'occupancy_pct': pct,
                    })

        near_full.sort(key=lambda row: (-row['occupancy_pct'], -row['enrolled'], row['id']))
        avg_occupancy = round((total_enrolled / total_capacity) * 100.0, 1) if total_capacity else 0.0

        lecturer_load = []
        if schedules:
            lec_rows = Schedule._read_group(
                domain + [('lecturer_id', '!=', False)],
                ['lecturer_id'],
                ['__count'],
                order='__count desc',
                limit=8,
            )
            for lecturer, count in lec_rows:
                lecturer_load.append({
                    'id': lecturer.id,
                    'name': lecturer.name,
                    'section_count': count,
                })

        return {
            'total_sections': len(schedules),
            'total_enrolled': total_enrolled,
            'total_capacity': total_capacity,
            'avg_occupancy_pct': avg_occupancy,
            'near_full_sections': near_full[:6],
            'lecturer_load': lecturer_load,
        }

    @api.model
    def _get_pmb_metrics(self, academic_year_id, faculty_id, program_id):
        if 'campus.admission' not in self.env:
            return {'installed': False}
        Admission = self.env['campus.admission']
        if not Admission.has_access('read'):
            return {'installed': False}

        domain = self._build_org_domain(faculty_id, program_id)
        if academic_year_id:
            domain.append(('academic_year_id', '=', academic_year_id))

        state_labels = dict(Admission._fields['state']._description_selection(self.env))
        counts = {state: 0 for state in self._PMB_STATE_ORDER}
        for state, count in Admission._read_group(domain, ['state'], ['__count']):
            if state in counts:
                counts[state] = count

        total = sum(counts.values())
        accepted = counts['accepted']
        acceptance_rate = round((accepted / total) * 100.0, 1) if total else 0.0

        return {
            'installed': True,
            'total': total,
            'accepted': accepted,
            'pending': counts['submitted'] + counts['verified'],
            'acceptance_rate': acceptance_rate,
            'by_state': [
                {
                    'state': state,
                    'label': state_labels.get(state, state),
                    'count': counts[state],
                }
                for state in self._PMB_STATE_ORDER
            ],
        }

    @api.model
    def _get_thesis_metrics(self, academic_year_id, faculty_id, program_id):
        if 'campus.thesis' not in self.env:
            return {'installed': False}
        Thesis = self.env['campus.thesis']
        if not Thesis.has_access('read'):
            return {'installed': False}

        domain = self._build_org_domain(faculty_id, program_id)
        if academic_year_id:
            domain.append(('academic_year_id', '=', academic_year_id))

        raw_counts = {}
        for state, count in Thesis._read_group(domain, ['state'], ['__count']):
            raw_counts[state] = count

        stage_labels = {
            'proposal': self.env._('Proposal Stage'),
            'thesis': self.env._('Thesis Writing'),
            'yudisium': self.env._('Yudisium Clearance'),
            'graduated': self.env._('Graduated'),
            'cancelled': self.env._('Cancelled'),
        }
        by_stage = []
        for group_key, states in self._THESIS_STAGE_GROUPS:
            by_stage.append({
                'stage': group_key,
                'label': stage_labels[group_key],
                'count': sum(raw_counts.get(st, 0) for st in states),
            })

        total = sum(raw_counts.values())
        graduated = raw_counts.get('graduated', 0)
        active = total - graduated - raw_counts.get('cancelled', 0)

        avg_progress = 0.0
        active_domain = domain + [('state', 'not in', ('graduated', 'cancelled'))]
        for (avg_val,) in Thesis._read_group(active_domain, [], ['overall_progress:avg']):
            avg_progress = round(avg_val or 0.0, 1)

        return {
            'installed': True,
            'total': total,
            'active': active,
            'graduated': graduated,
            'avg_progress': avg_progress,
            'by_stage': by_stage,
        }

    @api.model
    def get_dashboard_data(self, academic_year_id=None, faculty_id=None, program_id=None):
        """Return aggregated KPIs, chart datasets, and filter options for the executive dashboard."""
        self._check_dashboard_access()

        year_id = self._parse_filter_id(academic_year_id, 'academic.year')
        fac_id = self._parse_filter_id(faculty_id, 'academic.faculty')
        prog_id = self._parse_filter_id(program_id, 'academic.program')

        # If a program filter is set alongside a conflicting faculty, clear the stale program.
        if prog_id and fac_id:
            prog = self.env['academic.program'].browse(prog_id)
            if prog.faculty_id.id != fac_id:
                prog_id = False

        # Default to the latest active academic year on initial load (academic_year_id is None).
        if academic_year_id is None:
            current_year = self.env['academic.year'].search([], limit=1)
            if current_year:
                year_id = current_year.id

        return {
            'filters': {
                'academic_year_id': year_id,
                'faculty_id': fac_id,
                'program_id': prog_id,
            },
            'options': self._get_filter_options(faculty_id=fac_id),
            'students': self._get_student_metrics(fac_id, prog_id),
            'krs': self._get_krs_metrics(year_id, fac_id, prog_id),
            'schedules': self._get_schedule_and_lecturer_metrics(year_id, fac_id, prog_id),
            'pmb': self._get_pmb_metrics(year_id, fac_id, prog_id),
            'thesis': self._get_thesis_metrics(year_id, fac_id, prog_id),
        }
