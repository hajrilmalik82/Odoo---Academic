from odoo import api, fields, models


class HrEmployeePublic(models.Model):
    """Public directory mirror of academic profile fields for non-HR campus users."""

    _inherit = 'hr.employee.public'

    # Deliberately non-stored: hr.employee.public is backed by a multi-table SQL view
    # (hr_employee JOIN hr_version) that PostgreSQL refuses to UPDATE on recompute.
    academic_role = fields.Selection(related='employee_id.academic_role', readonly=True)
    nidn = fields.Char(related='employee_id.nidn', readonly=True)
    academic_rank = fields.Selection(related='employee_id.academic_rank', readonly=True)
    faculty_id = fields.Many2one(related='employee_id.faculty_id', readonly=True)
    program_id = fields.Many2one(related='employee_id.program_id', readonly=True)
    advisee_count = fields.Integer(related='employee_id.advisee_count', readonly=True)
    schedule_count = fields.Integer(related='employee_id.schedule_count', readonly=True)
    session_count = fields.Integer(related='employee_id.session_count', readonly=True)
    dean_of_faculty_id = fields.Many2one(related='employee_id.dean_of_faculty_id', readonly=True)
    head_of_program_id = fields.Many2one(related='employee_id.head_of_program_id', readonly=True)

    def action_open_advisees(self):
        self.ensure_one()
        return self.employee_id.action_open_advisees()

    def action_assign_advisees(self):
        self.ensure_one()
        return self.employee_id.action_assign_advisees()

    def action_open_schedules(self):
        self.ensure_one()
        return self.employee_id.action_open_schedules()

    def action_open_sessions(self):
        self.ensure_one()
        return self.employee_id.action_open_sessions()

    @api.model
    def _action_open_campus_directory(self, role):
        """Route HR/Campus Admins to hr.employee and non-HR campus roles to hr.employee.public."""
        is_manager = (
            self.env.su
            or self.env.user.has_group('hr.group_hr_user')
            or self.env.user.has_group('campus_core.group_campus_administrator')
        )
        if role == 'lecturer':
            xmlid = (
                'campus_employees.action_hr_employee_lecturer'
                if is_manager
                else 'campus_employees.action_hr_employee_public_lecturer'
            )
        else:
            xmlid = (
                'campus_employees.action_hr_employee_academic_staff'
                if is_manager
                else 'campus_employees.action_hr_employee_public_academic_staff'
            )
        return self.env['ir.actions.actions']._for_xml_id(xmlid)
