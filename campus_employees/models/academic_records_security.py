from odoo import api, models
from odoo.exceptions import AccessError


def _is_scoped_academic_staff(env):
    """Return True when env.user is an Academic Staff user subject to jurisdiction checks."""
    return (
        not env.su
        and env.user.has_group('campus_core.group_campus_academic_staff')
        and not env.user.has_group('campus_core.group_campus_administrator')
    )


def _active_academic_jurisdiction_rows(env):
    """Return active ``academic``-scoped jurisdiction rows for ``env.user``."""
    employees = env.user.employee_ids.sudo().with_context(active_test=True).filtered(
        lambda emp: emp.active and bool(emp.academic_role)
    )
    return employees.jurisdiction_ids.filtered(lambda j: j.scope == 'academic')


def _check_program_in_academic_jurisdiction(env, program, rows=None):
    """Ensure Academic Staff cannot create or move records outside their jurisdiction.

    Enforced before ORM business constraints so out-of-scope operations always
    fail with AccessError rather than leaking foreign program/faculty metadata
    through ValidationError.
    """
    if not _is_scoped_academic_staff(env):
        return
    if rows is None:
        rows = _active_academic_jurisdiction_rows(env)
    if not any(row._covers_program(program) for row in rows):
        raise AccessError(env._(
            "You are not authorized to manage academic records outside your assigned jurisdiction."
        ))


def _check_parent_fk_create(env, vals_list, parent_model, fk_field, program_getter):
    if not _is_scoped_academic_staff(env):
        return
    rows = _active_academic_jurisdiction_rows(env)
    Parent = env[parent_model].sudo()
    parent_ids = list({v[fk_field] for v in vals_list if v.get(fk_field)})
    parent_map = {rec.id: rec for rec in Parent.browse(parent_ids).exists()}
    for vals in vals_list:
        parent = parent_map.get(vals.get(fk_field), Parent)
        _check_program_in_academic_jurisdiction(env, program_getter(parent), rows=rows)


def _check_parent_fk_write(env, vals, parent_model, fk_field, program_getter):
    if _is_scoped_academic_staff(env) and fk_field in vals:
        Parent = env[parent_model].sudo()
        target = Parent.browse(vals[fk_field]).exists() if vals[fk_field] else Parent
        _check_program_in_academic_jurisdiction(env, program_getter(target))


class AcademicKrs(models.Model):
    _inherit = 'academic.krs'

    @api.model_create_multi
    def create(self, vals_list):
        if _is_scoped_academic_staff(self.env):
            rows = _active_academic_jurisdiction_rows(self.env)
            Program = self.env['academic.program'].sudo()
            Partner = self.env['res.partner'].sudo()
            prog_ids = list({v['program_id'] for v in vals_list if v.get('program_id')})
            student_ids = list({v['student_id'] for v in vals_list if v.get('student_id')})
            prog_map = {p.id: p for p in Program.browse(prog_ids).exists()}
            student_map = {s.id: s for s in Partner.browse(student_ids).exists()}
            for vals in vals_list:
                checked = False
                if vals.get('program_id'):
                    _check_program_in_academic_jurisdiction(
                        self.env, prog_map.get(vals['program_id'], Program), rows=rows,
                    )
                    checked = True
                if vals.get('student_id'):
                    student = student_map.get(vals['student_id'], Partner)
                    _check_program_in_academic_jurisdiction(self.env, student.program_id, rows=rows)
                    checked = True
                if not checked:
                    _check_program_in_academic_jurisdiction(self.env, Program, rows=rows)
        return super().create(vals_list)

    def write(self, vals):
        scoped = _is_scoped_academic_staff(self.env)
        if scoped and ('program_id' in vals or 'student_id' in vals):
            rows = _active_academic_jurisdiction_rows(self.env)
            if 'program_id' in vals:
                Program = self.env['academic.program'].sudo()
                target_prog = Program.browse(vals['program_id']).exists() if vals['program_id'] else Program
                _check_program_in_academic_jurisdiction(self.env, target_prog, rows=rows)
            if 'student_id' in vals:
                Partner = self.env['res.partner'].sudo()
                target_student = Partner.browse(vals['student_id']).exists() if vals['student_id'] else Partner
                _check_program_in_academic_jurisdiction(self.env, target_student.program_id, rows=rows)
        res = super().write(vals)
        if scoped and ('student_id' in vals or 'program_id' in vals):
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKrsLine(models.Model):
    _inherit = 'academic.krs.line'

    @api.model_create_multi
    def create(self, vals_list):
        _check_parent_fk_create(self.env, vals_list, 'academic.krs', 'krs_id', lambda krs: krs.program_id)
        return super().create(vals_list)

    def write(self, vals):
        scoped = _is_scoped_academic_staff(self.env)
        _check_parent_fk_write(self.env, vals, 'academic.krs', 'krs_id', lambda krs: krs.program_id)
        res = super().write(vals)
        if scoped and 'krs_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKhs(models.Model):
    _inherit = 'academic.khs'

    @api.model_create_multi
    def create(self, vals_list):
        _check_parent_fk_create(self.env, vals_list, 'res.partner', 'student_id', lambda s: s.program_id)
        return super().create(vals_list)

    def write(self, vals):
        scoped = _is_scoped_academic_staff(self.env)
        _check_parent_fk_write(self.env, vals, 'res.partner', 'student_id', lambda s: s.program_id)
        res = super().write(vals)
        if scoped and 'student_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKhsLine(models.Model):
    _inherit = 'academic.khs.line'

    @api.model_create_multi
    def create(self, vals_list):
        _check_parent_fk_create(self.env, vals_list, 'academic.khs', 'khs_id', lambda khs: khs.student_id.program_id)
        return super().create(vals_list)

    def write(self, vals):
        scoped = _is_scoped_academic_staff(self.env)
        _check_parent_fk_write(self.env, vals, 'academic.khs', 'khs_id', lambda khs: khs.student_id.program_id)
        res = super().write(vals)
        if scoped and 'khs_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res
