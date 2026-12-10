from odoo import _, api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain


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
    user = env.user
    if env.su or user.has_group('campus_core.group_campus_administrator'):
        return
    if not user.has_group('campus_core.group_campus_academic_staff'):
        return
    if rows is None:
        rows = _active_academic_jurisdiction_rows(env)
    if not any(row._covers_program(program) for row in rows):
        raise AccessError(_(
            "You are not authorized to manage academic records outside your assigned jurisdiction."
        ))


def _can_read_all_employee_chatter(env):
    return (
        env.su
        or env.user.has_group('hr.group_hr_user')
        or env.user.has_group('campus_core.group_campus_administrator')
    )


def _own_employee_ids(env):
    return env.user.employee_ids.sudo().with_context(active_test=False).ids


def _merge_forbidden_access(existing_result, blocked):
    """Combine a new forbidden recordset with an existing _check_access() result."""
    if not blocked:
        return existing_result
    if existing_result:
        prev_forbidden, prev_error = existing_result
        return prev_forbidden | blocked, prev_error
    return blocked, lambda: AccessError(_(
        "You are not allowed to access HR records of other employees."
    ))


class AcademicKrs(models.Model):
    _inherit = 'academic.krs'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and self.env.user.has_group('campus_core.group_campus_academic_staff') and not self.env.user.has_group('campus_core.group_campus_administrator'):
            rows = _active_academic_jurisdiction_rows(self.env)
            Program = self.env['academic.program'].sudo()
            Partner = self.env['res.partner'].sudo()
            prog_map = {p.id: p for p in Program.browse({v['program_id'] for v in vals_list if v.get('program_id')})}
            student_map = {s.id: s for s in Partner.browse({v['student_id'] for v in vals_list if v.get('student_id')})}
            for vals in vals_list:
                checked = False
                if vals.get('program_id'):
                    _check_program_in_academic_jurisdiction(self.env, prog_map[vals['program_id']], rows=rows)
                    checked = True
                if vals.get('student_id'):
                    _check_program_in_academic_jurisdiction(self.env, student_map[vals['student_id']].program_id, rows=rows)
                    checked = True
                if not checked:
                    _check_program_in_academic_jurisdiction(self.env, Program, rows=rows)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if 'program_id' in vals:
                target_prog = (
                    self.env['academic.program'].sudo().browse(vals['program_id'])
                    if vals['program_id'] else self.env['academic.program']
                )
                _check_program_in_academic_jurisdiction(self.env, target_prog)
            if 'student_id' in vals:
                target_student = (
                    self.env['res.partner'].sudo().browse(vals['student_id'])
                    if vals['student_id'] else self.env['res.partner']
                )
                _check_program_in_academic_jurisdiction(self.env, target_student.program_id)
        res = super().write(vals)
        if not self.env.su and ('student_id' in vals or 'program_id' in vals):
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKrsLine(models.Model):
    _inherit = 'academic.krs.line'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and self.env.user.has_group('campus_core.group_campus_academic_staff') and not self.env.user.has_group('campus_core.group_campus_administrator'):
            rows = _active_academic_jurisdiction_rows(self.env)
            Krs = self.env['academic.krs'].sudo()
            krs_map = {k.id: k for k in Krs.browse({v['krs_id'] for v in vals_list if v.get('krs_id')})}
            for vals in vals_list:
                krs = krs_map.get(vals.get('krs_id'), Krs)
                _check_program_in_academic_jurisdiction(self.env, krs.program_id, rows=rows)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and 'krs_id' in vals:
            target_krs = (
                self.env['academic.krs'].sudo().browse(vals['krs_id'])
                if vals['krs_id'] else self.env['academic.krs']
            )
            _check_program_in_academic_jurisdiction(self.env, target_krs.program_id)
        res = super().write(vals)
        if not self.env.su and 'krs_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKhs(models.Model):
    _inherit = 'academic.khs'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and self.env.user.has_group('campus_core.group_campus_academic_staff') and not self.env.user.has_group('campus_core.group_campus_administrator'):
            rows = _active_academic_jurisdiction_rows(self.env)
            Partner = self.env['res.partner'].sudo()
            student_map = {s.id: s for s in Partner.browse({v['student_id'] for v in vals_list if v.get('student_id')})}
            for vals in vals_list:
                student = student_map.get(vals.get('student_id'), Partner)
                _check_program_in_academic_jurisdiction(self.env, student.program_id, rows=rows)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and 'student_id' in vals:
            target_student = (
                self.env['res.partner'].sudo().browse(vals['student_id'])
                if vals['student_id'] else self.env['res.partner']
            )
            _check_program_in_academic_jurisdiction(self.env, target_student.program_id)
        res = super().write(vals)
        if not self.env.su and 'student_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res


class AcademicKhsLine(models.Model):
    _inherit = 'academic.khs.line'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and self.env.user.has_group('campus_core.group_campus_academic_staff') and not self.env.user.has_group('campus_core.group_campus_administrator'):
            rows = _active_academic_jurisdiction_rows(self.env)
            Khs = self.env['academic.khs'].sudo()
            khs_map = {k.id: k for k in Khs.browse({v['khs_id'] for v in vals_list if v.get('khs_id')})}
            for vals in vals_list:
                khs = khs_map.get(vals.get('khs_id'), Khs)
                _check_program_in_academic_jurisdiction(self.env, khs.student_id.program_id, rows=rows)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and 'khs_id' in vals:
            target_khs = (
                self.env['academic.khs'].sudo().browse(vals['khs_id'])
                if vals['khs_id'] else self.env['academic.khs']
            )
            _check_program_in_academic_jurisdiction(self.env, target_khs.student_id.program_id)
        res = super().write(vals)
        if not self.env.su and 'khs_id' in vals:
            self.flush_recordset()
            self.check_access('write')
        return res


