from odoo import _, models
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
                raise ValidationError(_(
                    "Cannot remove or unlock the Thesis subject from KRS while student "
                    "%(student)s has an active thesis in '%(state)s' status (%(thesis)s).",
                    student=thesis.student_id.display_name,
                    state=thesis.state,
                    thesis=thesis.name,
                ))

    def action_unlock_to_draft(self):
        self._check_active_thesis_still_covered(exclude_krs_ids=self.ids)
        return super().action_unlock_to_draft()


class AcademicKrsLine(models.Model):
    _inherit = 'academic.krs.line'

    def unlink(self):
        thesis_lines = self.filtered(lambda line: line.subject_id.thesis_role == 'thesis')
        if thesis_lines:
            thesis_lines.mapped('krs_id')._check_active_thesis_still_covered(
                exclude_line_ids=thesis_lines.ids,
            )
        return super().unlink()
