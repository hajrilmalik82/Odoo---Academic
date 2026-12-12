import logging

from psycopg2 import IntegrityError

from odoo import http, _
from odoo.addons.campus_core.portal_utils import (
    ensure_active_student,
    get_own_record,
    is_valid_pg_int4_id,
    normalize_report_params,
    pop_flash_error,
    redirect_with_error as _redirect_with_error,
    report_errors_to as _shared_report_errors_to,
)
from odoo.addons.portal.controllers.portal import CustomerPortal, pager as portal_pager
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools import SQL

_logger = logging.getLogger(__name__)


def report_errors_to(url_for):
    return _shared_report_errors_to(url_for, logger=_logger)


def _krs_page(krs_id, *_args, **_kwargs):
    return '/my/krs/%s' % krs_id


# Module-level, NOT an override of CustomerPortal._items_per_page. That
# attribute is shared by every module that subclasses CustomerPortal - sale,
# account, project - and Odoo merges all of them into one class at runtime, so
# setting it here silently re-paginated every other module's portal lists to 20.
_CAMPUS_ITEMS_PER_PAGE = 20


class CampusPortal(CustomerPortal):

    def _editable_states(self):
        """The states a student may still change, read from the model."""
        return request.env['academic.krs']._EDITABLE_STATES

    def _is_krs_period_open(self, krs):
        """Return whether ``krs.academic_year_id`` currently has an open KRS window."""
        year = krs.academic_year_id
        today = year._campus_today()
        return bool(
            year.active
            and year.krs_start_date
            and year.krs_end_date
            and year.krs_start_date <= today <= year.krs_end_date
        )

    def _ensure_krs_period_open(self, krs):
        """Ensure the academic year's KRS registration window covers today."""
        year = krs.academic_year_id
        if not year.active or not year.krs_start_date or not year.krs_end_date:
            raise UserError(_("Academic year KRS period is not configured."))
        today = year._campus_today()
        if not (year.krs_start_date <= today <= year.krs_end_date):
            raise UserError(_("Current date is outside the allowed KRS period."))

    def _get_own_krs(self, krs_id):
        """Return the KRS if it belongs to the logged-in student, else empty."""
        return get_own_record('academic.krs', krs_id)

    def _get_own_khs(self, khs_id):
        """Return the KHS if it belongs to the logged-in student, else empty."""
        return get_own_record('academic.khs', khs_id)

    def _offerable_schedule_domain(self, krs):
        """The classes this study plan may actually take, matching AcademicKrs._check_subjects_valid."""
        domain = [('class_id.academic_year_id', '=', krs.academic_year_id.id)]
        if krs.academic_year_id.term_type in ('odd', 'even'):
            domain.append(('class_id.subject_id.term_type', 'in', ('both', krs.academic_year_id.term_type)))
        effective_program = krs.student_id.program_id or krs.program_id
        if effective_program:
            domain += [
                '|',
                ('class_id.subject_id.program_id', '=', False),
                ('class_id.subject_id.program_id', '=', effective_program.id),
            ]
        else:
            domain.append(('class_id.subject_id.program_id', '=', False))
        return domain

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        partner = request.env.user.partner_id

        if 'krs_count' in counters:
            values['krs_count'] = request.env['academic.krs'].sudo().search_count([
                ('student_id', '=', partner.id)
            ])
        if 'khs_count' in counters:
            values['khs_count'] = request.env['academic.khs'].sudo().search_count([
                ('student_id', '=', partner.id)
            ])
        if not counters:
            values['campus_show_krs_onboarding'] = bool(
                partner.is_student
                and partner.student_status == 'active'
                and not request.env['academic.krs'].sudo().search_count([
                    ('student_id', '=', partner.id)
                ])
            )
        return values

    @http.route(['/my/krs', '/my/krs/page/<int:page>'], type='http', auth="user", website=True, readonly=True)
    def portal_my_krs(self, page=1, **kw):
        partner = request.env.user.partner_id
        domain = [('student_id', '=', partner.id)]
        error = pop_flash_error()

        KrsObj = request.env['academic.krs'].sudo()
        total = KrsObj.search_count(domain)
        pager = portal_pager(
            url='/my/krs',
            total=total,
            page=page,
            step=_CAMPUS_ITEMS_PER_PAGE,
        )
        krs_records = KrsObj.search(
            domain,
            order='academic_year_id asc, id desc',
            limit=_CAMPUS_ITEMS_PER_PAGE,
            offset=pager['offset'],
        ) if total else KrsObj.browse()

        is_student = bool(partner.is_student)
        can_register_krs = bool(
            is_student
            and partner.student_status == 'active'
            and request.env['academic.year'].sudo()._get_krs_period_open()
        )
        values = self._prepare_portal_layout_values()
        values.update({
            'krs_records': krs_records,
            'pager': pager,
            'page_name': 'krs',
            'default_url': '/my/krs',
            'is_student': is_student,
            'can_register_krs': can_register_krs,
            'error': error,
        })
        return request.render("campus_portal.portal_my_krs", values)

    @http.route(['/my/krs/register'], type='http', auth="user", website=True, methods=['POST'])
    @report_errors_to(lambda *args, **kwargs: '/my/krs')
    def portal_my_krs_register(self, **kw):
        partner = request.env.user.partner_id
        ensure_active_student(partner, _("Only active students can fill in a KRS."))

        active_year = request.env['academic.year'].sudo()._get_krs_period_open()
        if not active_year:
            return _redirect_with_error('/my/krs', _(
                "The KRS registration period is closed, or no academic year has "
                "been configured."
            ))

        Krs = request.env['academic.krs'].sudo()
        existing_krs = Krs.search([
            ('student_id', '=', partner.id),
            ('academic_year_id', '=', active_year.id),
        ], limit=1)
        if existing_krs:
            return request.redirect('/my/krs/%s' % existing_krs.id)

        try:
            with request.env.cr.savepoint():
                new_krs = Krs.create({
                    'student_id': partner.id,
                    'academic_year_id': active_year.id,
                })
        except IntegrityError as err:
            if getattr(err, 'pgcode', None) != '23505':
                raise
            existing_krs = Krs.search([
                ('student_id', '=', partner.id),
                ('academic_year_id', '=', active_year.id),
            ], limit=1)
            if existing_krs:
                return request.redirect('/my/krs/%s' % existing_krs.id)
            raise
        return request.redirect('/my/krs/%s' % new_krs.id)

    @http.route(['/my/krs/<int:krs_id>'], type='http', auth="user", website=True, readonly=True)
    def portal_my_krs_detail(self, krs_id, **kw):
        krs = self._get_own_krs(krs_id)
        if not krs:
            return _redirect_with_error('/my/krs', _("That KRS is not available."))

        error = pop_flash_error()
        is_editable = bool(
            krs.state in self._editable_states()
            and krs.student_id.is_student
            and krs.student_id.student_status == 'active'
            and self._is_krs_period_open(krs)
        )
        Schedule = request.env['academic.class.schedule'].sudo()
        if is_editable:
            available_schedules = Schedule.search(
                self._offerable_schedule_domain(krs), order='class_id, class_code, id',
            )
            enrolled_counts = available_schedules._enrolled_counts()
        else:
            available_schedules = Schedule.browse()
            enrolled_counts = {}

        taken_schedule_ids = set(krs.line_ids.schedule_id.ids)
        scheduled_subject_ids = set(krs.line_ids.filtered('schedule_id').subject_id.ids)
        unscheduled_subject_ids = set(
            krs.line_ids.filtered(lambda line: not line.schedule_id).subject_id.ids
        )
        try:
            max_credits = krs._get_max_credits_allowed()
        except ValidationError as err:
            _logger.warning("Could not compute max_credits for KRS %s: %s", krs.id, err)
            max_credits = 0
        values = self._prepare_portal_layout_values()
        values.update({
            'krs': krs,
            'is_editable': is_editable,
            'available_schedules': available_schedules,
            'enrolled_counts': enrolled_counts,
            'taken_schedule_ids': taken_schedule_ids,
            'scheduled_subject_ids': scheduled_subject_ids,
            'unscheduled_subject_ids': unscheduled_subject_ids,
            'max_credits': max_credits,
            'page_name': 'krs_detail',
            'error': error,
        })
        return request.render("campus_portal.portal_krs_detail", values)

    @http.route(['/my/krs/<int:krs_id>/report'], type='http', auth="user", website=True)
    def portal_my_krs_report(self, krs_id, report_type='pdf', download=False, **kw):
        krs = self._get_own_krs(krs_id)
        if not krs:
            return _redirect_with_error('/my/krs', _("That KRS is not available."))
        report_type, download = normalize_report_params(report_type, download)
        return self._show_report(
            model=krs,
            report_type=report_type,
            report_ref='campus_core.action_report_krs',
            download=download,
        )

    @http.route(['/my/krs/<int:krs_id>/add_line'], type='http', auth="user", website=True, methods=['POST'])
    @report_errors_to(_krs_page)
    def portal_my_krs_add_line(self, krs_id, **post):
        krs = self._get_own_krs(krs_id)
        if not krs:
            return _redirect_with_error('/my/krs', _("That KRS is not available."))

        ensure_active_student(request.env.user.partner_id, _("Only active students can modify a KRS."))
        if krs.state not in self._editable_states():
            raise UserError(_("You can only add subjects while the KRS is in Draft or Needs Revision."))
        self._ensure_krs_period_open(krs)

        try:
            schedule_id = int(post.get('schedule_id') or 0)
        except (TypeError, ValueError):
            schedule_id = 0
        Schedule = request.env['academic.class.schedule'].sudo()
        schedule = Schedule.browse(schedule_id).exists() if is_valid_pg_int4_id(schedule_id) else Schedule.browse()
        if not schedule:
            raise UserError(_("Please choose a valid schedule."))
        if not Schedule.search_count(
            self._offerable_schedule_domain(krs) + [('id', '=', schedule.id)]
        ):
            raise UserError(_(
                "That class is not offered for your study programme in this "
                "academic year."
            ))

        # Lock the student's KRS row before locking the schedule so concurrent
        # add_line requests from the same student are serialized before reading
        # krs.line_ids for duplicate-subject and time-overlap checks.
        request.env.cr.execute(
            SQL("SELECT id FROM %s WHERE id = %s FOR UPDATE", SQL.identifier(krs._table), krs.id)
        )
        krs.invalidate_recordset(['state', 'line_ids'])
        if krs.state not in self._editable_states():
            raise UserError(_("You can only add subjects while the KRS is in Draft or Needs Revision."))

        subject = schedule.class_id.subject_id
        existing_subject_lines = krs.line_ids.filtered(lambda line: line.subject_id == subject)
        if existing_subject_lines.filtered('schedule_id'):
            raise UserError(_(
                "Subject '%s' is already in your KRS. Remove the existing section first if you want to switch classes."
            ) % subject.name)
        unscheduled_line = existing_subject_lines[:1]

        schedule._lock_for_enrolment()
        capacity = schedule.room_capacity
        taken = schedule._enrolled_count(exclude_krs=krs)
        if capacity <= 0 or taken >= capacity:
            raise UserError(_(
                "Class '%(name)s' is full (%(taken)s / %(capacity)s seats taken)."
            ) % {'name': schedule.display_name, 'taken': taken, 'capacity': capacity})

        for line in krs.line_ids:
            if line == unscheduled_line or not line.schedule_id:
                continue
            existing_sched = line.schedule_id
            if existing_sched._overlaps_with(schedule):
                raise UserError(_(
                    "Schedule overlap detected between %(first)s and %(second)s."
                ) % {'first': schedule.display_name, 'second': existing_sched.display_name})

        if unscheduled_line:
            unscheduled_line.write({'schedule_id': schedule.id})
        else:
            request.env['academic.krs.line'].sudo().create({
                'krs_id': krs.id,
                'schedule_id': schedule.id,
            })
        return request.redirect('/my/krs/%s' % krs_id)

    @http.route(['/my/krs/<int:krs_id>/delete_line/<int:line_id>'], type='http', auth="user", website=True, methods=['POST'])
    @report_errors_to(_krs_page)
    def portal_my_krs_delete_line(self, krs_id, line_id, **kw):
        krs = self._get_own_krs(krs_id)
        if not krs:
            return _redirect_with_error('/my/krs', _("That KRS is not available."))

        ensure_active_student(request.env.user.partner_id, _("Only active students can modify a KRS."))
        if krs.state not in self._editable_states():
            raise UserError(_("You can only remove subjects while the KRS is in Draft or Needs Revision."))
        self._ensure_krs_period_open(krs)
        KrsLine = request.env['academic.krs.line'].sudo()
        line = KrsLine.browse(line_id).exists() if is_valid_pg_int4_id(line_id) else KrsLine.browse()
        if not line or line.krs_id != krs:
            raise UserError(_("That subject is not part of this KRS."))
        line.unlink()
        return request.redirect('/my/krs/%s' % krs_id)

    @http.route(['/my/krs/<int:krs_id>/submit'], type='http', auth="user", website=True, methods=['POST'])
    @report_errors_to(_krs_page)
    def portal_my_krs_submit(self, krs_id, **post):
        krs = self._get_own_krs(krs_id)
        if not krs:
            return _redirect_with_error('/my/krs', _("That KRS is not available."))

        ensure_active_student(request.env.user.partner_id, _("Only active students can modify a KRS."))
        if krs.state not in self._editable_states():
            raise UserError(_("Only a KRS in Draft or Needs Revision can be submitted."))
        self._ensure_krs_period_open(krs)
        krs.action_submit()
        return request.redirect('/my/krs/%s' % krs_id)

    @http.route(['/my/khs', '/my/khs/page/<int:page>'], type='http', auth="user", website=True, readonly=True)
    def portal_my_khs(self, page=1, **kw):
        partner = request.env.user.partner_id
        domain = [('student_id', '=', partner.id)]
        error = pop_flash_error()

        KhsObj = request.env['academic.khs'].sudo()
        total = KhsObj.search_count(domain)
        pager = portal_pager(
            url='/my/khs',
            total=total,
            page=page,
            step=_CAMPUS_ITEMS_PER_PAGE,
        )
        if total:
            khs_records = KhsObj.search(
                domain,
                order='academic_year_id asc, id desc',
                limit=_CAMPUS_ITEMS_PER_PAGE,
                offset=pager['offset'],
            )
            latest_khs = (
                khs_records[:1]
                if pager['offset'] == 0
                else KhsObj.search(domain, order='academic_year_id asc, id desc', limit=1)
            )
        else:
            khs_records = KhsObj.browse()
            latest_khs = KhsObj.browse()

        values = self._prepare_portal_layout_values()
        values.update({
            'khs_records': khs_records,
            'transcript_khs': latest_khs,
            'pager': pager,
            'page_name': 'khs',
            'default_url': '/my/khs',
            'error': error,
        })
        return request.render("campus_portal.portal_my_khs", values)

    @http.route(['/my/khs/<int:khs_id>/report'], type='http', auth="user", website=True)
    def portal_my_khs_report(self, khs_id, report_type='pdf', download=False, **kw):
        khs = self._get_own_khs(khs_id)
        if not khs:
            return _redirect_with_error('/my/khs', _("That KHS is not available."))
        report_type, download = normalize_report_params(report_type, download)
        return self._show_report(
            model=khs,
            report_type=report_type,
            report_ref='campus_core.action_report_khs',
            download=download,
        )

    @http.route(['/my/khs/<int:khs_id>/transcript'], type='http', auth="user", website=True)
    def portal_my_khs_transcript(self, khs_id, report_type='pdf', download=False, **kw):
        khs = self._get_own_khs(khs_id)
        if not khs:
            return _redirect_with_error('/my/khs', _("That KHS is not available."))
        report_type, download = normalize_report_params(report_type, download)
        return self._show_report(
            model=khs.with_context(campus_transcript_filename=True),
            report_type=report_type,
            report_ref='campus_core.action_report_transcript',
            download=download,
        )
