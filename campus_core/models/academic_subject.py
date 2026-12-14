from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


SEMESTER_SELECTION = [
    ('1', 'Semester 1'), ('2', 'Semester 2'),
    ('3', 'Semester 3'), ('4', 'Semester 4'),
    ('5', 'Semester 5'), ('6', 'Semester 6'),
    ('7', 'Semester 7'), ('8', 'Semester 8'),
]


class AcademicSubject(models.Model):
    _name = 'academic.subject'
    _description = 'Academic Subject'
    # The mixin carries the Odoo 19 search-panel workaround, which campus.admission
    # needs too; see campus_mixins.py for what it works around and when to drop it.
    _inherit = ['campus.searchpanel.group.domain.mixin']
    _order = 'code, name'
    _rec_names_search = ['name', 'code']

    name = fields.Char(string='Name', required=True)
    code = fields.Char(string='Code', required=True)
    credits = fields.Integer(string='Credits (SKS)', default=2)
    term_type = fields.Selection([
        ('odd', 'Odd'),
        ('even', 'Even'),
        ('both', 'Both')
    ], string='Term Type', required=True)
    semester = fields.Selection(SEMESTER_SELECTION, string='Semester')
    prerequisite_ids = fields.Many2many(
        'academic.subject',
        'academic_subject_prerequisite_rel',
        'subject_id',
        'prerequisite_id',
        string='Prerequisites',
        domain="[('program_id', '=', program_id)]",
    )
    program_id = fields.Many2one(
        'academic.program', string='Program', required=True, index=True, ondelete='restrict',
    )
    faculty_id = fields.Many2one(
        'academic.faculty', string='Faculty',
        related='program_id.faculty_id', store=True, index=True,
    )

    _code_program_unique = models.Constraint(
        'UNIQUE (code, program_id)',
        "Subject code must be unique within a program.",
    )

    @api.constrains('credits')
    def _check_credits(self):
        for record in self:
            if record.credits <= 0:
                raise ValidationError(self.env._("Credits must be greater than zero."))

    @api.constrains('term_type', 'program_id')
    def _check_term_and_program_dependents(self):
        """Keep classes, course packages, and active KRS lines consistent when a subject changes."""
        saved = self.filtered(lambda r: isinstance(r.id, int))
        if not saved:
            return
        classes = self.env['academic.class'].sudo().search([('subject_id', 'in', saved.ids)])
        if classes:
            classes._check_academic_year_consistency()
        pkg_lines = self.env['academic.course.package.line'].sudo().search([('subject_id', 'in', saved.ids)])
        if pkg_lines:
            pkg_lines._check_subject_program()
        krs_lines = self.env['academic.krs.line'].sudo().search([
            ('subject_id', 'in', saved.ids),
            ('state', 'not in', ('locked', 'rejected')),
        ])
        for line in krs_lines:
            subject = line.subject_id
            krs = line.krs_id
            if (
                subject.term_type
                and krs.academic_year_id.term_type
                and subject.term_type not in ('both', krs.academic_year_id.term_type)
            ):
                raise ValidationError(self.env._(
                    "Cannot change term type of '%(subject)s': it is used in KRS '%(krs)s' (%(year)s).",
                    subject=subject.display_name,
                    krs=krs.name,
                    year=krs.academic_year_id.display_name,
                ))
            effective_program = krs.student_id.program_id or krs.program_id
            if subject.program_id and (not effective_program or subject.program_id != effective_program):
                raise ValidationError(self.env._(
                    "Cannot change program of '%(subject)s': it is used in KRS '%(krs)s'.",
                    subject=subject.display_name,
                    krs=krs.name,
                ))

    @api.constrains('prerequisite_ids', 'program_id')
    def _check_prerequisite_cycle(self):
        """A subject must not require itself or cross study programs in either direction."""
        if self._has_cycle('prerequisite_ids'):
            raise ValidationError(self.env._(
                "A subject cannot be its own prerequisite, directly or through a chain "
                "of prerequisites."
            ))
        for record in self:
            if not record.program_id:
                continue
            prog = record.program_id
            cross_program = record.prerequisite_ids.filtered(
                lambda pre, p=prog: pre.program_id and pre.program_id != p
            )
            if cross_program:
                raise ValidationError(self.env._(
                    "Prerequisite '%(pre)s' must belong to the same study program as '%(subject)s'."
                ) % {
                    'pre': cross_program[0].display_name,
                    'subject': record.display_name,
                })
        saved = self.filtered(lambda r: isinstance(r.id, int))
        if saved:
            dependents = self.sudo().search([('prerequisite_ids', 'in', saved.ids)])
            if dependents:
                by_prereq = {}
                for dep in dependents:
                    for prereq in dep.prerequisite_ids:
                        by_prereq.setdefault(prereq.id, []).append(dep)
                for record in saved:
                    for dep in by_prereq.get(record.id, ()):
                        if dep.program_id != record.program_id:
                            raise ValidationError(self.env._(
                                "Cannot move '%(subject)s' to '%(program)s' while '%(dependent)s' "
                                "still lists it as a prerequisite."
                            ) % {
                                'subject': record.display_name,
                                'program': record.program_id.display_name,
                                'dependent': dep.display_name,
                            })

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        default = default or {}
        existing_codes = set()
        if 'code' not in default:
            program_ids = {
                vals.get('program_id') or record.program_id.id
                for record, vals in zip(self, vals_list, strict=True)
                if vals.get('program_id') or record.program_id.id
            }
            if program_ids:
                existing_subjects = self.sudo().search([('program_id', 'in', list(program_ids))])
                existing_codes = {
                    (subj.program_id.id, (subj.code or '').upper())
                    for subj in existing_subjects
                }
        for record, vals in zip(self, vals_list, strict=True):
            if 'name' not in default:
                vals['name'] = self.env._("%s (Copy)") % record.name
            if 'code' not in default:
                base = record.code or 'SUB'
                program_id = vals.get('program_id') or record.program_id.id
                candidate = f'{base}-COPY'
                seq = 2
                while (program_id, candidate.upper()) in existing_codes:
                    candidate = f'{base}-COPY{seq}'
                    seq += 1
                existing_codes.add((program_id, candidate.upper()))
                vals['code'] = candidate
        return vals_list


