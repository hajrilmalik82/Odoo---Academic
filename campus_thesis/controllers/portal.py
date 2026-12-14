import base64
import io
import logging
import math
import ntpath
import os
import re
import zipfile

from odoo import http
from odoo.addons.campus_core.portal_utils import (
    ensure_active_student,
    get_own_record,
    is_valid_pg_int4_id,
    normalize_report_params,
    pop_flash_messages,
    redirect_with_error as _redirect_with_error,
    redirect_with_success as _redirect_with_success,
    report_errors_to as _shared_report_errors_to,
)
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)

_logger = logging.getLogger(__name__)

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB safety cap
_MAX_FILENAME_LEN = 180
_MAX_TITLE_LEN = 300
_MAX_MILESTONE_LEN = 255
_MAX_TEXT_LEN = 10000
_MAX_PROGRESS_LOGS = 100
_ALLOWED_UPLOAD_EXTENSIONS = {'.pdf', '.doc', '.docx', '.jpg', '.jpeg', '.png'}
_DANGEROUS_UPLOAD_PREFIXES = (
    b'<!doctype html',
    b'<html',
    b'<script',
    b'<svg',
    b'<?php',
)


def report_errors_to(url_for):
    return _shared_report_errors_to(
        url_for,
        logger=_logger,
        integrity_message=_lt("This thesis action could not be saved because of a conflicting record."),
    )


def _thesis_page(thesis_id, *_args, **_kwargs):
    return '/my/thesis/%s' % thesis_id