class HrEmployeeChatterSecurity(models.Model):
    """Mask colleague HR chatter/activity fields on hr.employee reads for non-HR campus users."""
    _inherit = 'hr.employee'

    _PRIVATE_CHATTER_DEFAULTS = {
        'message_ids': list,
        'activity_ids': list,
        'message_follower_ids': list,
        'message_partner_ids': list,
        'message_main_attachment_id': lambda: False,
        'message_attachment_count': lambda: 0,
        'message_is_follower': lambda: False,
        'message_needaction': lambda: False,
        'message_needaction_counter': lambda: 0,
        'message_has_error': lambda: False,
        'message_has_error_counter': lambda: 0,
        'activity_state': lambda: False,
        'activity_user_id': lambda: False,
        'activity_type_id': lambda: False,
        'activity_type_icon': lambda: False,
        'activity_date_deadline': lambda: False,
        'my_activity_date_deadline': lambda: False,
        'activity_summary': lambda: False,
        'activity_exception_decoration': lambda: False,
        'activity_exception_icon': lambda: False,
    }

    def _mask_colleague_chatter_rows(self, rows):
        if rows and not _can_read_all_employee_chatter(self.env):
            own_ids = set(_own_employee_ids(self.env))
            for row in rows:
                if row.get('id') not in own_ids:
                    for key, factory in self._PRIVATE_CHATTER_DEFAULTS.items():
                        if key in row:
                            row[key] = factory()
        return rows

    def read(self, fields=None, load='_classic_read'):
        rows = super().read(fields=fields, load=load)
        return self._mask_colleague_chatter_rows(rows)

    def web_read(self, specification):
        rows = super().web_read(specification)
        return self._mask_colleague_chatter_rows(rows)


class MailMessage(models.Model):
    """Prevent non-HR campus users from reading HR chatter on colleagues' employee records."""
    _inherit = 'mail.message'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        if not _can_read_all_employee_chatter(self.env):
            own_ids = _own_employee_ids(self.env)
            guard = Domain('model', '!=', 'hr.employee') | Domain('res_id', 'in', own_ids)
            domain = Domain(domain) & guard
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        if not self or _can_read_all_employee_chatter(self.env):
            return res
        remaining = self - res[0] if res else self
        if not remaining:
            return res
        own_ids = set(_own_employee_ids(self.env))
        blocked = remaining.sudo().filtered(
            lambda rec: rec.model == 'hr.employee' and rec.res_id not in own_ids
        )
        return _merge_forbidden_access(res, self.browse(blocked.ids))


class MailActivity(models.Model):
    """Prevent non-HR campus users from reading HR activities on colleagues' employee records."""
    _inherit = 'mail.activity'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        if not _can_read_all_employee_chatter(self.env):
            own_ids = _own_employee_ids(self.env)
            guard = Domain('res_model', '!=', 'hr.employee') | Domain('res_id', 'in', own_ids)
            domain = Domain(domain) & guard
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        if not self or _can_read_all_employee_chatter(self.env):
            return res
        remaining = self - res[0] if res else self
        if not remaining:
            return res
        own_ids = set(_own_employee_ids(self.env))
        blocked = remaining.sudo().filtered(
            lambda rec: rec.res_model == 'hr.employee' and rec.res_id not in own_ids
        )
        return _merge_forbidden_access(res, self.browse(blocked.ids))


class MailFollowers(models.Model):
    """Prevent non-HR campus users from reading HR followers on colleagues' employee records."""
    _inherit = 'mail.followers'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        if not _can_read_all_employee_chatter(self.env):
            own_ids = _own_employee_ids(self.env)
            guard = Domain('res_model', '!=', 'hr.employee') | Domain('res_id', 'in', own_ids)
            domain = Domain(domain) & guard
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        if not self or _can_read_all_employee_chatter(self.env):
            return res
        remaining = self - res[0] if res else self
        if not remaining:
            return res
        own_ids = set(_own_employee_ids(self.env))
        blocked = remaining.sudo().filtered(
            lambda rec: rec.res_model == 'hr.employee' and rec.res_id not in own_ids
        )
        return _merge_forbidden_access(res, self.browse(blocked.ids))


class IrAttachment(models.Model):
    """Prevent non-HR campus users from reading HR attachments on colleagues while allowing avatars."""
    _inherit = 'ir.attachment'

    _PUBLIC_EMPLOYEE_IMAGE_FIELDS = (
        'avatar_1920', 'avatar_1024', 'avatar_512', 'avatar_256', 'avatar_128',
        'image_1920', 'image_1024', 'image_512', 'image_256', 'image_128',
    )

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        if not _can_read_all_employee_chatter(self.env):
            own_ids = _own_employee_ids(self.env)
            guard = (
                Domain('res_model', '!=', 'hr.employee')
                | Domain('res_id', 'in', own_ids)
                | Domain('res_field', 'in', self._PUBLIC_EMPLOYEE_IMAGE_FIELDS)
            )
            domain = Domain(domain) & guard
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        if not self or _can_read_all_employee_chatter(self.env):
            return res
        remaining = self - res[0] if res else self
        if not remaining:
            return res
        own_ids = set(_own_employee_ids(self.env))
        blocked = remaining.sudo().filtered(
            lambda rec: (
                rec.res_model == 'hr.employee'
                and rec.res_id not in own_ids
                and rec.res_field not in self._PUBLIC_EMPLOYEE_IMAGE_FIELDS
            )
        )
        return _merge_forbidden_access(res, self.browse(blocked.ids))
