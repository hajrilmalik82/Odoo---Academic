from odoo import fields, models
from odoo.exceptions import AccessError, ValidationError


class AcademicSubject(models.Model):
    """Classify curriculum subjects that gate the thesis lifecycle.

    A university's Research Methodology and Thesis courses can carry different
    titles across study programmes ("Metodologi Penelitian", "Metode Riset",
    "Skripsi", "Tugas Akhir"), so matching on the name string would break
    silently. Marking the role here keeps the curriculum decoupled and lets each
    programme designate its own gating courses cleanly.
    """

    _inherit = 'academic.subject'

    thesis_role = fields.Selection([
        ('regular', 'Regular Subject'),
        ('research_method', 'Research Methodology'),
        ('thesis', 'Thesis / Final Project'),
    ], string='Thesis Classification', default='regular', required=True, index=True,
       help="Marks subjects that gate the thesis workflow: passing Research "
            "Methodology unlocks thesis registration; enrolling in Thesis unlocks "
            "the thesis writing stage after proposal approval.")

    def write(self, vals):
        if 'thesis_role' in vals:
            if not self.env.su and not self.env.user.has_group('campus_core.group_campus_administrator'):
                raise AccessError(self.env._(
                    "Only Campus Administrators can change a subject's thesis classification."
                ))
            new_role = vals['thesis_role']
            leaving_gating = self.filtered(
                lambda s: s.thesis_role in ('research_method', 'thesis') and s.thesis_role != new_role
            )
            if leaving_gating:
                active_theses = self.env['campus.thesis'].sudo().search([
                    ('state', 'not in', ('graduated', 'cancelled')),
                ])
                active_student_ids = active_theses.mapped('student_id').ids
                if active_student_ids:
                    for subject in leaving_gating:
                        if subject.thesis_role == 'research_method':
                            in_use = self.env['academic.khs.line'].sudo().search_count([
                                ('subject_id', '=', subject.id),
                                ('khs_id.student_id', 'in', active_student_ids),
                            ])
                        else:
                            in_use = self.env['academic.krs.line'].sudo().search_count([
                                ('subject_id', '=', subject.id),
                                ('krs_id.student_id', 'in', active_student_ids),
                                ('krs_id.state', 'in', ('submitted', 'approved', 'locked')),
                            ])
                        if in_use:
                            raise ValidationError(self.env._(
                                "Cannot change thesis classification of '%(subject)s' while active "
                                "thesis records depend on it.",
                                subject=subject.display_name,
                            ))
        return super().write(vals)