class AcademicYear(models.Model):
    _name = 'academic.year'
    _description = 'Academic Year'
    _order = 'name desc, term_type asc, id desc'

    _name_term_unique = models.Constraint(
        'UNIQUE (name, term_type)',
        "Academic Year with this name and term already exists.",
    )

    name = fields.Char(string='Name', required=True)
    term_type = fields.Selection([('odd', 'Odd'), ('even', 'Even')], string='Term Type', required=True)
    active = fields.Boolean(string='Active', default=True)
    krs_start_date = fields.Date(string="KRS Start Date")
    krs_end_date = fields.Date(string="KRS End Date")

    _STAFF_WRITABLE_FIELDS = frozenset(('krs_start_date', 'krs_end_date'))

    def write(self, vals):
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not is_admin:
            disallowed = set(vals) - self._STAFF_WRITABLE_FIELDS
            if disallowed:
                raise AccessError(self.env._(
                    "Only Campus Administrators can modify academic year settings other than KRS registration dates."
                ))
        return super().write(vals)

    def copy(self, default=None):
        raise UserError(self.env._(
            "Academic years cannot be duplicated directly. Create a new academic year instead."
        ))

    @api.constrains('krs_start_date', 'krs_end_date')
    def _check_krs_period(self):
        for record in self:
            start, end = record.krs_start_date, record.krs_end_date
            if bool(start) != bool(end):
                raise ValidationError(self.env._(
                    "Both KRS Start Date and KRS End Date must be set together."
                ))
            if start and end and start > end:
                raise ValidationError(self.env._(
                    "The KRS period cannot end before it starts."
                ))

    @api.constrains('term_type')
    def _check_term_type_dependents(self):
        saved = self.filtered(lambda y: isinstance(y.id, int) and y.term_type)
        if not saved:
            return
        year_term = {y.id: y.term_type for y in saved}
        classes = self.env['academic.class'].sudo().search([
            ('academic_year_id', 'in', saved.ids),
            ('subject_id.term_type', '!=', 'both'),
        ])
        for klass in classes:
            if klass.subject_id.term_type != year_term[klass.academic_year_id.id]:
                raise ValidationError(self.env._(
                    "Cannot change term type of '%(year)s': class '%(klass)s' requires the other term."
                ) % {'year': klass.academic_year_id.display_name, 'klass': klass.display_name})
        pkg_lines = self.env['academic.course.package.line'].sudo().search([
            ('package_id.academic_year_id', 'in', saved.ids),
            ('subject_id.term_type', '!=', 'both'),
        ])
        for pkg_line in pkg_lines:
            year = pkg_line.package_id.academic_year_id
            if pkg_line.subject_id.term_type != year_term[year.id]:
                raise ValidationError(self.env._(
                    "Cannot change term type of '%(year)s': course package '%(pkg)s' contains subjects for the other term."
                ) % {'year': year.display_name, 'pkg': pkg_line.package_id.display_name})
        krs_lines = self.env['academic.krs.line'].sudo().search([
            ('krs_id.academic_year_id', 'in', saved.ids),
            ('subject_id.term_type', '!=', 'both'),
        ])
        for krs_line in krs_lines:
            year = krs_line.krs_id.academic_year_id
            if krs_line.subject_id.term_type != year_term[year.id]:
                raise ValidationError(self.env._(
                    "Cannot change term type of '%(year)s': existing KRS '%(krs)s' contains subjects for the other term."
                ) % {'year': year.display_name, 'krs': krs_line.krs_id.display_name})

    @api.model
    def _campus_tz(self):
        """Return the institution's canonical timezone (never the caller's personal TZ)."""
        company = self.env.company.sudo()
        return company.resource_calendar_id.tz or company.partner_id.tz or 'UTC'

    @api.model
    def _campus_today(self):
        """Return today's date in the institution's timezone (never the caller's personal TZ)."""
        return fields.Date.context_today(self.with_context(tz=self._campus_tz()))

    @api.model
    def _get_krs_period_open(self):
        """The academic year whose KRS registration window covers today."""
        today = self._campus_today()
        return self.search([
            ('active', '=', True),
            ('krs_start_date', '<=', today),
            ('krs_end_date', '>=', today),
        ], order='krs_start_date desc, id desc', limit=1)

    @api.model
    def _get_current(self):
        """The academic year the system should treat as current."""
        return self._get_krs_period_open() or self.search(
            [('active', '=', True)], order='name desc, term_type asc, id desc', limit=1,
        )

    @api.depends('name', 'term_type')
    @api.depends_context('lang')
    def _compute_display_name(self):
        # _description_selection, not .selection: the raw attribute is the list
        # as written in the source, so the label came out in English even for a
        # user reading the system in Indonesian - including on the printed
        # transcript, where every row said "(Odd)".
        terms = dict(self._fields['term_type']._description_selection(self.env))
        for record in self:
            if record.name and record.term_type:
                record.display_name = f"{record.name} ({terms.get(record.term_type, '')})"
            else:
                record.display_name = record.name or ""