class CampusThesisPortal(CustomerPortal):

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        partner = request.env.user.partner_id
        if 'thesis_count' in counters:
            values['thesis_count'] = request.env['campus.thesis'].sudo().search_count([
                ('student_id', '=', partner.id),
            ])
        if not counters:
            values['campus_show_thesis_onboarding'] = bool(
                partner.is_student
                and partner.student_status == 'active'
                and not request.env['campus.thesis'].sudo().search_count([
                    ('student_id', '=', partner.id),
                ])
            )
        return values

    def _get_own_thesis(self, thesis_id):
        """Return the thesis if owned by the logged-in student, else empty."""
        return get_own_record('campus.thesis', thesis_id)

    def _get_available_lecturers(self, program):
        Lecturer = request.env['hr.employee'].sudo()
        if program:
            primary_lecturers = Lecturer.search(
                [('academic_role', '=', 'lecturer'), ('active', '=', True), ('program_id', '=', program.id)],
                order='name',
            )
        else:
            primary_lecturers = Lecturer.browse()
        co_lecturers = Lecturer.search(
            [('academic_role', '=', 'lecturer'), ('active', '=', True)], order='name',
        )
        return primary_lecturers, co_lecturers

    def _parse_supervisor_ids(self, post):
        """Parse primary and optional co-supervisor IDs from a portal form."""
        try:
            supervisor_id = int(post.get('supervisor_id') or 0)
            co_supervisor_id = int(post.get('co_supervisor_id') or 0) or False
        except (TypeError, ValueError):
            raise ValidationError(request.env._("Please select a valid thesis supervisor.")) from None
        if not supervisor_id or not is_valid_pg_int4_id(supervisor_id):
            raise ValidationError(request.env._("Primary thesis supervisor is required."))
        if co_supervisor_id and not is_valid_pg_int4_id(co_supervisor_id):
            raise ValidationError(request.env._("Please select a valid thesis supervisor."))
        Employee = request.env['hr.employee'].sudo()
        if not Employee.browse(supervisor_id).exists():
            raise ValidationError(request.env._("Please select a valid thesis supervisor."))
        if co_supervisor_id and not Employee.browse(co_supervisor_id).exists():
            raise ValidationError(request.env._("Please select a valid thesis supervisor."))
        return supervisor_id, co_supervisor_id

    def _validate_upload_signature(self, raw, ext):
        head = raw[:512].lstrip().lower()
        if head.startswith(_DANGEROUS_UPLOAD_PREFIXES) or raw.startswith(b'MZ'):
            raise ValidationError(request.env._("Executable or active script content is not allowed."))
        if ext == '.pdf':
            # Require PDF magic header at the start (after optional BOM/whitespace)
            # to reject HTML/JS polyglot payloads containing %PDF- later in bytes.
            signature_ok = raw[:64].lstrip(b'\xef\xbb\xbf \t\r\n').startswith(b'%PDF-')
        elif ext == '.png':
            signature_ok = raw.startswith(b'\x89PNG\r\n\x1a\n')
        elif ext in ('.jpg', '.jpeg'):
            signature_ok = raw.startswith(b'\xff\xd8\xff')
        elif ext == '.docx':
            signature_ok = False
            if raw.startswith(b'PK\x03\x04'):
                try:
                    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                        names = set(archive.namelist())
                    signature_ok = '[Content_Types].xml' in names and 'word/document.xml' in names
                except zipfile.BadZipFile:
                    signature_ok = False
        elif ext == '.doc':
            signature_ok = (
                raw.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1')
                and (
                    b'WordDocument' in raw
                    or b'W\x00o\x00r\x00d\x00D\x00o\x00c\x00u\x00m\x00e\x00n\x00t' in raw
                )
            )
        else:
            signature_ok = False
        if not signature_ok:
            raise ValidationError(request.env._(
                "Uploaded file content does not match its '%s' extension."
            ) % ext)

    def _parse_uploaded_file(self, field_name='attachment'):
        upload = request.httprequest.files.get(field_name)
        if not upload or not upload.filename:
            return None, None
        filename = os.path.basename(ntpath.basename(upload.filename)).strip()
        filename = re.sub(r'[\x00-\x1f\x7f]', '', filename)
        stem, ext = os.path.splitext(filename)
        ext = ext.lower()
        if not stem or ext not in _ALLOWED_UPLOAD_EXTENSIONS:
            raise ValidationError(request.env._(
                "Unsupported file format '%(ext)s'. Allowed formats: PDF, DOC, DOCX, JPG, PNG."
            ) % {'ext': ext or filename or '-'})
        if len(filename) > _MAX_FILENAME_LEN:
            filename = stem[: _MAX_FILENAME_LEN - len(ext)] + ext
        raw = upload.read(_MAX_UPLOAD_BYTES + 1)
        if len(raw) > _MAX_UPLOAD_BYTES:
            raise UserError(request.env._("Uploaded file must not exceed 10 MB."))
        if not raw:
            raise UserError(request.env._("Uploaded file is empty."))
        self._validate_upload_signature(raw, ext)
        return base64.b64encode(raw), filename

    @http.route(['/my/thesis'], type='http', auth='user', website=True, readonly=True)
    def portal_my_thesis(self, **kw):
        partner = request.env.user.partner_id
        flash = pop_flash_messages()
        theses = request.env['campus.thesis'].sudo().search(
            [('student_id', '=', partner.id)],
            order='create_date desc, id desc',
        )
        has_active_thesis = bool(theses.filtered(
            lambda t: t.state != 'cancelled' and (not partner.program_id or t.program_id == partner.program_id)
        ))
        is_active_student = bool(partner.is_student and partner.student_status == 'active')
        research_method_passed = partner.sudo()._has_passed_research_method() if partner.is_student else False
        thesis_course_enrolled = partner.sudo()._has_enrolled_thesis_subject() if partner.is_student else False
        if is_active_student and research_method_passed and not has_active_thesis:
            primary_lecturers, co_lecturers = self._get_available_lecturers(partner.program_id)
        else:
            empty_emp = request.env['hr.employee'].sudo().browse()
            primary_lecturers = empty_emp
            co_lecturers = empty_emp

        values = self._prepare_portal_layout_values()
        values.update({
            'theses': theses,
            'has_active_thesis': has_active_thesis,
            'is_active_student': is_active_student,
            'research_method_passed': research_method_passed,
            'thesis_course_enrolled': thesis_course_enrolled,
            'primary_lecturers': primary_lecturers,
            'co_lecturers': co_lecturers,
            'page_name': 'thesis',
            'error': flash['error'],
            'success': flash['success'],
        })
        return request.render('campus_thesis.portal_my_thesis', values)

    @http.route(['/my/thesis/create'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(lambda *args, **kwargs: '/my/thesis')
    def portal_my_thesis_create(self, **post):
        partner = request.env.user.partner_id
        ensure_active_student(partner, request.env._("Only active students can register a thesis."))

        title = (post.get('title') or '').strip()
        research_topic = (post.get('research_topic') or '').strip()
        if not title:
            raise ValidationError(request.env._("Thesis title is required."))
        if len(title) > _MAX_TITLE_LEN or len(research_topic) > _MAX_TEXT_LEN:
            raise ValidationError(request.env._("Thesis title or research topic exceeds the maximum allowed length."))

        supervisor_id, co_supervisor_id = self._parse_supervisor_ids(post)

        current_year = request.env['academic.year'].sudo()._get_current()
        if not current_year:
            raise UserError(request.env._("No active academic year is configured."))

        thesis = request.env['campus.thesis'].sudo().create({
            'student_id': partner.id,
            'academic_year_id': current_year.id,
            'title': title,
            'research_topic': research_topic,
            'supervisor_id': supervisor_id,
            'co_supervisor_id': co_supervisor_id,
        })
        return _redirect_with_success('/my/thesis/%s' % thesis.id, request.env._("Thesis draft created."))

    @http.route(['/my/thesis/<int:thesis_id>'], type='http', auth='user', website=True, readonly=True)
    def portal_my_thesis_detail(self, thesis_id, **kw):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))

        flash = pop_flash_messages()
        partner = request.env.user.partner_id
        if thesis.state == 'draft':
            primary_lecturers, co_lecturers = self._get_available_lecturers(thesis.program_id)
        else:
            empty_emp = request.env['hr.employee'].sudo().browse()
            primary_lecturers = empty_emp
            co_lecturers = empty_emp
        thesis_course_enrolled = (
            partner.sudo()._has_enrolled_thesis_subject()
            if thesis.state == 'proposal_approved'
            else False
        )
        has_campus_portal = 'campus_portal' in request.env['ir.module.module']._installed()
        values = self._prepare_portal_layout_values()
        values.update({
            'thesis': thesis,
            'has_campus_portal': has_campus_portal,
            'primary_lecturers': primary_lecturers,
            'co_lecturers': co_lecturers,
            'thesis_course_enrolled': thesis_course_enrolled,
            'page_name': 'thesis_detail',
            'error': flash['error'],
            'success': flash['success'],
        })
        return request.render('campus_thesis.portal_thesis_detail', values)

    @http.route(['/my/thesis/<int:thesis_id>/update'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_update(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))

        if thesis.state not in ('draft', 'supervisor_rejected', 'proposal'):
            raise UserError(request.env._("Thesis details can no longer be modified in the current status."))

        title = (post.get('title') or '').strip()
        research_topic = (post.get('research_topic') or '').strip()
        if not title:
            raise ValidationError(request.env._("Thesis title cannot be empty."))
        if len(title) > _MAX_TITLE_LEN or len(research_topic) > _MAX_TEXT_LEN:
            raise ValidationError(request.env._("Thesis title or research topic exceeds the maximum allowed length."))

        vals = {
            'title': title,
            'research_topic': research_topic,
        }
        if thesis.state in ('draft', 'supervisor_rejected'):
            supervisor_id, co_supervisor_id = self._parse_supervisor_ids(post)
            vals.update({
                'supervisor_id': supervisor_id,
                'co_supervisor_id': co_supervisor_id,
            })

        thesis.write(vals)
        return _redirect_with_success('/my/thesis/%s' % thesis.id, request.env._("Thesis details updated."))

    @http.route(['/my/thesis/<int:thesis_id>/submit'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_submit(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        thesis.action_submit_supervisor()
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Supervision request submitted to your supervisor(s)."),
        )

    @http.route(['/my/thesis/<int:thesis_id>/reset_draft'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_reset_draft(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        if thesis.state != 'supervisor_rejected':
            raise UserError(request.env._(
                "Only rejected supervision requests can be returned to Draft from the student portal."
            ))
        thesis.action_reset_to_draft()
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Thesis returned to Draft. You may now update your supervisor and resubmit."),
        )

    @http.route(['/my/thesis/<int:thesis_id>/add_progress'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_add_progress(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        if thesis.state not in ('proposal', 'thesis'):
            raise UserError(request.env._("Progress logs can only be added during Proposal or Thesis stages."))
        progress_count = request.env['campus.thesis.progress'].sudo().search_count([
            ('thesis_id', '=', thesis.id),
        ])
        if progress_count >= _MAX_PROGRESS_LOGS:
            raise UserError(request.env._(
                "Maximum number of progress logs (%s) reached for this thesis.",
                _MAX_PROGRESS_LOGS,
            ))

        milestone = (post.get('milestone') or '').strip()
        description = (post.get('description') or '').strip()
        if not milestone or not description:
            raise ValidationError(request.env._("Milestone and progress notes are required."))
        if len(milestone) > _MAX_MILESTONE_LEN or len(description) > _MAX_TEXT_LEN:
            raise ValidationError(request.env._("Milestone or progress notes exceed the maximum allowed length."))

        try:
            progress_percent = float(post.get('progress_percent') or 0.0)
        except (TypeError, ValueError):
            raise ValidationError(request.env._("Progress percentage must be a valid number.")) from None
        if not math.isfinite(progress_percent) or progress_percent < 0.0 or progress_percent > 100.0:
            raise ValidationError(request.env._("Progress percentage must be between 0 and 100."))

        attachment_data, filename = self._parse_uploaded_file('attachment')
        vals = {
            'thesis_id': thesis.id,
            'stage': thesis.state,
            'milestone': milestone,
            'description': description,
            'progress_percent': progress_percent,
            'state': 'submitted',
        }
        if attachment_data:
            vals['attachment'] = attachment_data
            vals['attachment_filename'] = filename

        request.env['campus.thesis.progress'].sudo().create(vals)
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Guidance progress log submitted for supervisor review."),
        )

    @http.route(['/my/thesis/<int:thesis_id>/start_thesis'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_start_thesis(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        thesis.action_start_thesis()
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Thesis course enrollment verified. Welcome to the Thesis Stage!"),
        )

    @http.route(
        ['/my/thesis/<int:thesis_id>/upload_document/<int:doc_id>'],
        type='http', auth='user', website=True, methods=['POST'],
    )
    @report_errors_to(_thesis_page)
    def portal_my_thesis_upload_document(self, thesis_id, doc_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        if thesis.state != 'yudisium_docs':
            raise UserError(request.env._("Yudisium documents can only be uploaded during Yudisium Filing."))

        Doc = request.env['campus.thesis.document'].sudo()
        doc = Doc.browse(doc_id).exists() if is_valid_pg_int4_id(doc_id) else Doc.browse()
        if not doc or doc.thesis_id != thesis:
            raise UserError(request.env._("That document line does not belong to your thesis."))

        attachment_data, filename = self._parse_uploaded_file('attachment')
        if not attachment_data:
            raise UserError(request.env._("Please choose a file to upload."))

        doc.write({
            'attachment': attachment_data,
            'attachment_filename': filename,
            'submitted_by_student': True,
            'received': False,
        })
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Document '%s' uploaded and awaiting academic staff verification.") % (filename,),
        )

    @http.route(['/my/thesis/<int:thesis_id>/submit_yudisium'], type='http', auth='user', website=True, methods=['POST'])
    @report_errors_to(_thesis_page)
    def portal_my_thesis_submit_yudisium(self, thesis_id, **post):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        ensure_active_student(request.env.user.partner_id, request.env._("Only active students can modify thesis records."))
        thesis.action_submit_yudisium()
        return _redirect_with_success(
            '/my/thesis/%s' % thesis.id,
            request.env._("Yudisium submitted for sequential approval (Supervisor -> Advisor -> Dean)."),
        )

    @http.route(['/my/thesis/<int:thesis_id>/report'], type='http', auth='user', website=True, readonly=True)
    def portal_my_thesis_report(self, thesis_id, report_type='pdf', download=False, **kw):
        thesis = self._get_own_thesis(thesis_id)
        if not thesis:
            return _redirect_with_error('/my/thesis', request.env._("That thesis record is not available."))
        report_type, download = normalize_report_params(report_type, download)
        return self._show_report(
            model=thesis,
            report_type=report_type,
            report_ref='campus_thesis.action_report_thesis',
            download=download,
        )
