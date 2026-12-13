from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _campus_partner_write_domain(self):
        return self.employee_ids._academic_partner_write_domain()

    def _campus_partner_create_domain(self):
        return self.employee_ids._academic_partner_create_domain()

    def _campus_academic_jurisdiction_domain(self, program_path='program_id'):
        return self.employee_ids._academic_jurisdiction_domain(program_path)
