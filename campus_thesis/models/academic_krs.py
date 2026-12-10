from odoo import models
from odoo.exceptions import ValidationError


class AcademicKrs(models.Model):
    """Prevent unlocking an approved/locked KRS if it leaves an active Thesis-stage student without a Thesis KRS."""

    _inherit = 'academic.krs'

    def _check_active_thesis_still_covered(self, exclude_krs_ids=(), exclude_line_ids=()):
        if not self:
            return
        Thesis = self.env['campus.thesis'].sudo()
        student_ids = self.mapped('student_id').ids
        stage_theses = Thesis.search([
            ('student_id', 'in', student_ids),
            ('state', 'in', list(Thesis._THESIS_STAGE_STATES - {'graduated'})),
        ])
        if not stage_theses:
            return
        domain = [
            ('krs_id.student_id', 'in', stage_theses.mapped('student_id').ids),
            ('krs_id.state', 'in', ('approved', 'locked')),
            ('subject_id.thesis_role', '=', 'thesis'),
        ]
        if exclude_krs_ids:
            domain.append(('krs_id', 'not in', list(exclude_krs_ids)))
        if exclude_line_ids:
            domain.append(('id', 'not in', list(exclude_line_ids)))
        groups = self.env['academic.krs.line'].sudo()._read_group(domain, ['krs_id.student_id'])
        remaining_ids = {student.id for (student,) in groups if student}
        for thesis in stage_theses:
            if thesis.student_id.id not in remaining_ids:
                raise ValidationError(self.env._(
                    "Cannot remove or unlock the Thesis subject from KRS while student "
                    "%(student)s has an active thesis in '%(state)s' status (%(thesis)s).",
                    student=thesis.student_id.display_name,
                    state=thesis.state,
                    thesis=thesis.name,
                ))

    def write(self, vals):
        if 'state' in vals and vals['state'] not in ('approved', 'locked'):
            leaving_coverage = self.filtered(
                lambda krs: krs.state in ('approved', 'locked')
                and any(line.subject_id.thesis_role == 'thesis' for line in krs.line_ids)
            )
            if leaving_coverage:
                leaving_coverage._check_active_thesis_still_covered(
                    exclude_krs_ids=leaving_coverage.ids,
                )
        return super().write(vals)

    def unlink(self):
        thesis_krs = self.filtered(
            lambda krs: krs.state in ('approved', 'locked')
            and any(line.subject_id.thesis_role == 'thesis' for line in krs.line_ids)
        )
        if thesis_krs:
            thesis_krs._check_active_thesis_still_covered(exclude_krs_ids=thesis_krs.ids)
        return super().unlink()


class AcademicKrsLine(models.Model):
    _inherit = 'academic.krs.line'

    def write(self, vals):
        affected_krs = self.env['academic.krs']
        if any(field in vals for field in ('subject_id', 'schedule_id', 'krs_id')):
            thesis_lines = self.filtered(
                lambda line: line.subject_id.thesis_role == 'thesis'
                and line.krs_id.state in ('approved', 'locked')
            )
            affected_krs = thesis_lines.mapped('krs_id')
        res = super().write(vals)
        if affected_krs:
            self.flush_recordset()
            affected_krs._check_active_thesis_still_covered()
        return res

    def unlink(self):
        thesis_lines = self.filtered(
            lambda line: line.subject_id.thesis_role == 'thesis'
            and line.krs_id.state in ('approved', 'locked')
        )
        if thesis_lines:
            thesis_lines.mapped('krs_id')._check_active_thesis_still_covered(
                exclude_line_ids=thesis_lines.ids,
            )
        return super().unlink()
