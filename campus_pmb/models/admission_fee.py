from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CampusAdmissionFee(models.Model):
    """Fee configuration for registration and re-registration (daftar ulang)."""

    _name = 'campus.admission.fee'
    _description = 'Admission Fee'
    _order = 'sequence, fee_type, id'

    @api.model
    def _fee_type_selection(self):
        return [
            ('registration', self.env._('Registration Fee')),
            ('reregistration', self.env._('Re-registration Fee')),
        ]

    name = fields.Char(string='Label', compute='_compute_name')
    sequence = fields.Integer(default=10)
    fee_type = fields.Selection(
        selection=lambda self: self._fee_type_selection(),
        string='Fee Type', required=True, default='registration',
    )
    admission_path = fields.Selection(
        selection=lambda self: [('all', self.env._('All Paths'))] + self.env['campus.admission']._admission_path_selection(),
        string='Admission Path', default='all', required=True,
        help="Which applicants this fee applies to. 'All Paths' covers every path unless overridden.",
    )
    program_id = fields.Many2one(
        'academic.program', string='Program', ondelete='cascade',
        help="Leave empty to apply to all study programs.",
    )
    amount = fields.Monetary(
        string='Amount', required=True, default=0.0, currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        'res.currency',
        compute='_compute_currency_id',
    )

    @api.depends_context('company')
    def _compute_currency_id(self):
        default_currency = self.env.company.currency_id
        for record in self:
            record.currency_id = default_currency

    _unique_fee_rule = models.UniqueIndex(
        "(fee_type, admission_path, COALESCE(program_id, 0))",
        "A fee rule for this fee type, admission path, and study program already exists.",
    )

    @api.constrains('amount')
    def _check_amount(self):
        for record in self:
            if record.amount < 0:
                raise ValidationError(self.env._("Fee amount cannot be negative."))

    @api.depends('fee_type', 'admission_path', 'program_id')
    def _compute_name(self):
        fee_types = dict(self._fee_type_selection())
        paths = dict([('all', self.env._('All Paths'))] + self.env['campus.admission']._admission_path_selection())
        for record in self:
            parts = [
                fee_types.get(record.fee_type, ''),
                paths.get(record.admission_path, ''),
            ]
            if record.program_id:
                parts.append(record.program_id.name)
            record.name = ' - '.join(filter(None, parts))

    @api.model
    def _build_fee_index(self, rules=None):
        """Pre-index fee rules into a dict for O(1) lookups across paths/programs."""
        all_rules = self.sudo().search([]) if rules is None else rules
        return {
            (r.fee_type, r.admission_path, r.program_id.id or False): r.amount
            for r in all_rules
        }

    @staticmethod
    def _lookup_fee_from_index(fee_index, fee_type, admission_path=None, program=None):
        """Resolve a fee amount in O(1) following the 4-tier specificity precedence."""
        prog_id = program.id if program else False
        candidates = []
        if admission_path:
            if prog_id:
                candidates.append((fee_type, admission_path, prog_id))
            candidates.append((fee_type, admission_path, False))
        if prog_id:
            candidates.append((fee_type, 'all', prog_id))
        candidates.append((fee_type, 'all', False))
        for key in candidates:
            if key in fee_index:
                return fee_index[key]
        return 0.0

    @api.model
    def _get_fee_amount(
        self, fee_type, admission_path=None, program=None, rules=None,
    ):
        """Return the configured fee amount for the given type, path, and program."""
        if rules is not None:
            fee_index = self._build_fee_index(rules=rules)
            return self._lookup_fee_from_index(fee_index, fee_type, admission_path, program)
        allowed_paths = {'all', admission_path} if admission_path else {'all'}
        allowed_programs = {program.id, False} if program else {False}
        matching_rules = self.sudo().search([
            ('fee_type', '=', fee_type),
            ('admission_path', 'in', list(allowed_paths)),
            ('program_id', 'in', list(allowed_programs)),
        ])
        fee_index = self._build_fee_index(rules=matching_rules)
        return self._lookup_fee_from_index(fee_index, fee_type, admission_path, program)
