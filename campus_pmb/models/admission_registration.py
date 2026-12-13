import re
import zlib

from psycopg2 import IntegrityError
from psycopg2.errors import LockNotAvailable

from odoo import api, fields, models, Command
from odoo.addons.base.models.ir_mail_server import MailDeliveryException
from odoo.exceptions import UserError, ValidationError
from odoo.tools import SQL

from .admission import _STATE_TRANSITION_TOKEN, _escape_like, _logger

_PG_INT4_MAX = 2147483647
_NIM_LOCK_CLASSID = 0x43504D42  # 'CPMB' namespace for pg_advisory_xact_lock
_EMAIL_LOCK_CLASSID = 0x43504D45  # 'CPME' namespace for concurrent user-login lock


class CampusAdmissionRegistration(models.Model):
    """NIM generation, student account onboarding, and public portal submission."""

    _inherit = 'campus.admission'

    def action_register(self):
        self._check_pmb_staff(self.env._("register a student"))
        if self.ids:
            self.flush_recordset()
            try:
                self.env.cr.execute(SQL(
                    "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR UPDATE NOWAIT",
                    SQL.identifier(self._table), tuple(sorted(self.ids)),
                ))
            except LockNotAvailable:
                raise UserError(self.env._(
                    "This admission record is currently being processed by another user. Please try again."
                )) from None
            self.invalidate_recordset()
        self._require_state({'accepted'})
        self._check_registration_fee_paid(
            self.env._("Registration fee must be paid before registering a student.")
        )
        unpaid_rereg = self.filtered(
            lambda record: record.reregistration_fee > 0 and not record.reregistration_fee_paid
        )
        if unpaid_rereg:
            raise UserError(self.env._("Re-registration fee must be paid before registering a student."))
        # Serialize concurrent registrations sharing the same applicant email so
        # two officers cannot both pass _find_account_targets() and race on res_users(login).
        emails_to_lock = sorted({
            record.email.strip().lower()
            for record in self
            if record.email and record.email.strip()
        })
        for email_key in emails_to_lock:
            lock_id = zlib.crc32(email_key.encode('utf-8')) & 0x7FFFFFFF
            self.env.cr.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                (_EMAIL_LOCK_CLASSID, lock_id),
            )
        # Pre-validate every record before generating any NIM sequences so a
        # batch failure on record #N never burns NIM numbers for #1..#N-1.
        prevalidated = self._prevalidate_account_creation()
        self._create_account(prevalidated_targets=prevalidated)
        self._write_state('registered')
        self.activity_feedback([
            'campus_pmb.mail_activity_type_create_account',
            'campus_pmb.mail_activity_type_payment_verification',
        ])

    def action_send_portal_invite(self):
        """Prepare a fresh signup token and dispatch the portal password-setup email."""
        self._check_pmb_staff(self.env._("send a portal invitation"))
        self._require_state({'registered'})
        missing = self.filtered(lambda r: not r.user_id)
        if missing:
            raise UserError(self.env._("No portal user is linked to this admission record."))
        non_portal = self.filtered(
            lambda r: not r.user_id.sudo().active or not r.user_id.sudo()._is_portal()
        )
        if non_portal:
            raise UserError(self.env._(
                "Portal invitations can only be sent to active student portal accounts."
            ))
        for record in self:
            record._deliver_portal_signup_invite(record.user_id, raise_on_mail_error=True)

    def _deliver_portal_signup_invite(self, user, raise_on_mail_error=False):
        """Prepare an auth_signup token and send the portal onboarding email."""
        partner = user.partner_id.sudo()
        partner.signup_prepare(signup_type='signup')
        if self.env.context.get('install_mode') or self.env.context.get('import_file'):
            return
        try:
            with self.env.cr.savepoint():
                user.sudo().with_context(create_user=True)._action_reset_password(signup_type='signup')
        except (MailDeliveryException, UserError) as exc:
            if raise_on_mail_error:
                raise
            # Ensure the prepared signup_token stays available even when local
            # or staging environments have no outgoing SMTP server configured.
            partner.signup_prepare(signup_type='signup')
            _logger.warning(
                "Portal signup invitation email could not be delivered to %s (%s); signup token remains active.",
                user.login, exc,
            )

    def _intake_year(self, academic_year):
        """Four-digit intake year taken from an academic year named like '2025/2026'."""
        match = re.search(r'\d{4}', (academic_year.name or '') if academic_year else '')
        if match:
            return match.group(0)
        return fields.Date.context_today(self).strftime('%Y')

    def _generate_nim(self, faculty_id, program_id, academic_year=None):
        """Generate a unique NIM (Student ID Number) based on faculty, program, and year.
        Format: {FACULTY_ABBR}-{PROG_ABBR}-{YY}-{SEQUENCE:04d}
        """
        batch_year = self._intake_year(academic_year)
        year_short = batch_year[-2:]
        faculty_str = (faculty_id.code or '').strip().upper() or 'FA'
        program_str = (program_id.code or '').strip().upper() or 'PR'

        prefix = f"{faculty_str}-{program_str}-{year_short}-"
        seq_code = f"student.nim.{prefix}"

        lock_key = zlib.crc32(seq_code.encode('utf-8')) & 0x7FFFFFFF
        self.env.cr.execute(SQL("SELECT pg_advisory_xact_lock(%s, %s)", _NIM_LOCK_CLASSID, lock_key))
        seq = self.env['ir.sequence'].sudo().search([('code', '=', seq_code)], limit=1)
        if not seq:
            seq = self.env['ir.sequence'].sudo().create({
                'name': f'NIM Sequence {prefix}',
                'code': seq_code,
                'implementation': 'standard',
                'prefix': prefix,
                'padding': 4,
                'company_id': False,
            })

        nim_str = seq.next_by_id()
        return nim_str, batch_year

    def _find_account_targets(self):
        """Resolve existing user/partner collisions for a single admission record."""
        self.ensure_one()
        if self.state not in ('accepted', 'registered'):
            raise UserError(self.env._("Only accepted applicants can have a portal account created."))
        if not self.email:
            raise UserError(self.env._("Email is required to create a Portal account."))
        if self.user_id:
            raise UserError(self.env._("A portal account has already been created."))

        email_clean = self.email.strip().lower()
        email_pattern = _escape_like(email_clean)
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        existing_user = Users.search([('login', '=ilike', email_pattern)], limit=1)
        if existing_user:
            existing_partner = existing_user.partner_id
            if not existing_user.active or not existing_partner.active:
                raise UserError(self.env._(
                    "The email %(email)s belongs to an archived account (%(name)s). "
                    "Please contact an administrator to reactivate or resolve it first."
                ) % {'email': self.email, 'name': existing_partner.display_name})
            if not existing_user._is_portal() or not existing_partner.is_student:
                raise UserError(self.env._(
                    "The email %(email)s already belongs to another account in "
                    "the system (%(name)s), which is not a student portal account. Register "
                    "this applicant with a different email address, or ask an "
                    "administrator to resolve the two accounts first."
                ) % {
                    'email': self.email,
                    'name': existing_partner.display_name,
                })
            if existing_partner.program_id and existing_partner.program_id != self.program_id:
                raise UserError(self.env._(
                    "The email %(email)s already belongs to student %(name)s enrolled in %(program)s. "
                    "Cross-program transfers or new-degree enrollments require administrator reconciliation "
                    "or a distinct student email address."
                ) % {
                    'email': self.email,
                    'name': existing_partner.display_name,
                    'program': existing_partner.program_id.display_name,
                })
            return email_clean, existing_user, existing_partner

        partner = self.env['res.partner'].sudo().with_context(active_test=False).search([
            ('email', '=ilike', email_pattern),
            ('is_student', '=', True),
        ], limit=1)
        if partner:
            if not partner.active:
                raise UserError(self.env._(
                    "The email %(email)s belongs to an archived student profile (%(name)s). "
                    "Please ask an administrator to reactivate or reconcile it first."
                ) % {'email': self.email, 'name': partner.display_name})
            existing_partner_users = partner.with_context(active_test=False).user_ids
            if existing_partner_users:
                raise UserError(self.env._(
                    "A student profile with email %(email)s already has a linked user account "
                    "under a different login. Please ask an administrator to reconcile the accounts."
                ) % {'email': self.email})
            if partner.program_id and partner.program_id != self.program_id:
                raise UserError(self.env._(
                    "The email %(email)s already belongs to student %(name)s enrolled in %(program)s. "
                    "Cross-program transfers require administrator reconciliation."
                ) % {
                    'email': self.email,
                    'name': partner.display_name,
                    'program': partner.program_id.display_name,
                })
        return email_clean, self.env['res.users'], partner

    def _prevalidate_account_creation(self):
        seen_emails = set()
        targets_by_id = {}
        for record in self:
            email_clean, existing_user, partner = record._find_account_targets()
            if email_clean in seen_emails:
                raise UserError(self.env._(
                    "Duplicate email '%s' found in the same registration batch."
                ) % email_clean)
            seen_emails.add(email_clean)
            targets_by_id[record.id] = (email_clean, existing_user, partner)
        return targets_by_id

    def _create_account(self, prevalidated_targets=None):
        for record in self:
            if prevalidated_targets and record.id in prevalidated_targets:
                email_clean, existing_user, partner = prevalidated_targets[record.id]
            else:
                email_clean, existing_user, partner = record._find_account_targets()
            if existing_user:
                record.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({
                    'user_id': existing_user.id,
                    'partner_id': existing_user.partner_id.id,
                })
                update_vals = {'is_student': True}
                if not existing_user.partner_id.program_id:
                    update_vals['program_id'] = record.program_id.id
                if not existing_user.partner_id.nim:
                    nim, batch_year = record._generate_nim(
                        record.faculty_id, record.program_id, record.academic_year_id,
                    )
                    update_vals.update({'nim': nim, 'batch_year': batch_year})
                existing_user.partner_id.sudo().write(update_vals)
                continue

            nim = batch_year = None
            if not partner or not partner.nim:
                nim, batch_year = record._generate_nim(
                    record.faculty_id, record.program_id, record.academic_year_id,
                )

            if partner:
                partner_vals = {'is_student': True}
                if not partner.program_id:
                    partner_vals['program_id'] = record.program_id.id
                if not partner.name:
                    partner_vals['name'] = record.name
                if record.phone:
                    partner_vals['phone'] = record.phone
                if not partner.nim:
                    partner_vals.update({'nim': nim, 'batch_year': batch_year})
                partner.sudo().write(partner_vals)
            else:
                partner = self.env['res.partner'].sudo().create({
                    'name': record.name,
                    'email': email_clean,
                    'phone': record.phone,
                    'is_student': True,
                    'nim': nim,
                    'batch_year': batch_year,
                    'program_id': record.program_id.id,
                    'company_id': self.env.company.id,
                })

            portal_group = self.env.ref('base.group_portal')
            # Create the portal user without a discarded random password and
            # trigger Odoo's standard auth_signup onboarding token + email.
            user = (
                self.env['res.users']
                .sudo()
                .with_context(no_reset_password=True)
                .create({
                    'name': partner.name or record.name,
                    'login': email_clean,
                    'partner_id': partner.id,
                    'group_ids': [Command.set([portal_group.id])],
                    'company_id': self.env.company.id,
                    'company_ids': [Command.set([self.env.company.id])],
                })
            )
            record._deliver_portal_signup_invite(user, raise_on_mail_error=False)
            record.with_context(_pmb_state_token=_STATE_TRANSITION_TOKEN).write({
                'partner_id': partner.id,
                'user_id': user.id,
            })
            _logger.info(
                "Created Portal User and Partner for student NIM: %s (Email: %s)",
                partner.nim or nim,
                record.email,
            )

    _PORTAL_WRITABLE_FIELDS = ('name', 'email', 'phone', 'previous_school', 'admission_path')
    _PORTAL_MAX_LENGTHS = {
        'name': 255,
        'email': 254,
        'phone': 32,
        'previous_school': 255,
    }

    @api.model
    def _parse_optional_int_id(self, value):
        if value in (None, False, ''):
            return False
        if isinstance(value, bool):
            raise ValidationError(self.env._("Invalid faculty or program selection."))
        parsed = int(value)
        if parsed <= 0 or parsed > _PG_INT4_MAX:
            raise ValidationError(self.env._("Invalid faculty or program selection."))
        return parsed

    @api.model
    def _clean_portal_text(self, value, field_label):
        if value is None or value is False:
            return ''
        if not isinstance(value, str):
            raise ValidationError(self.env._("Field '%s' must be a text value.") % field_label)
        if '\x00' in value:
            raise ValidationError(self.env._("Field '%s' contains invalid characters.") % field_label)
        return value.strip()

    @api.model
    def _create_admission_from_portal(self, post_data):
        """Create an admission from the public website form."""
        try:
            faculty_id = self._parse_optional_int_id(post_data.get('faculty_id'))
            program_id = self._parse_optional_int_id(post_data.get('program_id'))
        except (ValueError, TypeError):
            raise ValidationError(self.env._("Invalid faculty or program selection.")) from None

        if not program_id or program_id <= 0:
            raise ValidationError(self.env._("Invalid study programme selection."))

        program = self.env['academic.program'].sudo().search(
            [('id', '=', program_id)], limit=1,
        )
        if not program:
            raise ValidationError(self.env._("Invalid study programme selection."))
        if faculty_id and program.faculty_id.id != faculty_id:
            raise ValidationError(self.env._("Program does not belong to the selected faculty."))
        if not faculty_id:
            faculty_id = program.faculty_id.id
        if faculty_id and not self.env['academic.faculty'].sudo().search_count(
            [('id', '=', faculty_id)],
        ):
            raise ValidationError(self.env._("Invalid faculty selection."))

        active_year = self.env['academic.year'].sudo()._get_current()
        if not active_year:
            raise ValidationError(self.env._("No active academic year found for admission."))

        vals = {}
        for field in self._PORTAL_WRITABLE_FIELDS:
            raw_val = post_data.get(field)
            if raw_val in (None, False, ''):
                continue
            cleaned_val = self._clean_portal_text(raw_val, field)
            if cleaned_val:
                vals[field] = cleaned_val

        if not vals.get('name') or not vals.get('email'):
            raise ValidationError(self.env._("Applicant name and email address are required."))
        vals['email'] = vals['email'].lower()
        for field, max_len in self._PORTAL_MAX_LENGTHS.items():
            if vals.get(field) and len(vals[field]) > max_len:
                raise ValidationError(self.env._(
                    "Field '%(field)s' exceeds the maximum allowed length of %(max)s characters."
                ) % {'field': field, 'max': max_len})
        self._validate_email_value(vals['email'])
        if vals.get('phone'):
            self._validate_phone_value(vals['phone'])

        admission_path = vals.get('admission_path') or 'regular'
        if admission_path not in dict(self._admission_path_selection()):
            raise ValidationError(self.env._("Invalid admission path selection."))
        vals['admission_path'] = admission_path

        duplicate_msg = self.env._(
            "An application with this email address already exists for this "
            "academic year. Please contact the admissions office if you need "
            "to change it."
        )
        if vals.get('email') and self.sudo().search_count([
            ('email', '=ilike', _escape_like(vals['email'])),
            ('academic_year_id', '=', active_year.id),
        ]):
            raise ValidationError(duplicate_msg)

        vals.update({
            'faculty_id': faculty_id,
            'program_id': program_id,
            'academic_year_id': active_year.id,
            'state': 'draft',
        })
        try:
            with self.env.cr.savepoint():
                record = self.sudo().create(vals)
                record.flush_recordset()
                return record
        except IntegrityError as err:
            constraint = getattr(getattr(err, 'diag', None), 'constraint_name', '') or ''
            if getattr(err, 'pgcode', None) == '23505' and 'email_year' in constraint:
                raise ValidationError(duplicate_msg) from None
            raise

    @api.model
    def _get_public_admission_options(self, track_descriptions=None):
        """Build the public admission options payload (faculties, programs, tracks, fee matrix)."""
        faculties = self.env['academic.faculty'].sudo().search([])
        programs = self.env['academic.program'].sudo().search([])
        Fee = self.env['campus.admission.fee'].sudo()
        fee_index = Fee._build_fee_index()
        path_selection = self._admission_path_selection()
        paths = [key for key, _label in path_selection]

        fee_matrix = {}
        for path in paths:
            fee_matrix[path] = {}
            for prog in [None] + list(programs):
                prog_key = str(prog.id) if prog else ''
                fee_matrix[path][prog_key] = {
                    'registration': Fee._lookup_fee_from_index(fee_index, 'registration', path, prog),
                    'reregistration': Fee._lookup_fee_from_index(fee_index, 'reregistration', path, prog),
                }

        faculty_list = [
            {
                'id': str(fac.id),
                'name': fac.name,
                'code': fac.code or '',
                'description': self.env._("Higher education programs offered by %s.") % fac.name,
            }
            for fac in faculties
        ]

        program_list = [
            {
                'id': str(prog.id),
                'name': prog.name,
                'code': prog.code or '',
                'degree': 'S1',
                'facultyId': str(prog.faculty_id.id),
                'tuitionFee': fee_matrix.get('regular', {}).get(str(prog.id), {}).get(
                    'reregistration', 0.0,
                ),
            }
            for prog in programs
        ]

        descriptions = track_descriptions or {}
        base_rereg = fee_matrix.get('regular', {}).get('', {}).get('reregistration', 0.0)
        track_list = []
        for key, label in path_selection:
            track_rereg = fee_matrix.get(key, {}).get('', {}).get('reregistration', 0.0)
            discount_pct = 0
            if base_rereg > 0 and track_rereg < base_rereg:
                discount_pct = max(0, min(100, round(100 * (base_rereg - track_rereg) / base_rereg)))
            track_list.append({
                'id': key,
                'name': label,
                'description': descriptions.get(key, label),
                'registrationFee': fee_matrix.get(key, {}).get('', {}).get('registration', 0.0),
                'discountPercentage': discount_pct,
            })

        return {
            'faculties': faculty_list,
            'studyPrograms': program_list,
            'admissionTracks': track_list,
            'feeMatrix': fee_matrix,
            'defaultReRegistrationFee': base_rereg,
        }
