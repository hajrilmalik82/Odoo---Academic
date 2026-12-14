from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .academic_subject import SEMESTER_SELECTION


class AcademicCoursePackage(models.Model):
    _name = 'academic.course.package'
    _description = 'Academic Course Package'

    name = fields.Char(string='Name', required=True)
    program_id = fields.Many2one('academic.program', string='Program', required=True, ondelete='restrict', index=True)
    academic_year_id = fields.Many2one('academic.year', string='Academic Year', required=True, ondelete='restrict', index=True)
    semester = fields.Selection(SEMESTER_SELECTION, string='Semester')
    total_credits = fields.Integer(string='Total Credits', compute='_compute_total_credits', store=True)
    line_ids = fields.One2many('academic.course.package.line', 'package_id', string='Lines')

    @api.constrains('program_id', 'academic_year_id')
    def _check_lines_program(self):
        for package in self:
            prog = package.program_id
            mismatched = package.line_ids.filtered(
                lambda line, p=prog: line.subject_id.program_id and line.subject_id.program_id != p
            )
            if mismatched:
                raise ValidationError(self.env._(
                    "Subject '%(subject)s' does not belong to program '%(program)s'."
                ) % {
                    'subject': mismatched[0].subject_id.display_name,
                    'program': package.program_id.display_name,
                })
            if package.academic_year_id:
                term_type = package.academic_year_id.term_type
                term_mismatch = package.line_ids.filtered(
                    lambda line, t=term_type: line.subject_id.term_type
                    and line.subject_id.term_type not in ('both', t)
                )
                if term_mismatch:
                    raise ValidationError(self.env._(
                        "Subject '%(subject)s' is not offered in the %(term)s term."
                    ) % {
                        'subject': term_mismatch[0].subject_id.display_name,
                        'term': package.academic_year_id.display_name,
                    })

    @api.depends('line_ids.credits', 'line_ids.subject_id.credits')
    def _compute_total_credits(self):
        for record in self:
            record.total_credits = sum(record.line_ids.mapped('credits'))

    @api.depends('name', 'academic_year_id.name', 'academic_year_id.term_type')
    @api.depends_context('lang')
    def _compute_display_name(self):
        for record in self:
            if record.name and record.academic_year_id:
                record.display_name = f"{record.name} - {record.academic_year_id.display_name}"
            else:
                record.display_name = record.name or ""


class AcademicCoursePackageLine(models.Model):
    _name = 'academic.course.package.line'
    _description = 'Academic Course Package Line'

    package_id = fields.Many2one('academic.course.package', string='Package', required=True, ondelete='cascade', index=True)
    program_id = fields.Many2one(related='package_id.program_id', string='Program')
    subject_id = fields.Many2one(
        'academic.subject',
        string='Subject',
        required=True,
        ondelete='restrict',
        index=True,
        domain="[('program_id', '=', program_id)]",
    )
    credits = fields.Integer(related='subject_id.credits', string='Credits')

    _unique_subject_per_package = models.Constraint(
        'UNIQUE (package_id, subject_id)',
        "A subject can only appear once in a course package.",
    )

    @api.constrains('package_id', 'subject_id')
    def _check_subject_program(self):
        for line in self:
            if (
                line.package_id.program_id
                and line.subject_id.program_id
                and line.subject_id.program_id != line.package_id.program_id
            ):
                raise ValidationError(self.env._(
                    "Subject '%(subject)s' does not belong to program '%(program)s'."
                ) % {
                    'subject': line.subject_id.display_name,
                    'program': line.package_id.program_id.display_name,
                })
            if (
                line.package_id.academic_year_id
                and line.subject_id.term_type
                and line.subject_id.term_type not in ('both', line.package_id.academic_year_id.term_type)
            ):
                raise ValidationError(self.env._(
                    "Subject '%(subject)s' is not offered in the %(term)s term."
                ) % {
                    'subject': line.subject_id.display_name,
                    'term': line.package_id.academic_year_id.display_name,
                })
