from odoo import models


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
                        self.env._(
                            "Yudisium Step 3: Dean approval for %(student)s",
                            student=thesis.student_id.name,
                        ),
                    )
        return res
