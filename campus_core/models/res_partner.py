from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from odoo.tools import float_compare

class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Exclude non-student rows (nim IS NULL / empty) so PostgreSQL indexes only
    # real student numbers in this single-company campus setup.
    _check_nim_unique = models.UniqueIndex(
        "(nim) WHERE nim IS NOT NULL AND nim <> ''",
        "Student ID (NIM) must be unique!",
    )

    is_student = fields.Boolean(string="Is a Student", default=False, index=True, copy=False)
    nim = fields.Char(string="Student ID (NIM)", copy=False)

    academic_advisor_id = fields.Many2one(
        'hr.employee',
        string="Academic Advisor",
        # btree_not_null, not index=True: the column is NULL for every contact
        # that is not a student, which is most of res_partner.
        index='btree_not_null',
    )
    # restrict, not the default set-null: deleting a programme used to blank the
    # Study Program and Faculty of every student enrolled in it, without warning.
    # A programme that is no longer offered should be archived, not deleted.
    program_id = fields.Many2one(
        'academic.program', string="Study Program", ondelete='restrict', index='btree_not_null',
    )
    faculty_id = fields.Many2one(
        'academic.faculty', related='program_id.faculty_id', string="Faculty",
        store=True, index='btree_not_null',
    )
    student_status = fields.Selection([
        ('active', 'Active'),
        ('leave', 'On Leave'),
        ('graduated', 'Graduated'),
        ('dropout', 'Drop Out')
    ], default='active', string="Student Status", index=True, tracking=True, copy=False)
    batch_year = fields.Char(string="Batch / Generation")

    khs_ids = fields.One2many(
        'academic.khs', 'student_id', string='KHS Records'
    )
    krs_ids = fields.One2many(
        'academic.krs', 'student_id', string='KRS Records'
    )

    # Counts for the stat buttons on the student form.
    #
    # No sudo here, unlike the counters on hr.employee. Those answer "what still
    # points at this person" for a guard that refuses a move, so they have to be
    # true whoever is looking. These are navigation: the number is a label on
    # the button that opens the list, and it would be worse for the two to
    # disagree. Both go through the same record rules, so they cannot.
    krs_count = fields.Integer(string="Study Plans", compute='_compute_academic_counts')
    khs_count = fields.Integer(string="Transcripts", compute='_compute_academic_counts')

    @api.depends('krs_ids', 'khs_ids')
    def _compute_academic_counts(self):
        can_read_krs = self.env['academic.krs'].has_access('read')
        can_read_khs = self.env['academic.khs'].has_access('read')
        saved = self.filtered('id')
        krs_counts = {}
        khs_counts = {}
        if saved and can_read_krs:
            krs_counts = {
                student.id: count
                for student, count in self.env['academic.krs']._read_group(
                    [('student_id', 'in', saved.ids)], ['student_id'], ['__count'],
                )
            }
        if saved and can_read_khs:
            khs_counts = {
                student.id: count
                for student, count in self.env['academic.khs']._read_group(
                    [('student_id', 'in', saved.ids)], ['student_id'], ['__count'],
                )
            }
        for partner in self:
            partner.krs_count = krs_counts.get(partner.id, 0)
            partner.khs_count = khs_counts.get(partner.id, 0)
    cgpa = fields.Float(
        string='CGPA', compute='_compute_cgpa', store=True,
        digits=(5, 2), readonly=True, copy=False,
    )

    graded_credits = fields.Integer(
        string='Total Graded Credits', compute='_compute_cgpa', store=True, copy=False,
        help="Credits counted towards the CGPA: one attempt per subject, the best one.",
    )
    # Deliberately not stored. It depends on the configured passing grade point,
    # which is an ir.config_parameter and so cannot appear in @api.depends; a
    # stored value would silently keep the old threshold after the registrar
    # changed it. Recomputed on read instead, which is cheap at transcript scale.
    earned_credits = fields.Integer(
        string='Credits Earned (SKS)', compute='_compute_earned_credits',
        help="Credits from subjects passed at or above the configured passing grade "
             "point. Lower than the graded total when a subject was failed and not "
             "yet repeated.",
    )

    _COMPUTED_ACADEMIC_FIELDS = frozenset(('cgpa', 'graded_credits', 'faculty_id'))
    _STUDENT_ACADEMIC_FIELDS = frozenset((
        'is_student', 'nim', 'program_id', 'academic_advisor_id', 'student_status', 'batch_year',
    ))

    def _is_campus_student_manager(self):
        return (
            self.env.su
            or self.env.user.has_group('campus_core.group_campus_academic_staff')
            or self.env.user.has_group('campus_core.group_campus_administrator')
        )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(self._COMPUTED_ACADEMIC_FIELDS.intersection(vals) for vals in vals_list):
            raise AccessError(self.env._(
                "Student CGPA and graded credits are computed automatically and cannot be set directly."
            ))
        if not self._is_campus_student_manager():
            for vals in vals_list:
                for field_name in self._STUDENT_ACADEMIC_FIELDS:
                    if field_name not in vals:
                        continue
                    val = vals[field_name]
                    if field_name == 'student_status' and val in (False, 'active'):
                        continue
                    if val:
                        raise AccessError(self.env._(
                            "Only Academic Staff or Campus Administrators can manage student academic fields."
                        ))
        return super().create(vals_list)

    def write(self, vals):
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not self.env.su and self._COMPUTED_ACADEMIC_FIELDS.intersection(vals):
            raise AccessError(self.env._("Student CGPA and graded credits are computed automatically and cannot be modified directly."))
        if not self._is_campus_student_manager() and self._STUDENT_ACADEMIC_FIELDS.intersection(vals):
            raise AccessError(self.env._(
                "Only Academic Staff or Campus Administrators can modify student academic fields."
            ))
        if not is_admin and 'student_status' in vals and vals['student_status'] != 'graduated':
            if self.filtered(lambda p: p.is_student and p.student_status == 'graduated'):
                raise AccessError(self.env._(
                    "Only Campus Administrators can reopen or change the status of a graduated student."
                ))
        if 'is_student' in vals and not vals['is_student'] and not self.env.su:
            student_candidates = self.filtered('is_student')
            if student_candidates:
                with_krs = {
                    partner.id
                    for (partner,) in self.env['academic.krs'].sudo()._read_group(
                        [('student_id', 'in', student_candidates.ids)], ['student_id'],
                    )
                    if partner
                }
                with_khs = {
                    partner.id
                    for (partner,) in self.env['academic.khs'].sudo()._read_group(
                        [('student_id', 'in', student_candidates.ids)], ['student_id'],
                    )
                    if partner
                }
                if student_candidates.filtered(lambda p: p.nim or p.id in with_krs or p.id in with_khs):
                    raise ValidationError(self.env._(
                        "Cannot remove Student status from contacts that already have a NIM, KRS, or KHS record."
                    ))
        return super().write(vals)

    def _recognised_khs_lines_by_student(self):
        """Return {partner_id: [best KHS lines]} for the whole ``self`` batch."""
        saved = self.filtered(lambda p: isinstance(p.id, int))
        if not saved:
            return {}
        all_lines = self.env['academic.khs.line'].sudo().search([
            ('khs_id.student_id', 'in', saved.ids),
            ('is_graded', '=', True),
            ('subject_id', '!=', False),
        ])
        best_by_student = {}
        for line in all_lines:
            student_id = line.khs_id.student_id.id
            per_subject = best_by_student.setdefault(student_id, {})
            year = line.khs_id.academic_year_id
            term_rank = 0 if year.term_type == 'odd' else 1
            year_name = year.name or ''
            line_key = (round(line.grade_points, 2), year_name, term_rank, line.id)
            kept = per_subject.get(line.subject_id.id)
            if kept is not None:
                kept_year = kept.khs_id.academic_year_id
                kept_key = (
                    round(kept.grade_points, 2),
                    kept_year.name or '',
                    0 if kept_year.term_type == 'odd' else 1,
                    kept.id,
                )
            else:
                kept_key = None
            if kept_key is None or line_key > kept_key:
                per_subject[line.subject_id.id] = line

        result = {}
        for student_id, per_subject in best_by_student.items():
            result[student_id] = sorted(
                per_subject.values(),
                key=lambda ln: (
                    ln.khs_id.academic_year_id.name or '',
                    0 if ln.khs_id.academic_year_id.term_type == 'odd' else 1,
                    ln.subject_id.code or '',
                ),
            )
        return result

    def _recognised_khs_lines(self):
        """The attempt that counts for each subject: one per subject, the best."""
        self.ensure_one()
        return self._recognised_khs_lines_by_student().get(self.id, [])

    @api.depends('khs_ids.line_ids.grade_points', 'khs_ids.line_ids.credits',
                 'khs_ids.line_ids.is_graded', 'khs_ids.line_ids.subject_id')
    def _compute_earned_credits(self):
        """SKS Lulus: credits from subjects actually passed."""
        pass_grade_point = self.env['res.config.settings']._get_pass_grade_point()
        by_student = self._recognised_khs_lines_by_student()
        for record in self:
            record.earned_credits = sum(
                line.credits
                for line in by_student.get(record.id, ())
                if float_compare(line.grade_points, pass_grade_point, precision_digits=2) >= 0
            )

    @api.depends('khs_ids.line_ids.grade_points', 'khs_ids.line_ids.credits',
                 'khs_ids.line_ids.is_graded', 'khs_ids.line_ids.subject_id')
    def _compute_cgpa(self):
        by_student = self._recognised_khs_lines_by_student()
        for record in self:
            counted = by_student.get(record.id, ())
            credits = sum(line.credits for line in counted)
            points = sum(line.credits * line.grade_points for line in counted)
            record.graded_credits = credits
            record.cgpa = points / credits if credits else 0.0

    @api.model
    def _search_display_name(self, operator, value):
        """Let a contact be found by its student number as well as its name.

        Built with odoo.fields.Domain. The previous odoo.osv.expression is
        deprecated in 19.0 (odoo/osv/__init__.py:3-4 warns on import) and no
        stock addon imports it any more; campus_employees/models/hr_job.py in
        this same codebase already uses the replacement.
        """
        domain = super()._search_display_name(operator, value)
        if not value:
            return domain
        nim_domain = Domain('nim', operator, value)
        if operator in Domain.NEGATIVE_OPERATORS:
            # "does not contain" has to exclude NIM matches as well, so the two
            # conditions combine with AND. OR'ing a negative operator asked for
            # "name doesn't match OR nim doesn't match", which nearly every
            # partner satisfies, so the search returned the whole table.
            return domain & nim_domain
        # Positive search: match on the usual fields or on the student number.
        return domain | nim_domain

    def action_open_krs(self):
        """Creation allowed, with the student filled in. A study plan belongs to
        a student, and this is the one screen where that is already known."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Study Plans (KRS)"),
            'res_model': 'academic.krs',
            'view_mode': 'list,form',
            'domain': [('student_id', '=', self.id)],
            'context': dict(self.env.context, default_student_id=self.id),
        }

    def action_open_khs(self):
        """No creation: a transcript is generated from a locked study plan in
        academic_krs.py, never typed in. New here would make an empty one that
        no plan accounts for."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Transcripts (KHS)"),
            'res_model': 'academic.khs',
            'view_mode': 'list,form',
            'domain': [('student_id', '=', self.id)],
            'context': dict(self.env.context, create=False),
        }
