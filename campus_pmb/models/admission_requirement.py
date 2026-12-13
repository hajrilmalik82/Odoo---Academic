from odoo import api, fields, models


class CampusAdmissionRequirement(models.Model):
    """Which documents a given admission path asks for."""

    _name = 'campus.admission.requirement'
    _description = 'Admission Document Requirement'
    _order = 'sequence, id'

    name = fields.Char(string='Label', compute='_compute_name')
    sequence = fields.Integer(default=10)
    document_type = fields.Selection(
        selection=lambda self: self.env['campus.admission.document']._document_type_selection(),
        string='Document Type', required=True,
    )
    admission_path = fields.Selection(
        selection=lambda self: [('all', self.env._('All Paths'))] + self.env['campus.admission']._admission_path_selection(),
        string='Admission Path', default='all', required=True,
        help="Which applicants are asked for this document. 'All Paths' covers every one.",
    )
    required = fields.Boolean(string='Required', default=True)

    _unique_requirement = models.Constraint(
        'UNIQUE (document_type, admission_path)',
        "A document type may only be listed once per admission path.",
    )

    @api.depends('document_type', 'admission_path')
    def _compute_name(self):
        types = dict(self.env['campus.admission.document']._document_type_selection())
        paths = dict([('all', self.env._('All Paths'))] + self.env['campus.admission']._admission_path_selection())
        for record in self:
            record.name = '%s - %s' % (
                types.get(record.document_type, ''), paths.get(record.admission_path, ''),
            )
