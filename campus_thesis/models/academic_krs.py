from odoo import _, models
from odoo.exceptions import ValidationError


class AcademicKrs(models.Model):
    """Prevent unlocking an approved/locked KRS if it leaves an active Thesis-stage student without a Thesis KRS."""

    _inherit = 'academic.krs'

    def _check_active_thesis_still_covered(self):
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
        enrolled_ids = self.env['res.partner']._students_enrolled_thesis_subject(
            stage_theses.mapped('student_id').ids
        )
        for thesis in stage_theses:
            if thesis.student_id.id not in enrolled_ids:
                raise ValidationError(_(
                    "Cannot remove or unlock the Thesis subject from KRS while student "
                    "%(student)s has an active thesis in '%(state)s' status (%(thesis)s).",
                    student=thesis.student_id.display_name,
                    state=thesis.state,
                    thesis=thesis.name,
                ))

    def action_unlock_to_draft(self):
        res = super().action_unlock_to_draft()
        self._check_active_thesis_still_covered()
        return res


class AcademicKrsLine(models.Model):
    _inherit = 'academic.krs.line'

    def unlink(self):
        parent_krs = self.filtered(
            lambda line: line.subject_id.thesis_role == 'thesis'
        ).mapped('krs_id')
        res = super().unlink()
        if parent_krs:
            parent_krs._check_active_thesis_still_covered()
        return res
