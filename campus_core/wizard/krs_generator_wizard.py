from odoo import api, fields, models, Command
from odoo.exceptions import ValidationError


class KrsGeneratorWizard(models.TransientModel):
    _name = 'krs.generator.wizard'
    _description = 'KRS Generator Wizard'

    package_id = fields.Many2one('academic.course.package', string='Course Package', required=True, readonly=True)
    academic_year_id = fields.Many2one(related='package_id.academic_year_id', string='Academic Year')
    program_id = fields.Many2one(related='package_id.program_id', string='Study Program')
    
    student_ids = fields.Many2many(
        'res.partner', string='Students',
        domain="[('is_student', '=', True), ('student_status', '=', 'active'), ('program_id', '=', program_id)]",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'academic.course.package' and self.env.context.get('active_id'):
            package_id = self.env.context.get('active_id')
            package = self.env['academic.course.package'].browse(package_id).exists()
            if package:
                res['package_id'] = package.id

                # Default students: active students in the program who don't have a KRS for this year
                students = self.env['res.partner'].search([
                    ('is_student', '=', True),
                    ('student_status', '=', 'active'),
                    ('program_id', '=', package.program_id.id),
                ])
                existing_krs = self.env['academic.krs'].search([
                    ('academic_year_id', '=', package.academic_year_id.id),
                    ('student_id', 'in', students.ids),
                ])
                students_with_krs = set(existing_krs.mapped('student_id').ids)
                valid_students = students.filtered(lambda s: s.id not in students_with_krs)

                res['student_ids'] = [Command.set(valid_students.ids)]

        return res

    def action_generate_krs(self):
        self.ensure_one()
        if not self.package_id.academic_year_id.active:
            raise ValidationError(self.env._("Cannot generate KRS drafts for an archived academic year."))
        if not self.package_id.line_ids:
            raise ValidationError(self.env._("The selected course package has no subjects."))
        if not self.student_ids:
            raise ValidationError(self.env._("Please select at least one student."))
        non_students = self.student_ids.filtered(lambda student: not student.is_student)
        if non_students:
            raise ValidationError(self.env._(
                "Only contacts marked as Student can receive a KRS package (invalid: %s)."
            ) % ', '.join(non_students.mapped('display_name')))
        inactive = self.student_ids.filtered(lambda student: student.student_status != 'active')
        if inactive:
            raise ValidationError(self.env._(
                "Only active students can receive a KRS package (inactive: %s)."
            ) % ', '.join(inactive.mapped('name')))
        mismatched = self.student_ids.filtered(
            lambda student: student.program_id != self.package_id.program_id
        )
        if mismatched:
            raise ValidationError(self.env._(
                "All selected students must belong to study program '%(program)s' (mismatched: %(students)s)."
            ) % {
                'program': self.package_id.program_id.display_name,
                'students': ', '.join(mismatched.mapped('name')),
            })
            
        krs_obj = self.env['academic.krs']
        
        # Batch check to avoid duplicates (O(1) set lookup)
        existing_krs = krs_obj.search([
            ('academic_year_id', '=', self.package_id.academic_year_id.id),
            ('student_id', 'in', self.student_ids.ids)
        ])
        existing_student_ids = set(existing_krs.mapped('student_id').ids)
        
        students_to_process = self.student_ids.filtered(lambda s: s.id not in existing_student_ids)
        if not students_to_process:
            raise ValidationError(self.env._("All selected students already have a KRS for this academic year."))
            
        
        # Batch create (eliminates N+1 create queries)
        krs_vals_list = []
        for student in students_to_process:
            krs_vals_list.append({
                'student_id': student.id,
                'package_id': self.package_id.id,
                'academic_year_id': self.package_id.academic_year_id.id,
                'program_id': self.package_id.program_id.id,
                'faculty_id': self.package_id.program_id.faculty_id.id,
                # Fresh list per student to avoid shared-mutable issues in batch create
                'line_ids': [
                    Command.create({'subject_id': line.subject_id.id})
                    for line in self.package_id.line_ids
                ],
            })
            
        new_krs_records = krs_obj.create(krs_vals_list)
        created_count = len(new_krs_records)
            
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Success'),
                'message': self.env._('%s KRS draft(s) successfully generated!') % created_count,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
