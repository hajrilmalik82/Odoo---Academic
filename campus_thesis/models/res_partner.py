from odoo import api, fields, models


class ResPartner(models.Model):
    """Thesis linkage, curriculum eligibility queries, and advisor activity resync."""

    _inherit = 'res.partner'

    thesis_ids = fields.One2many(
        'campus.thesis', 'student_id', string='Theses',
    )
    thesis_count = fields.Integer(
        string='Thesis Count', compute='_compute_thesis_count',
    )

    @api.depends('thesis_ids')
    def _compute_thesis_count(self):
        can_read = self.env['campus.thesis'].has_access('read')
        saved = self.filtered('id')
        counts = {}
        if saved and can_read:
            counts = {
                student.id: count
                for student, count in self.env['campus.thesis']._read_group(
                    [('student_id', 'in', saved.ids)], ['student_id'], ['__count'],
                )
            }
        for partner in self:
            partner.thesis_count = counts.get(partner.id, 0)

    @api.model
    def _students_passed_research_method(self, partner_ids):
        """Return the set of partner IDs who passed a Research Methodology subject."""
        if not partner_ids:
            return set()
        pass_grade_point = self.env['res.config.settings']._get_pass_grade_point() - 1e-6
        groups = self.env['academic.khs.line'].sudo()._read_group(
            [
                ('khs_id.student_id', 'in', list(partner_ids)),
                ('is_graded', '=', True),
                ('grade_points', '>=', pass_grade_point),
                ('subject_id.thesis_role', '=', 'research_method'),
            ],
            ['khs_id.student_id'],
        )
        return {student.id for (student,) in groups if student}

    @api.model
    def _students_enrolled_thesis_subject(self, partner_ids):
        """Return the set of partner IDs enrolled in a Thesis subject in approved/locked KRS."""
        if not partner_ids:
            return set()
        groups = self.env['academic.krs.line'].sudo()._read_group(
            [
                ('krs_id.student_id', 'in', list(partner_ids)),
                ('krs_id.state', 'in', ('approved', 'locked')),
                ('subject_id.thesis_role', '=', 'thesis'),
            ],
            ['krs_id.student_id'],
        )
        return {student.id for (student,) in groups if student}

    def _has_passed_research_method(self):
        self.ensure_one()
        return self.id in self._students_passed_research_method([self.id])

    def _has_enrolled_thesis_subject(self):
        self.ensure_one()
        return self.id in self._students_enrolled_thesis_subject([self.id])

    def write(self, vals):
        changed_advisors = (
            self.filtered(
                lambda p: (p.academic_advisor_id.id or False) != (vals['academic_advisor_id'] or False)
            )
            if 'academic_advisor_id' in vals else self.browse()
        )
        res = super().write(vals)
        if changed_advisors:
            pending_theses = self.env['campus.thesis'].sudo().search([
                ('student_id', 'in', changed_advisors.ids),
                ('state', '=', 'yudisium_advisor'),
            ])
            for thesis in pending_theses:
                thesis._close_thesis_activities(['campus_thesis.mail_activity_type_yudisium_approval'])
                if thesis.advisor_id:
                    thesis._schedule_thesis_activity(
                        'campus_thesis.mail_activity_type_yudisium_approval',
                        thesis.advisor_id,
                        self.env._("Yudisium Step 2: Academic Advisor approval for %s") % thesis.student_id.name,
                    )
        return res

    def action_open_thesis(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Student Theses"),
            'res_model': 'campus.thesis',
            'view_mode': 'list,form',
            'domain': [('student_id', '=', self.id)],
            'context': dict(self.env.context, default_student_id=self.id),
        }


class AcademicFaculty(models.Model):
    """Keep Yudisium Step 3 activities aligned when a Faculty Dean changes."""

    _inherit = 'academic.faculty'

    def write(self, vals):
        changed_deans = (
            self.filtered(lambda f: (f.dean_id.id or False) != (vals['dean_id'] or False))
            if 'dean_id' in vals else self.browse()
        )
        res = super().write(vals)
        if changed_deans:
            pending_theses = self.env['campus.thesis'].sudo().search([
                ('faculty_id', 'in', changed_deans.ids),
                ('state', '=', 'yudisium_dean'),
            ])
            for thesis in pending_theses:
                thesis._close_thesis_activities(['campus_thesis.mail_activity_type_yudisium_approval'])
                if thesis.dean_id:
                    thesis._schedule_thesis_activity(
                        'campus_thesis.mail_activity_type_yudisium_approval',
                        thesis.dean_id,
                        self.env._("Yudisium Step 3: Dean approval for %s") % thesis.student_id.name,
                    )
        return res
