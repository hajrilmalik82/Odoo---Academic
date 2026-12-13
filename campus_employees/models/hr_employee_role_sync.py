from odoo import Command, models
from odoo.exceptions import AccessError
from odoo.fields import Domain


class HrEmployeeRoleSync(models.Model):
    """Jurisdiction domain builders and user security-group sync for academic employees."""

    _inherit = 'hr.employee'

    def _jurisdiction_domain(self, scope, program_path):
        """Record-rule domain across all active campus employee records."""
        employees = self.sudo().with_context(active_test=True).filtered(
            lambda emp: emp.active and bool(emp.academic_role)
        )
        if not employees:
            return [(0, '=', 1)]
        rows = employees.jurisdiction_ids.filtered(lambda row: row.scope == scope)
        if not rows:
            return [(0, '=', 1)]
        if len(rows) == 1:
            return rows._domain_for(program_path)
        domains = [row._domain_for(program_path) for row in rows]
        return list(Domain.OR([Domain(d) for d in domains]))

    def _academic_jurisdiction_domain(self, program_path='program_id'):
        """Domain for an Academic Staff member, called from ir.rule.domain_force."""
        return self._jurisdiction_domain('academic', program_path)

    def _academic_partner_read_domain(self):
        """Read domain on res.partner: non-students OR in-jurisdiction students."""
        return list(
            Domain('is_student', '=', False)
            | Domain(self._academic_jurisdiction_domain('program_id'))
        )

    def _academic_partner_write_domain(self):
        """Write domain on res.partner: own partner OR in-jurisdiction students."""
        return list(
            Domain('id', '=', self.env.user.partner_id.id)
            | (
                Domain('is_student', '=', True)
                & Domain(self._academic_jurisdiction_domain('program_id'))
            )
        )

    def _academic_partner_create_domain(self):
        """Create domain on res.partner: in-jurisdiction students only."""
        return list(
            Domain('is_student', '=', True)
            & Domain(self._academic_jurisdiction_domain('program_id'))
        )

    def _check_may_grant_academic_groups(self):
        """Restrict academic role & jurisdiction changes to Campus Administrators."""
        if self.env.su or self.env.user.has_group('campus_core.group_campus_administrator'):
            return
        raise AccessError(self.env._(
            "Only a Campus Administrator can change an employee's Academic Role, "
            "because it grants campus access groups."
        ))

    def _academic_role_groups(self):
        """Map academic_role to the campus group it grants (extensible via super())."""
        return {
            'lecturer': self.env.ref('campus_core.group_campus_lecturer'),
            'academic': self.env.ref('campus_core.group_campus_academic_staff'),
        }

    def _sync_academic_user_role(self, extra_users=None):
        """Recompute campus groups for affected users from active employee records."""
        role_groups = self._academic_role_groups()
        academic_groups = self.env['res.groups'].union(*role_groups.values())
        users = (self.mapped('user_id') | (extra_users or self.env['res.users'])).filtered(bool)
        if not users:
            return

        active_by_user = {}
        active_employees = self.env['hr.employee'].sudo().with_context(active_test=True).search([
            ('user_id', 'in', users.ids),
            ('academic_role', '!=', False),
        ])
        for employee in active_employees:
            group = role_groups.get(employee.academic_role)
            if group:
                active_by_user[employee.user_id.id] = (
                    active_by_user.get(employee.user_id.id, self.env['res.groups']) | group
                )

        empty = self.env['res.groups']
        for user in users:
            keep = active_by_user.get(user.id, empty)
            current = user.sudo().group_ids
            # Preserve any academic group transitively implied by a higher
            # non-managed group (e.g., group_campus_administrator) using Odoo 19's
            # built-in all_implied_ids closure.
            retained_by_implication = (current - academic_groups).all_implied_ids
            to_add = keep - current
            to_remove = (academic_groups - keep - retained_by_implication) & current
            if not to_add and not to_remove:
                continue

            self._check_may_grant_academic_groups()
            user.sudo().write({
                'group_ids': [Command.unlink(group.id) for group in to_remove]
                             + [Command.link(group.id) for group in to_add],
            })
