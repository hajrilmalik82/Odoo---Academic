from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .thesis_constants import _STATE_TRANSITION_TOKEN


class CampusThesisRequirement(models.Model):
    """Configurable checklist of Yudisium filing documents."""

    _name = 'campus.thesis.requirement'
    _description = 'Yudisium Document Requirement'
    _order = 'sequence, document_type'

    name = fields.Char(string='Label', compute='_compute_name')
    sequence = fields.Integer(default=10)
    document_type = fields.Selection(
        selection=lambda self: self.env['campus.thesis.document']._document_type_selection(),
        string='Document Type',
        required=True,
    )
    required = fields.Boolean(string='Required', default=True)

    _unique_requirement = models.Constraint(
        'UNIQUE (document_type)',
        "Each Yudisium document type may only be configured once.",
    )

    @api.depends('document_type')
    def _compute_name(self):
        types = dict(self.env['campus.thesis.document']._document_type_selection())
        for record in self:
            record.name = types.get(record.document_type, '')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        filing_theses = self.env['campus.thesis'].sudo().search([
            ('state', '=', 'yudisium_docs'),
        ])
        if filing_theses:
            filing_theses._ensure_default_documents()
        return records


class CampusThesisDocument(models.Model):
    """Per-thesis Yudisium document checklist lines."""

    _name = 'campus.thesis.document'
    _description = 'Thesis Yudisium Document Checklist'
    _order = 'thesis_id, sequence, id'

    @api.model
    def _document_type_selection(self):
        return [
            ('final_manuscript', self.env._('Final Thesis Manuscript')),
            ('library_clearance', self.env._('Library Clearance (Bebas Pustaka)')),
            ('tuition_clearance', self.env._('Finance / Tuition Clearance')),
            ('temporary_transcript', self.env._('Verified Temporary Transcript')),
            ('graduation_photo', self.env._('Official Graduation Photo')),
            ('journal_article', self.env._('Scientific Journal / Publication Draft')),
            ('other', self.env._('Other Document')),
        ]

    @api.model
    def _default_document_specs(self):
        """Return [(document_type, required, sequence)] from Yudisium document configuration."""
        requirements = self.env['campus.thesis.requirement'].sudo().search([])
        if not requirements:
            return [
                (doc_type, True, (idx + 1) * 10)
                for idx, doc_type in enumerate((
                    'final_manuscript',
                    'library_clearance',
                    'tuition_clearance',
                    'temporary_transcript',
                ))
            ]
        return [(req.document_type, req.required, req.sequence) for req in requirements]

    thesis_id = fields.Many2one(
        'campus.thesis', string='Thesis', required=True, ondelete='cascade', index=True,
    )
    sequence = fields.Integer(default=10)
    document_type = fields.Selection(
        selection=lambda self: self._document_type_selection(),
        string='Document Type',
        required=True,
    )
    required = fields.Boolean(string='Required', default=True)
    submitted_by_student = fields.Boolean(string='Uploaded by Student', default=False)
    received = fields.Boolean(string='Verified / Received', default=False)
    attachment = fields.Binary(string='File Attachment', attachment=True)
    attachment_filename = fields.Char(string='File Name')
    note = fields.Char(string='Note')

    _unique_document_type_per_thesis = models.UniqueIndex(
        "(thesis_id, document_type)",
        "Each Yudisium document type can only appear once per thesis.",
    )

    _LOCKED_THESIS_STATES = {
        'yudisium_supervisor',
        'yudisium_advisor',
        'yudisium_dean',
        'graduated',
        'cancelled',
    }

    def _is_admin(self):
        return self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')

    def _check_thesis_mutable(self):
        if self.env.context.get('_thesis_state_token') is _STATE_TRANSITION_TOKEN:
            return
        frozen = self.filtered(lambda line: line.thesis_id.state in self._LOCKED_THESIS_STATES)
        if frozen:
            raise ValidationError(self.env._(
                "Yudisium documents are locked once sequential Yudisium approval has begun or the thesis is finalized."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        is_workflow = self.env.context.get('_thesis_state_token') is _STATE_TRANSITION_TOKEN
        is_admin = self._is_admin()
        if not is_workflow:
            thesis_ids = {vals['thesis_id'] for vals in vals_list if vals.get('thesis_id')}
            if thesis_ids:
                theses = self.env['campus.thesis'].browse(list(thesis_ids))
                if not is_admin:
                    theses._check_staff_program_jurisdiction()
                frozen = theses.filtered(lambda thesis: thesis.state in self._LOCKED_THESIS_STATES)
                if frozen:
                    raise ValidationError(self.env._(
                        "Yudisium documents cannot be added once sequential Yudisium approval has begun or the thesis is finalized."
                    ))
            if not is_admin:
                mandatory = {
                    doc_type: required
                    for doc_type, required, _seq in self._default_document_specs()
                }
                for vals in vals_list:
                    if 'required' in vals and not vals['required'] and mandatory.get(vals.get('document_type')):
                        raise AccessError(self.env._(
                            "Only Campus Administrators can mark a mandatory Yudisium document as optional."
                        ))
        return super().create(vals_list)

    def write(self, vals):
        self._check_thesis_mutable()
        is_workflow = self.env.context.get('_thesis_state_token') is _STATE_TRANSITION_TOKEN
        if 'thesis_id' in vals:
            moved = self.filtered(lambda line: line.thesis_id.id != vals['thesis_id'])
            if moved:
                raise ValidationError(self.env._(
                    "Yudisium document checklist lines cannot be moved to another thesis record."
                ))
        if not is_workflow and not self._is_admin():
            self.mapped('thesis_id')._check_staff_program_jurisdiction()
        if 'required' in vals and not is_workflow and not self._is_admin():
            raise AccessError(self.env._(
                "Only Campus Administrators can change whether a Yudisium document is required."
            ))
        if 'received' in vals and not self.env.su:
            user = self.env.user
            if not (
                user.has_group('campus_core.group_campus_academic_staff')
                or user.has_group('campus_core.group_campus_administrator')
            ):
                raise AccessError(self.env._(
                    "Only Academic Staff or Campus Administrators can verify Yudisium documents."
                ))
        return super().write(vals)

    def unlink(self):
        self._check_thesis_mutable()
        is_workflow = self.env.context.get('_thesis_state_token') is _STATE_TRANSITION_TOKEN
        if not is_workflow and not self._is_admin():
            self.mapped('thesis_id')._check_staff_program_jurisdiction()
            if self.filtered('required'):
                raise AccessError(self.env._(
                    "Required Yudisium document checklist lines can only be deleted by Campus Administrators."
                ))
        return super().unlink()
