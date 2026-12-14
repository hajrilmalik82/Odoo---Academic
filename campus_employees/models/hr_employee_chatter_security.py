from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain


def _can_read_all_employee_chatter(env):
    return (
        env.su
        or env.user.has_group('hr.group_hr_user')
        or env.user.has_group('campus_core.group_campus_administrator')
    )


def _needs_colleague_chatter_guard(env):
    """Only non-HR campus users granted hr.employee read ACL need colleague chatter filtering."""
    if _can_read_all_employee_chatter(env):
        return False
    return (
        env.user.has_group('campus_core.group_campus_lecturer')
        or env.user.has_group('campus_core.group_campus_academic_staff')
    )


def _own_employee_ids(env):
    return env.user.sudo().with_context(active_test=False).employee_ids.ids


def _apply_employee_chatter_search_guard(env, domain, model_field, extra_allow=None, bypass_access=False):
    if bypass_access or not _needs_colleague_chatter_guard(env):
        return domain
    own_ids = _own_employee_ids(env)
    guard = Domain(model_field, '!=', 'hr.employee') | Domain('res_id', 'in', own_ids)
    if extra_allow is not None:
        guard |= extra_allow
    return Domain(domain) & guard


def _merge_forbidden_access(env, existing_result, blocked):
    """Combine a new forbidden recordset with an existing _check_access() result."""
    if not blocked:
        return existing_result
    if existing_result:
        prev_forbidden, prev_error = existing_result
        return prev_forbidden | blocked, prev_error
    return blocked, lambda: AccessError(env._(
        "You are not allowed to access HR records of other employees."
    ))


def _check_employee_chatter_access(records, existing_result, model_field, allowed_predicate=None):
    if not records or not _needs_colleague_chatter_guard(records.env):
        return existing_result
    remaining = records - existing_result[0] if existing_result else records
    if not remaining:
        return existing_result
    own_ids = set(_own_employee_ids(records.env))
    blocked = remaining.sudo().filtered(
        lambda rec: (
            rec[model_field] == 'hr.employee'
            and rec.res_id not in own_ids
            and not (allowed_predicate and allowed_predicate(rec))
        )
    )
    return _merge_forbidden_access(records.env, existing_result, records.browse(blocked.ids))


class HrEmployeeChatterSecurity(models.Model):
    """Mask colleague HR chatter/activity fields on hr.employee reads/exports for non-HR users."""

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
            paired = (
                zip(self.ids, rows, strict=True)
                if len(rows) == len(self)
                else ((row.get('id'), row) for row in rows)
            )
            for rec_id, row in paired:
                effective_id = row.get('id', rec_id)
                if effective_id not in own_ids:
                    for key, factory in self._PRIVATE_CHATTER_DEFAULTS.items():
                        if key in row:
                            row[key] = factory()
        return rows

    def _read_format(self, fnames, load='_classic_read'):
        rows = super()._read_format(fnames, load=load)
        return self._mask_colleague_chatter_rows(rows)

    def read(self, fields=None, load='_classic_read'):
        rows = super().read(fields=fields, load=load)
        return self._mask_colleague_chatter_rows(rows)

    def web_read(self, specification):
        rows = super().web_read(specification)
        return self._mask_colleague_chatter_rows(rows)

    def export_data(self, fields_to_export):
        if not self or _can_read_all_employee_chatter(self.env):
            return super().export_data(fields_to_export)
        private_cols = {
            idx
            for idx, field_path in enumerate(fields_to_export)
            if field_path.split('/', 1)[0].split('.', 1)[0] in self._PRIVATE_CHATTER_DEFAULTS
        }
        if not private_cols:
            return super().export_data(fields_to_export)

        own_ids = set(_own_employee_ids(self.env))
        if all(rec_id in own_ids for rec_id in self.ids):
            return super().export_data(fields_to_export)

        safe_fields = [f for idx, f in enumerate(fields_to_export) if idx not in private_cols]
        total_cols = len(fields_to_export)
        combined_datas = []
        # Group contiguous runs of own vs colleague records to avoid O(N) export_data() calls
        # while preserving exact record ordering and x2many multi-row expansion.
        runs = []
        for record in self:
            is_own = record.id in own_ids
            if runs and runs[-1][0] == is_own:
                runs[-1][1].append(record.id)
            else:
                runs.append((is_own, [record.id]))
        for is_own, rec_ids in runs:
            chunk = self.browse(rec_ids)
            if is_own:
                combined_datas.extend(
                    super(HrEmployeeChatterSecurity, chunk).export_data(fields_to_export).get('datas') or []
                )
            elif not safe_fields:
                super(HrEmployeeChatterSecurity, chunk).export_data(['id'])
                combined_datas.extend([[''] * total_cols for _ in rec_ids])
            else:
                safe_rows = super(HrEmployeeChatterSecurity, chunk).export_data(safe_fields).get('datas') or []
                for safe_row in safe_rows:
                    safe_iter = iter(safe_row)
                    combined_datas.append([
                        '' if idx in private_cols else next(safe_iter, '')
                        for idx in range(total_cols)
                    ])
        return {'datas': combined_datas}


class MailMessage(models.Model):
    """Prevent non-HR campus users from reading HR chatter on colleagues' employee records."""

    _inherit = 'mail.message'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        domain = _apply_employee_chatter_search_guard(
            self.env, domain, 'model', bypass_access=kwargs.get('bypass_access', False),
        )
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        return _check_employee_chatter_access(self, res, 'model')


class MailActivity(models.Model):
    """Prevent non-HR campus users from reading HR activities on colleagues' employee records."""

    _inherit = 'mail.activity'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        domain = _apply_employee_chatter_search_guard(
            self.env, domain, 'res_model', bypass_access=kwargs.get('bypass_access', False),
        )
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        return _check_employee_chatter_access(self, res, 'res_model')


class MailFollowers(models.Model):
    """Prevent non-HR campus users from enumerating HR followers on colleagues' employee records."""

    _inherit = 'mail.followers'

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        domain = _apply_employee_chatter_search_guard(
            self.env, domain, 'res_model', bypass_access=kwargs.get('bypass_access', False),
        )
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        return _check_employee_chatter_access(self, res, 'res_model')


class IrAttachment(models.Model):
    """Hide HR attachments on colleagues' employee records while keeping public avatar images visible."""

    _inherit = 'ir.attachment'

    _PUBLIC_EMPLOYEE_IMAGE_FIELDS = (
        'avatar_128', 'avatar_256', 'avatar_512', 'avatar_1024', 'avatar_1920',
        'image_128', 'image_256', 'image_512', 'image_1024', 'image_1920',
    )

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        domain = _apply_employee_chatter_search_guard(
            self.env,
            domain,
            'res_model',
            extra_allow=Domain('res_field', 'in', self._PUBLIC_EMPLOYEE_IMAGE_FIELDS),
            bypass_access=kwargs.get('bypass_access', False),
        )
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_access(self, operation):
        res = super()._check_access(operation)
        return _check_employee_chatter_access(
            self,
            res,
            'res_model',
            allowed_predicate=lambda att: att.res_field in self._PUBLIC_EMPLOYEE_IMAGE_FIELDS,
        )
