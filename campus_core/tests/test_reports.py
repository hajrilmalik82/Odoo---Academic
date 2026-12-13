from lxml import html as lxml_html

from odoo import Command
from odoo.tests.common import tagged

from .common import TAG, CampusCommon


@tagged('post_install', '-at_install')
class TestCampusReports(CampusCommon):
    """The three PDFs, and the one definition behind their filenames.

    A blocker in this history was a translation catalogue that had slipped by
    one entry and broke all three Print buttons in production for months. One
    render per report is what would have caught it on the first upgrade.
    """

    def _locked(self):
        krs = self._make_krs()
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        khs = self.env['academic.khs'].search([
            ('student_id', '=', self.student.id),
            ('academic_year_id', '=', self.year.id),
        ], limit=1)
        return krs, khs

    def _render(self, xmlid, records, user=None):
        report_model = self.env['ir.actions.report']
        if user is not None:
            report_model = report_model.with_user(user)
        html, _kind = report_model._render_qweb_html(xmlid, records.ids)
        return html.decode() if isinstance(html, bytes) else html

    def test_all_three_reports_render(self):
        krs, khs = self._locked()
        for xmlid, records in (
            ('campus_core.action_report_krs', krs),
            ('campus_core.action_report_khs', khs),
            ('campus_core.action_report_transcript', khs),
        ):
            with self.subTest(report=xmlid):
                self.assertIn(self.student.name, self._render(xmlid, records))

    def test_all_three_reports_render_for_portal_student(self):
        """Portal students must be able to render their own KRS, KHS, and Transcript."""
        krs, khs = self._locked()
        portal_user = self.env['res.users'].create({
            'name': '%s Portal Report' % TAG,
            'login': 'zz.portal.report.test',
            'partner_id': self.student.id,
            'group_ids': [Command.set([self.env.ref('base.group_portal').id])],
        })
        for xmlid, records in (
            ('campus_core.action_report_krs', krs),
            ('campus_core.action_report_khs', khs),
            ('campus_core.action_report_transcript', khs),
        ):
            with self.subTest(report=xmlid):
                self.assertIn(self.student.name, self._render(xmlid, records, user=portal_user))

    def test_the_shared_header_and_signatures_are_on_the_documents(self):
        """They were written out verbatim in each file and had already drifted."""
        _krs, khs = self._locked()
        for xmlid in ('campus_core.action_report_khs', 'campus_core.action_report_transcript'):
            body = self._render(xmlid, khs)
            self.assertIn('Student ID (NIM)', body)
            self.assertIn('Head of Study Program', body)
            self.assertIn('Dean of Faculty', body)

    def test_the_transcript_prints_the_configured_grade_scale(self):
        """It used to carry nine hard-coded rows, so editing the scale changed
        the letter grades while the printed legend still stated the old bands."""
        _krs, khs = self._locked()
        body = self._render('campus_core.action_report_transcript', khs)
        for band in self.env['academic.grade.scale']._get_scale_rows():
            self.assertIn(band['range'], body)

    def test_a_real_zero_is_printed_as_zero_not_as_a_dash(self):
        """0.0 is falsy, so the score column printed "-" while the letter column
        on the same row printed E - the row contradicted itself."""
        _krs, khs = self._locked()
        khs.line_ids[0].write({'numeric_grade': 0.0, 'is_graded': True})
        body = self._render('campus_core.action_report_khs', khs)
        doc = lxml_html.fromstring(body)
        tbody_cells = [cell.text_content().strip() for cell in doc.xpath('//tbody//td')]
        self.assertIn('0.0', tbody_cells)

    def test_each_report_downloads_under_its_own_name(self):
        """One definition drives the backend Print button and the portal
        download; the transcript used to arrive called "KHS - ..."."""
        krs, khs = self._locked()
        self.assertTrue(krs._get_report_base_filename().startswith('KRS - '))
        khs_name = khs._get_report_base_filename()
        transcript_name = khs.with_context(
            campus_transcript_filename=True,
        )._get_report_base_filename()
        self.assertNotEqual(khs_name, transcript_name)
        self.assertIn(self.student.name, transcript_name)


@tagged('post_install', '-at_install')
class TestTranslatedLabels(CampusCommon):
    """Selection labels that reach a printed document must be translated.

    A display name built from the raw `.selection` attribute returns the list as
    written in the source, so an Indonesian reader saw "(Odd)" on every row of
    an official transcript. _description_selection resolves the catalogue.
    """

    def _label(self, record, field_name):
        """What the catalogue says this selection value is called, right now."""
        field = record._fields[field_name]
        return dict(field._description_selection(record.env))[record[field_name]]

    def test_the_academic_year_term_uses_the_catalogue(self):
        """Asserts the mechanism, not a particular Indonesian word: whatever
        the catalogue says for the reader's language, display_name must use it.
        Pinning the word itself would make the test fail on a database whose
        translations are merely out of date, which is a different problem."""
        year = self.year.with_context(lang='id_ID')
        self.assertIn(self._label(year, 'term_type'), year.display_name)

    def test_the_schedule_day_uses_the_catalogue(self):
        schedule = self.schedule.with_context(lang='id_ID')
        self.assertIn(self._label(schedule, 'day_of_week'), schedule.display_name)

    def test_class_name_stays_canonical_while_display_name_follows_viewer_language(self):
        """Stored academic.class.name stays in canonical en_US even when created in id_ID."""
        cls_id = self.env['academic.class'].with_context(lang='id_ID').create({
            'subject_id': self.subject_b.id,
            'academic_year_id': self.year.id,
            'start_date': self.klass.start_date,
        })
        en_term = self._label(self.year.with_context(lang='en_US'), 'term_type')
        id_term = self._label(self.year.with_context(lang='id_ID'), 'term_type')
        self.assertIn(en_term, cls_id.name)
        self.assertIn(id_term, cls_id.with_context(lang='id_ID').display_name)
        self.assertIn(en_term, cls_id.with_context(lang='en_US').display_name)

    def test_the_label_differs_from_the_source_when_a_translation_exists(self):
        """The guard against the mechanism quietly doing nothing: if the two
        languages produce the same label, either nothing is translated or
        display_name is reading the source list again."""
        indonesian = self._label(self.year.with_context(lang='id_ID'), 'term_type')
        english = self._label(self.year.with_context(lang='en_US'), 'term_type')
        if indonesian == english:
            self.skipTest("term_type is not translated on this database")
        self.assertIn(indonesian, self.year.with_context(lang='id_ID').display_name)
        self.assertNotIn(english, self.year.with_context(lang='id_ID').display_name)

    def test_no_display_name_reads_the_raw_selection(self):
        """The mistake is cheap to repeat, so it is pinned by shape as well.

        `self._fields['x'].selection` is the source list; only
        `_description_selection(env)` goes through the catalogue.
        """
        import inspect
        from odoo.addons.campus_core.models import academic_subject, academic_class_schedule
        for module in (academic_subject, academic_class_schedule):
            source = inspect.getsource(module)
            for line in source.splitlines():
                if '_fields[' in line and '.selection' in line and not line.strip().startswith('#'):
                    self.fail("raw .selection read in %s: %s" % (module.__name__, line.strip()))
