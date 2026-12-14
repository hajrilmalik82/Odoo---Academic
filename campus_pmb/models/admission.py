import logging
import re

from odoo import api, fields, models, Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)
# Unforgeable per-process sentinel: prevents JSON-RPC callers from passing a
# truthy context flag to bypass action_accept() / action_register() via write().
_STATE_TRANSITION_TOKEN = object()


def _escape_like(value):
    """Escape LIKE/ILIKE wildcards for exact case-insensitive matches."""
    return (value or '').replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _check_pmb_program_jurisdiction(env, program):
    """Ensure non-admin PMB officers cannot create or move admissions outside their scope."""
    user = env.user
    if env.su or user.has_group('campus_core.group_campus_administrator'):
        return
    if not user.has_group('campus_pmb.group_pmb'):
        return
    employees = user.employee_ids.sudo().with_context(active_test=True).filtered(
        lambda emp: emp.active and bool(emp.academic_role)
    )
    rows = employees.jurisdiction_ids.filtered(lambda j: j.scope == 'pmb')
    if not any(row._covers_program(program) for row in rows):
        raise AccessError(env._(
            "You are not authorized to manage admission records outside your assigned PMB jurisdiction."
        ))


class CampusAdmission(models.Model):
    _name = 'campus.admission'
    _description = 'New Student Admission'
    _order = 'registration_date desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'campus.searchpanel.group.domain.mixin']

    @api.model
    def _admission_path_selection(self):
        """One definition, shared with campus.admission.requirement."""
        return [
            ('regular', self.env._('Regular')),
            ('scholarship', self.env._('Scholarship')),
            ('transfer', self.env._('Transfer')),
        ]

    registration_number = fields.Char(
        string='Registration Number',
        required=True,
        copy=False,
        readonly=True,
        index=True,
        default=lambda self: 'New',
        tracking=True,
    )
    name = fields.Char(string='Applicant Name', required=True, tracking=True)
    email = fields.Char(string='Email', required=True, tracking=True)
    phone = fields.Char(string='Phone', tracking=True)
    previous_school = fields.Char(string='Previous School', tracking=True)
    admission_path = fields.Selection(
        selection=lambda self: self._admission_path_selection(),
        string='Admission Path', default='regular', required=True, tracking=True,
    )

    registration_date = fields.Date(
        string='Registration Date', default=fields.Date.context_today, tracking=True,
    )
    faculty_id = fields.Many2one(
        'academic.faculty', string='Faculty', required=True, tracking=True, index=True,
    )
    program_id = fields.Many2one(
        'academic.program', string='Program', required=True, tracking=True,
        domain="[('faculty_id', '=', faculty_id)]", index=True,
    )
    academic_year_id = fields.Many2one(
        'academic.year', string='Academic Year', required=True, tracking=True, index=True,
    )

    partner_id = fields.Many2one(
        'res.partner', string='Student Profile', readonly=True, tracking=True, copy=False,
        index='btree_not_null',
    )
    user_id = fields.Many2one(
        'res.users', string='Portal User', readonly=True, tracking=True, copy=False,
        index='btree_not_null',
    )

    @api.onchange('faculty_id')
    def _onchange_faculty_id_clear_program(self):
        if self.program_id and self.program_id.faculty_id != self.faculty_id:
            self.program_id = False

    @api.constrains('faculty_id', 'program_id')
    def _check_program_belongs_to_faculty(self):
        for record in self:
            if (
                record.program_id
                and record.faculty_id
                and record.program_id.faculty_id != record.faculty_id
            ):
                raise ValidationError(self.env._(
                    "Program '%(program)s' does not belong to Faculty '%(faculty)s'."
                ) % {
                    'program': record.program_id.display_name,
                    'faculty': record.faculty_id.display_name,
                })

    @api.model
    def _validate_email_value(self, email):
        if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email.strip()):
            raise ValidationError(self.env._("Invalid email address format: %(email)s") % {'email': email})

    @api.model
    def _validate_phone_value(self, phone):
        if not phone:
            return
        cleaned = re.sub(r'[\s\-\(\)\.]', '', phone)
        if not re.match(r'^\+?[0-9]{8,15}$', cleaned):
            raise ValidationError(self.env._("Invalid phone number format: %(phone)s") % {'phone': phone})

    @api.constrains('email')
    def _check_email_format(self):
        for record in self:
            self._validate_email_value(record.email)

    @api.constrains('phone')
    def _check_phone(self):
        for record in self:
            self._validate_phone_value(record.phone)

    document_line_ids = fields.One2many(
        'campus.admission.document', 'admission_id', string='Document Checklist',
    )
    required_document_count = fields.Integer(
        string='Required Documents', compute='_compute_document_progress', store=True,
    )
    received_document_count = fields.Integer(
        string='Received Documents', compute='_compute_document_progress', store=True,
    )
    documents_complete = fields.Boolean(
        string='Documents Complete', compute='_compute_document_progress',
        store=True, tracking=True,
    )
    currency_id = fields.Many2one(
        'res.currency', compute='_compute_currency_id',
    )

    @api.depends_context('company')
    def _compute_currency_id(self):
        default_currency = self.env.company.currency_id
        for record in self:
            record.currency_id = default_currency

    registration_fee = fields.Monetary(
        string='Registration Fee', compute='_compute_fees', store=True,
        readonly=False, currency_field='currency_id', tracking=True,
    )
    registration_fee_paid = fields.Boolean(
        string='Registration Fee Paid', tracking=True, copy=False,
    )
    reregistration_fee = fields.Monetary(
        string='Re-registration Fee', compute='_compute_fees', store=True,
        readonly=False, currency_field='currency_id', tracking=True,
    )
    reregistration_fee_paid = fields.Boolean(
        string='Re-registration Fee Paid', tracking=True, copy=False,
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('document_review', 'Document Review'),
        ('accepted', 'Accepted'),
        ('registered', 'Registered'),
        ('rejected', 'Rejected'),
    ], string='Status', default='draft', required=True, tracking=True, index=True, copy=False)

    _unique_registration_number = models.UniqueIndex(
        "(registration_number) WHERE registration_number <> 'New'",
        "Admission registration number must be unique.",
    )
    _email_year_unique = models.UniqueIndex(
        "(lower(email), academic_year_id)",
        "An admission record already exists for this email in this academic year.",
    )

    @api.constrains('registration_fee', 'reregistration_fee')
    def _check_non_negative_fees(self):
        for record in self:
            if record.registration_fee < 0 or record.reregistration_fee < 0:
                raise ValidationError(self.env._("Admission fees cannot be negative."))

    _SYSTEM_MANAGED_FIELDS = frozenset(('partner_id', 'user_id', 'registration_number'))
    _COMPUTED_PROTECTED_FIELDS = frozenset((
        'required_document_count', 'received_document_count', 'documents_complete',
    ))

    @api.model
    def _expected_configured_fees(self, admission_path, program, fee_index=None):
        """Return (registration_fee, reregistration_fee) from campus.admission.fee rules."""
        Fee = self.env['campus.admission.fee']
        if fee_index is None:
            fee_index = Fee._build_fee_index()
        return (
            Fee._lookup_fee_from_index(fee_index, 'registration', admission_path, program),
            Fee._lookup_fee_from_index(fee_index, 'reregistration', admission_path, program),
        )

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        Program = self.env['academic.program'].sudo()
        prog_ids = list({v['program_id'] for v in vals_list if v.get('program_id')})
        prog_map = {p.id: p for p in Program.browse(prog_ids).exists()} if prog_ids else {}
        Fee = self.env['campus.admission.fee']
        fee_index = (
            Fee._build_fee_index()
            if not is_admin and any(
                'registration_fee' in v or 'reregistration_fee' in v for v in vals_list
            )
            else None
        )
        cleaned = []
        needs_sequence_indices = []
        for idx, raw_vals in enumerate(vals_list):
            vals = dict(raw_vals)
            if not self.env.su and self._COMPUTED_PROTECTED_FIELDS.intersection(vals):
                raise AccessError(self.env._("Computed document progress fields cannot be set directly."))
            if vals.get('email'):
                vals['email'] = str(vals['email']).strip().lower()
                self._validate_email_value(vals['email'])
            if vals.get('phone'):
                self._validate_phone_value(vals['phone'])
            if not is_admin and ('partner_id' in vals or 'user_id' in vals):
                raise AccessError(self.env._("Student profile and portal user links are managed automatically upon registration."))
            program = prog_map.get(vals.get('program_id'), Program.browse())
            if not self.env.su:
                _check_pmb_program_jurisdiction(self.env, program)
            if vals.get('faculty_id') and program and program.faculty_id.id != vals['faculty_id']:
                raise ValidationError(self.env._(
                    "Program '%(program)s' does not belong to Faculty '%(faculty)s'."
                ) % {
                    'program': program.display_name,
                    'faculty': self.env['academic.faculty'].sudo().browse(vals['faculty_id']).display_name,
                })
            if not is_admin and ('registration_fee' in vals or 'reregistration_fee' in vals):
                path = vals.get('admission_path') or 'regular'
                exp_reg, exp_rereg = self._expected_configured_fees(path, program, fee_index=fee_index)
                if 'registration_fee' in vals and float_compare(vals['registration_fee'] or 0.0, exp_reg, precision_digits=2) != 0:
                    raise AccessError(self.env._("Only Campus Administrators can manually override configured admission fees."))
                if 'reregistration_fee' in vals and float_compare(vals['reregistration_fee'] or 0.0, exp_rereg, precision_digits=2) != 0:
                    raise AccessError(self.env._("Only Campus Administrators can manually override configured admission fees."))
            if vals.get('state') and vals['state'] != 'draft':
                raise ValidationError(self.env._("New admissions must start in draft status."))
            if not vals.get('registration_number') or vals.get('registration_number') == 'New':
                needs_sequence_indices.append(idx)
            elif not is_admin:
                raise AccessError(self.env._("Registration numbers are assigned automatically."))
            cleaned.append(vals)

        # Allocate sequence numbers ONLY after all validation passes so rejected
        # or invalid payloads do not burn PMB sequence numbers.
        Sequence = self.env['ir.sequence'].sudo()
        for idx in needs_sequence_indices:
            cleaned[idx]['registration_number'] = Sequence.next_by_code('campus.admission') or 'New'

        Document = self.env['campus.admission.document']
        specs_by_path = {}
        custom_doc_indices = []
        for idx, vals in enumerate(cleaned):
            if not vals.get('document_line_ids'):
                path = vals.get('admission_path', 'regular')
                if path not in specs_by_path:
                    specs_by_path[path] = Document._default_document_specs(path)
                vals['document_line_ids'] = [
                    Command.create({'document_type': document_type, 'required': required})
                    for document_type, required in specs_by_path[path]
                ]
            else:
                custom_doc_indices.append(idx)
        records = super().create(cleaned)
        if custom_doc_indices:
            records.browse([records[idx].id for idx in custom_doc_indices])._ensure_default_documents(
                enforce_required=not is_admin,
            )
        return records

    def copy(self, default=None):
        raise UserError(self.env._(
            "Admission records cannot be duplicated. Create a new application for the applicant instead."
        ))

    @api.depends('document_line_ids.required', 'document_line_ids.received')
    def _compute_document_progress(self):
        for record in self:
            required_lines = record.document_line_ids.filtered('required')
            received_lines = required_lines.filtered('received')
            record.required_document_count = len(required_lines)
            record.received_document_count = len(received_lines)
            record.documents_complete = bool(record.document_line_ids) and len(required_lines) == len(received_lines)

    @api.depends('admission_path', 'program_id')
    def _compute_fees(self):
        Fee = self.env['campus.admission.fee']
        fee_index = Fee._build_fee_index()
        for record in self:
            if record.state in ('accepted', 'registered', 'rejected'):
                # Preserve historical fees once acceptance/decision is finalized.
                continue
            record.registration_fee = Fee._lookup_fee_from_index(
                fee_index, 'registration', record.admission_path, record.program_id,
            )
            record.reregistration_fee = Fee._lookup_fee_from_index(
                fee_index, 'reregistration', record.admission_path, record.program_id,
            )

    def _ensure_default_documents(self, prune_unreceived=False, enforce_required=False):
        Document = self.env['campus.admission.document']
        specs_by_path = {}
        for record in self:
            path = record.admission_path
            if path not in specs_by_path:
                specs_by_path[path] = Document._default_document_specs(path)
            default_specs = specs_by_path[path]
            spec_map = dict(default_specs)
            existing_by_type = {line.document_type: line for line in record.document_line_ids}
            commands = []
            for doc_type, required in default_specs:
                if doc_type not in existing_by_type:
                    commands.append(Command.create({
                        'document_type': doc_type,
                        'required': required,
                    }))
                elif (prune_unreceived or (enforce_required and required)) and existing_by_type[doc_type].required != required:
                    commands.append(Command.update(
                        existing_by_type[doc_type].id, {'required': required},
                    ))
            if prune_unreceived:
                for doc_type, line in existing_by_type.items():
                    if doc_type not in spec_map and not line.received:
                        commands.append(Command.delete(line.id))
            if commands:
                record.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({
                    'document_line_ids': commands,
                })

    _STATE_TRANSITIONS = {
        'draft': {'submitted', 'rejected'},
        'submitted': {'document_review', 'rejected'},
        'document_review': {'accepted', 'rejected'},
        'accepted': {'registered', 'rejected'},
        'registered': set(),
        'rejected': set(),
    }

    def _check_state_transition_allowed(self, new_state):
        """Data integrity, not permission: it holds for sudo and admins too."""
        for record in self:
            if record.state == new_state:
                continue
            if new_state not in self._STATE_TRANSITIONS.get(record.state, set()):
                raise ValidationError(self.env._(
                    "Invalid admission status change from '%(old)s' to '%(new)s'."
                ) % {'old': record.state, 'new': new_state})

    _ACCEPTED_LOCKED_FIELDS = {
        'admission_path', 'faculty_id', 'program_id', 'academic_year_id',
        'email', 'registration_fee', 'registration_fee_paid', 'document_line_ids',
    }
    _REGISTERED_LOCKED_FIELDS = _ACCEPTED_LOCKED_FIELDS | {
        'name', 'phone', 'previous_school', 'registration_date',
        'reregistration_fee', 'reregistration_fee_paid',
    }

    def _check_post_acceptance_locks(self, vals):
        """Freeze academic choice, checklist, and settled fees once decided."""
        if self._REGISTERED_LOCKED_FIELDS.intersection(vals):
            finalized = self.filtered(lambda r: r.state in ('registered', 'rejected'))
            if finalized:
                raise ValidationError(self.env._(
                    "Core admission details, fees, and documents cannot be modified once an application is %(state)s."
                ) % {'state': finalized[0].state})
        if self._ACCEPTED_LOCKED_FIELDS.intersection(vals):
            accepted = self.filtered(lambda r: r.state == 'accepted')
            if accepted:
                raise ValidationError(self.env._(
                    "Application details, documents, and registration fees are locked after acceptance."
                ))

    def _write_state(self, new_state):
        """Perform a state change authorized by a workflow action method."""
        self.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({'state': new_state})

    def write(self, vals):
        is_token = self.env.context.get('_pmb_state_token') is _STATE_TRANSITION_TOKEN
        is_admin = self.env.su or self.env.user.has_group('campus_core.group_campus_administrator')
        if not self.env.su and self._COMPUTED_PROTECTED_FIELDS.intersection(vals):
            raise AccessError(self.env._("Computed document progress fields cannot be modified directly."))
        if not is_token and not is_admin and self._SYSTEM_MANAGED_FIELDS.intersection(vals):
            raise AccessError(self.env._(
                "Registration number, student profile, and portal user links cannot be modified directly."
            ))
        if not self.env.su and 'program_id' in vals:
            target_prog = (
                self.env['academic.program'].sudo().browse(vals['program_id']).exists()
                if vals['program_id'] else self.env['academic.program']
            )
            _check_pmb_program_jurisdiction(self.env, target_prog)
        if not is_token and not is_admin and ('registration_fee' in vals or 'reregistration_fee' in vals):
            Program = self.env['academic.program'].sudo()
            fee_index = self.env['campus.admission.fee']._build_fee_index()
            for record in self:
                path = vals.get('admission_path', record.admission_path)
                program = (
                    Program.browse(vals['program_id'])
                    if 'program_id' in vals and vals['program_id']
                    else (Program.browse() if 'program_id' in vals else record.program_id)
                )
                exp_reg, exp_rereg = self._expected_configured_fees(path, program, fee_index=fee_index)
                if (
                    'registration_fee' in vals
                    and float_compare(vals['registration_fee'] or 0.0, exp_reg, precision_digits=2) != 0
                ):
                    raise AccessError(self.env._(
                        "Only Campus Administrators can manually override configured admission fees."
                    ))
                if (
                    'reregistration_fee' in vals
                    and float_compare(vals['reregistration_fee'] or 0.0, exp_rereg, precision_digits=2) != 0
                ):
                    raise AccessError(self.env._(
                        "Only Campus Administrators can manually override configured admission fees."
                    ))
        self._check_post_acceptance_locks(vals)
        if 'email' in vals and vals['email']:
            vals = dict(vals, email=str(vals['email']).strip().lower())
        if 'state' in vals:
            self._check_state_transition_allowed(vals['state'])
            changing = self.filtered(lambda r: r.state != vals['state'])
            if changing and not is_token:
                raise ValidationError(self.env._(
                    "Admission status cannot be changed directly; use the workflow action buttons."
                ))

        track_fee_increase = (
            not is_token
            and ('admission_path' in vals or 'program_id' in vals)
        )
        old_fees = {
            rec.id: (rec.registration_fee, rec.reregistration_fee)
            for rec in self
        } if track_fee_increase else {}

        path_changing = (
            self.filtered(lambda r: r.state in ('draft', 'submitted', 'document_review') and r.admission_path != vals['admission_path'])
            if 'admission_path' in vals else self.browse()
        )
        res = super().write(vals)
        if not self.env.su and ('program_id' in vals or 'faculty_id' in vals):
            self.flush_recordset()
            self.check_access('write')
        if track_fee_increase:
            reset_reg = self.browse()
            reset_rereg = self.browse()
            for rec in self:
                prev_reg, prev_rereg = old_fees.get(rec.id, (0.0, 0.0))
                if (
                    rec.registration_fee_paid
                    and 'registration_fee_paid' not in vals
                    and float_compare(rec.registration_fee, prev_reg, precision_digits=2) > 0
                ):
                    reset_reg |= rec
                if (
                    rec.reregistration_fee_paid
                    and 'reregistration_fee_paid' not in vals
                    and float_compare(rec.reregistration_fee, prev_rereg, precision_digits=2) > 0
                ):
                    reset_rereg |= rec
            if reset_reg:
                reset_reg.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({
                    'registration_fee_paid': False,
                })
            if reset_rereg:
                reset_rereg.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({
                    'reregistration_fee_paid': False,
                })
        if path_changing:
            path_changing._ensure_default_documents(prune_unreceived=True)
        return res

    def unlink(self):
        protected = self.filtered(
            lambda r: r.state in ('accepted', 'registered', 'rejected')
            or r.registration_fee_paid
            or r.reregistration_fee_paid
        )
        if protected:
            raise ValidationError(self.env._(
                "Admissions with recorded fee payments or finalized decisions cannot be deleted. Reject them instead."
            ))
        return super().unlink()

    def _pmb_activity_assignee(self, program, jurisdictions=None):
        """Return an active PMB officer covering ``program`` or fallback to current user."""
        if jurisdictions is None:
            jurisdictions = self.env['campus.jurisdiction'].sudo().search([
                ('scope', '=', 'pmb'),
                ('employee_id.active', '=', True),
                ('employee_id.academic_role', '!=', False),
            ])
        for row in jurisdictions:
            user = row.employee_id.user_id
            if not user or not user.active or user._is_public():
                continue
            if not user.has_group('campus_pmb.group_pmb'):
                continue
            if row._covers_program(program):
                return user
        return self.env.user if not self.env.user._is_public() else self.env['res.users']

    def _schedule_pmb_activity(self, xmlid, summary_by_record, jurisdictions=None):
        activity_type = self.env.ref(xmlid, raise_if_not_found=False)
        if not activity_type or not self:
            return
        if jurisdictions is None:
            jurisdictions = self.env['campus.jurisdiction'].sudo().search([
                ('scope', '=', 'pmb'),
                ('employee_id.active', '=', True),
                ('employee_id.academic_role', '!=', False),
            ])
        assignee_by_program = {}
        for record in self:
            prog_id = record.program_id.id
            if prog_id not in assignee_by_program:
                assignee_by_program[prog_id] = record._pmb_activity_assignee(
                    record.program_id, jurisdictions=jurisdictions,
                )
            assignee = assignee_by_program[prog_id]
            if not assignee:
                continue
            open_same = record.activity_ids.filtered(
                lambda act: act.activity_type_id == activity_type
            )
            if not open_same:
                summary = summary_by_record(record) if callable(summary_by_record) else summary_by_record
                record.activity_schedule(xmlid, user_id=assignee.id, summary=summary)

    def _schedule_review_and_payment_activities(self, review_summary_tpl):
        jurisdictions = self.env['campus.jurisdiction'].sudo().search([
            ('scope', '=', 'pmb'),
            ('employee_id.active', '=', True),
            ('employee_id.academic_role', '!=', False),
        ])
        self._schedule_pmb_activity(
            'campus_pmb.mail_activity_type_document_review',
            lambda rec: review_summary_tpl % (rec.name or '-'),
            jurisdictions=jurisdictions,
        )
        unpaid = self.filtered(lambda rec: rec.registration_fee > 0 and not rec.registration_fee_paid)
        if unpaid:
            pay_tpl = self.env._("Verify registration fee payment for %s")
            unpaid._schedule_pmb_activity(
                'campus_pmb.mail_activity_type_payment_verification',
                lambda rec: pay_tpl % (rec.name or '-'),
                jurisdictions=jurisdictions,
            )

    def _check_registration_fee_paid(self, error_message):
        unpaid_reg = self.filtered(
            lambda record: record.registration_fee > 0 and not record.registration_fee_paid
        )
        if unpaid_reg:
            raise UserError(error_message)

    def _require_state(self, allowed_states):
        """Refuse the action unless every record is in one of these states."""
        wrong = self.filtered(lambda record: record.state not in allowed_states)
        if wrong:
            raise UserError(self.env._(
                "This action is not allowed from the current admission status."
            ))

    def action_submit(self):
        self._check_pmb_staff(self.env._("submit an application"))
        self._require_state({'draft'})
        self._ensure_default_documents()
        self._write_state('submitted')
        self._schedule_review_and_payment_activities(
            self.env._("Review admission documents for %s"),
        )

    def action_start_document_review(self):
        self._check_pmb_staff(self.env._("start document review"))
        self._require_state({'submitted'})
        self._write_state('document_review')
        self._schedule_review_and_payment_activities(
            self.env._("Complete document verification for %s"),
        )

    def _check_pmb_staff(self, action_label):
        """Ensure only PMB staff or Campus Administrators run admission decisions."""
        if self.env.su:
            return
        user = self.env.user
        if user.has_group('campus_pmb.group_pmb') or user.has_group('campus_core.group_campus_administrator'):
            self.check_access('write')
            return
        raise AccessError(self.env._("Only PMB staff or Campus Administrators can %s.") % action_label)

    def _check_may_accept(self):
        """Accepting an applicant is a PMB decision, not an ordinary edit."""
        self._check_pmb_staff(self.env._("accept an application"))

    def action_reject(self):
        self._check_pmb_staff(self.env._("reject an application"))
        self._require_state({'draft', 'submitted', 'document_review', 'accepted'})
        already_linked = self.filtered(lambda r: r.partner_id or r.user_id)
        if already_linked:
            raise UserError(self.env._("Admissions that already have a linked student account cannot be rejected."))
        self.activity_feedback([
            'campus_pmb.mail_activity_type_document_review',
            'campus_pmb.mail_activity_type_payment_verification',
            'campus_pmb.mail_activity_type_create_account',
        ])
        self._write_state('rejected')

    def action_accept(self):
        """The single path into the 'accepted' state."""
        self._check_may_accept()
        self._require_state({'document_review'})
        incomplete = self.filtered(lambda record: not record.documents_complete)
        if incomplete:
            raise UserError(self.env._("All required documents must be received first."))
        self._check_registration_fee_paid(
            self.env._("Registration fee must be paid before accepting an applicant.")
        )
        self._write_state('accepted')
        self.activity_feedback([
            'campus_pmb.mail_activity_type_document_review',
            'campus_pmb.mail_activity_type_payment_verification',
        ])
        account_tpl = self.env._("Create student portal account and NIM for %s")
        self._schedule_pmb_activity(
            'campus_pmb.mail_activity_type_create_account',
            lambda rec: account_tpl % (rec.name or '-'),
        )
        unpaid_rereg = self.filtered(
            lambda rec: rec.reregistration_fee > 0 and not rec.reregistration_fee_paid
        )
        if unpaid_rereg:
            rereg_tpl = self.env._("Verify re-registration fee payment for %s")
            unpaid_rereg._schedule_pmb_activity(
                'campus_pmb.mail_activity_type_payment_verification',
                lambda rec: rereg_tpl % (rec.name or '-'),
            )
