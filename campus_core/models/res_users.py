from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _campus_partner_write_domain(self):
        """Default res.partner write domain for Academic Staff (standalone campus_core)."""
        return ['|', ('is_student', '=', True), ('id', '=', self.partner_id.id)]

    def _campus_partner_create_domain(self):
        """Default res.partner create domain for Academic Staff (standalone campus_core)."""
        return [('is_student', '=', True)]

    def _campus_academic_jurisdiction_domain(self, program_path='program_id'):
        """Default Academic Staff record-rule domain (standalone campus_core: university-wide)."""
        return [(1, '=', 1)]
