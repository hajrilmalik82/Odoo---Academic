from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .admission import _STATE_TRANSITION_TOKEN


class CampusAdmissionDocument(models.Model):
    _name = 'campus.admission.document'
    _description = 'Admission Document Checklist'
    _order = 'admission_id, document_type'

    @api.model
    def _document_type_selection(self):
        """One definition of the document types, shared with the requirements."""
        return [
            ('identity_card', self.env._('Identity Card')),
            ('family_card', self.env._('Family Card')),
            ('diploma', self.env._('Diploma or Graduation Letter')),
            ('photo', self.env._('Photo')),
            ('transcript', self.env._('Transcript')),
            ('other', self.env._('Other')),
        ]

    @api.model
    def _default_document_specs(self, admission_path=None):
        """Return ``[(document_type, required), ...]`` for the given admission path."""
        domain = [
            ('admission_path', 'in', ['all', admission_path] if admission_path else ['all']),
        ]
        requirements = self.env['campus.admission.requirement'].sudo().search(domain)
        if not requirements:
            return [(doc_type, True) for doc_type in ('identity_card', 'family_card', 'diploma', 'photo')]
        specs = {}
        ranks = {}
        for req in requirements:
            is_path_specific = req.admission_path != 'all'
            if req.document_type not in specs or is_path_specific >= ranks[req.document_type]:
                specs[req.document_type] = req.required
                ranks[req.document_type] = is_path_specific
        return list(specs.items())

    @api.model
    def _default_document_types(self, admission_path=None):
        """Return configured document types for ``admission_path``."""
        return [doc_type for doc_type, _required in self._default_document_specs(admission_path)]

    admission_id = fields.Many2one(
        'campus.admission', string='Admission', required=True, ondelete='cascade', index=True,
    )
    document_type = fields.Selection(
        selection=lambda self: self._document_type_selection(),
        string='Document Type', required=True,
    )
    required = fields.Boolean(string='Required', default=True)
    received = fields.Boolean(string='Received')
    note = fields.Char(string='Note')

    _unique_document_type_per_admission = models.Constraint(
        'UNIQUE (admission_id, document_type)',
        "Each document type can only appear once per admission.",
    )

    def _check_admission_mutable(self):
        frozen = self.filtered(
            lambda line: line.admission_id.state in ('accepted', 'registered', 'rejected')
        )
        if frozen:
            raise ValidationError(self.env._(
                "Document checklists cannot be modified once an admission is accepted, registered, or rejected."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        is_token = self.env.context.get('_pmb_state_token') is _STATE_TRANSITION_TOKEN
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        adm_ids = {vals['admission_id'] for vals in vals_list if vals.get('admission_id')}
        if adm_ids and not self.env.su and not is_token:
            self.env['campus.admission'].browse(list(adm_ids)).check_access('write')
        admissions = (
            self.env['campus.admission'].sudo().browse(list(adm_ids)).grouped('id')
            if adm_ids else {}
        )
        if adm_ids:
            frozen = [
                adm for adm in admissions.values()
                if adm.state in ('accepted', 'registered', 'rejected')
            ]
            if frozen:
                raise ValidationError(self.env._(
                    "Documents cannot be added once an admission is accepted, registered, or rejected."
                ))
        if not is_admin and not is_token:
            specs_by_path = {}
            for vals in vals_list:
                if 'required' in vals and not vals['required'] and vals.get('admission_id'):
                    adm = admissions.get(vals['admission_id'])
                    path = adm.admission_path if adm else 'regular'
                    if path not in specs_by_path:
                        specs_by_path[path] = dict(self._default_document_specs(path))
                    if specs_by_path[path].get(vals.get('document_type')):
                        raise AccessError(self.env._(
                            "Only Campus Administrators can mark a mandatory admission document as optional."
                        ))
        return super().create(vals_list)

    def write(self, vals):
        self._check_admission_mutable()
        is_token = self.env.context.get('_pmb_state_token') is _STATE_TRANSITION_TOKEN
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if 'admission_id' in vals:
            moved = self.filtered(lambda line: line.admission_id.id != vals['admission_id'])
            if moved:
                raise ValidationError(self.env._(
                    "Admission document checklist lines cannot be moved to another admission record."
                ))
        if 'required' in vals and not is_admin and not is_token:
            raise AccessError(self.env._("Only Campus Administrators can change whether an admission document is required."))
        if 'document_type' in vals and not is_admin and not is_token:
            changed_required = self.filtered(
                lambda line: line.required and line.document_type != vals['document_type']
            )
            if changed_required:
                raise AccessError(self.env._(
                    "Only Campus Administrators can change the document type of a required admission document."
                ))
        return super().write(vals)

    def unlink(self):
        self._check_admission_mutable()
        is_token = self.env.context.get('_pmb_state_token') is _STATE_TRANSITION_TOKEN
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not is_admin and not is_token and self.filtered('required'):
            raise AccessError(self.env._("Only Campus Administrators can delete required admission document lines."))
        return super().unlink()
