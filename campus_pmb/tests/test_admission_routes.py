import json

from odoo.tests.common import tagged

from odoo.addons.campus_core.tests.common import TAG, CampusHttpCommon


@tagged('post_install', '-at_install')
class TestPublicAdmissionApi(CampusHttpCommon):
    """The public JSON API endpoints consumed by the standalone frontend-app."""

    def _get_options(self):
        response = self.url_open('/api/admission/options')
        self.assertEqual(response.status_code, 200)
        return json.loads(response.text)

    def _submit(self, **overrides):
        payload = {
            'fullName': '%s Calon Mahasiswa' % TAG,
            'email': 'zz.calon.http@contoh.test',
            'phoneNumber': '081200000001',
            'schoolOrigin': 'SMA Negeri 1',
            'facultyId': str(self.faculty.id),
            'studyProgramId': str(self.program.id),
            'admissionTrackId': 'regular',
        }
        payload.update(overrides)
        return self.url_open(
            '/api/admission/submit',
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
        )

    def _admission(self, email):
        return self.env['campus.admission'].search([('email', '=', email)], limit=1)

    # --- GET /api/admission/options -----------------------------------------

    def test_options_endpoint_returns_faculties_programs_tracks_and_fees(self):
        body = self._get_options()
        self.assertEqual(body.get('status'), 'success')
        data = body['data']
        faculty_ids = [f['id'] for f in data['faculties']]
        program_ids = [p['id'] for p in data['studyPrograms']]
        track_ids = [t['id'] for t in data['admissionTracks']]
        self.assertIn(str(self.faculty.id), faculty_ids)
        self.assertIn(str(self.program.id), program_ids)
        self.assertIn('regular', track_ids)
        self.assertIn('scholarship', track_ids)
        self.assertIn('transfer', track_ids)
        self.assertIn('regular', data['feeMatrix'])

    def test_options_preflight_on_options_endpoint_succeeds(self):
        # Fail-closed by default when campus_pmb.cors_origin is not configured.
        default_resp = self.url_open('/api/admission/options', method='OPTIONS')
        self.assertIn(default_resp.status_code, (200, 204))
        self.assertIsNone(default_resp.headers.get('Access-Control-Allow-Origin'))
        self.assertIn('OPTIONS', default_resp.headers.get('Access-Control-Allow-Methods', ''))

        self.env['ir.config_parameter'].sudo().set_param('campus_pmb.cors_origin', '*')
        response = self.url_open('/api/admission/options', method='OPTIONS')
        self.assertIn(response.status_code, (200, 204))
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), '*')
        self.assertIn('OPTIONS', response.headers.get('Access-Control-Allow-Methods', ''))

    # --- POST /api/admission/submit -----------------------------------------

    def test_options_preflight_on_submit_endpoint_succeeds(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'campus_pmb.cors_origin', 'https://pmb.kampus.ac.id',
        )
        response = self.url_open(
            '/api/admission/submit',
            method='OPTIONS',
            headers={'Origin': 'https://pmb.kampus.ac.id'},
        )
        self.assertIn(response.status_code, (200, 204))
        self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), 'https://pmb.kampus.ac.id')
        self.assertIn('OPTIONS', response.headers.get('Access-Control-Allow-Methods', ''))

    def test_a_valid_application_is_created_and_lands_in_draft(self):
        response = self._submit()
        self.assertEqual(response.status_code, 201)
        body = json.loads(response.text)
        self.assertEqual(body.get('status'), 'success')
        self.assertTrue(body['data']['registrationNumber'].startswith('PMB/'))

        admission = self._admission('zz.calon.http@contoh.test')
        self.assertTrue(admission)
        self.assertEqual(admission.state, 'draft')
        self.assertEqual(admission.program_id, self.program)
        self.assertTrue(admission.document_line_ids, "the checklist arrives with it")

    def test_the_state_cannot_be_chosen_from_the_wire(self):
        """A visitor must not be able to skip submission and document review by
        posting state=accepted and landing in the officer's queue."""
        response = self._submit(email='zz.lompat.http@contoh.test', state='accepted')
        self.assertEqual(response.status_code, 201)
        admission = self._admission('zz.lompat.http@contoh.test')
        self.assertTrue(admission)
        self.assertEqual(admission.state, 'draft')

    # --- what it refuses ----------------------------------------------------

    def test_a_programme_that_does_not_exist_is_refused_politely(self):
        """MissingError would hand an anonymous visitor the model name, the
        record id and the internal uid."""
        response = self._submit(email='zz.palsu.http@contoh.test', studyProgramId='99999999')
        self.assertEqual(response.status_code, 400)
        body = json.loads(response.text)
        self.assertEqual(body.get('status'), 'error')
        self.assertNotIn('campus.admission', body.get('message', ''))
        self.assertNotIn('uid', body.get('message', ''))
        self.assertFalse(self._admission('zz.palsu.http@contoh.test'))

    def test_a_programme_from_another_faculty_is_refused(self):
        other = self.env['academic.faculty'].create({
            'name': '%s Fakultas Silang HTTP' % TAG, 'code': 'ZFH',
        })
        response = self._submit(
            email='zz.silang.http@contoh.test', facultyId=str(other.id),
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self._admission('zz.silang.http@contoh.test'))

    def test_an_invalid_admission_path_is_refused(self):
        response = self._submit(
            email='zz.jalur.http@contoh.test', admissionTrackId='tidak-ada',
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self._admission('zz.jalur.http@contoh.test'))

    def test_applying_twice_is_reported_to_the_applicant(self):
        """Not as a system error: a UNIQUE violation is an IntegrityError and
        used to fall through to the controller's catch-all branch."""
        self._submit(email='zz.ganda.http@contoh.test')
        self.env.flush_all()
        response = self._submit(email='zz.ganda.http@contoh.test')
        self.assertEqual(response.status_code, 400)
        body = json.loads(response.text)
        self.assertEqual(body.get('status'), 'error')
        self.assertNotIn('system', body.get('message', '').lower())

    def test_boolean_ids_in_json_payload_are_refused(self):
        response = self._submit(
            email='zz.bool.http@contoh.test',
            studyProgramId=True,
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self._admission('zz.bool.http@contoh.test'))

    def test_overlong_fields_and_malformed_json_are_refused(self):
        overlong = self._submit(
            email='zz.overlong.http@contoh.test',
            fullName='A' * 300,
        )
        self.assertEqual(overlong.status_code, 400)
        self.assertFalse(self._admission('zz.overlong.http@contoh.test'))

        malformed = self.url_open(
            '/api/admission/submit',
            data=b'{not-valid-json',
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(malformed.status_code, 400)

    def test_adversarial_json_types_overflow_and_nul_return_400_not_500(self):
        for label, overrides in (
            ('non-string name', {'fullName': 12345, 'email': 'zz.adv1@contoh.test'}),
            ('list track', {'admissionTrackId': ['regular'], 'email': 'zz.adv2@contoh.test'}),
            ('int4 overflow', {'studyProgramId': 99999999999999999999, 'email': 'zz.adv3@contoh.test'}),
            ('nul byte', {'fullName': 'Alice\x00Bob', 'email': 'zz.adv4@contoh.test'}),
            ('whitespace name', {'fullName': '   ', 'email': 'zz.adv5@contoh.test'}),
        ):
            with self.subTest(case=label):
                resp = self._submit(**overrides)
                self.assertEqual(resp.status_code, 400)

    def test_cors_allowlist_and_strict_json_content_type_enforced(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'campus_pmb.cors_origin', 'https://pmb.kampus.ac.id, https://portal.kampus.ac.id',
        )
        opt_resp = self.url_open(
            '/api/admission/options',
            headers={'Origin': 'https://pmb.kampus.ac.id'},
        )
        self.assertEqual(
            opt_resp.headers.get('Access-Control-Allow-Origin'),
            'https://pmb.kampus.ac.id',
        )

        # Disallowed origin must NOT receive Access-Control-Allow-Origin
        disallowed_resp = self.url_open(
            '/api/admission/options',
            headers={'Origin': 'https://evil.example.com'},
        )
        self.assertIsNone(disallowed_resp.headers.get('Access-Control-Allow-Origin'))

        form_resp = self.url_open(
            '/api/admission/submit',
            data={'fullName': 'Form Post', 'email': 'zz.form@contoh.test', 'studyProgramId': str(self.program.id)},
        )
        self.assertEqual(form_resp.status_code, 400)
        self.assertFalse(self._admission('zz.form@contoh.test'))

    def test_submit_rate_limit_returns_429_when_exceeded(self):
        from odoo.addons.campus_pmb.controllers.main import CampusPMBWebsite
        CampusPMBWebsite._reset_submit_rate_limit()
        self.addCleanup(CampusPMBWebsite._reset_submit_rate_limit)
        self.env['ir.config_parameter'].sudo().set_param(
            'campus_pmb.submit_rate_limit_per_minute', '2',
        )
        self.assertEqual(self._submit(email='zz.rl1@contoh.test').status_code, 201)
        self.assertEqual(self._submit(email='zz.rl2@contoh.test').status_code, 201)
        limited = self._submit(email='zz.rl3@contoh.test')
        self.assertEqual(limited.status_code, 429)

    def test_oversized_json_payload_returns_400(self):
        oversized = json.dumps({
            'fullName': '%s Oversized' % TAG,
            'email': 'zz.oversized@contoh.test',
            'studyProgramId': str(self.program.id),
            'padding': 'X' * 20000,
        }).encode('utf-8')
        resp = self.url_open(
            '/api/admission/submit',
            data=oversized,
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._admission('zz.oversized@contoh.test'))


@tagged('post_install', '-at_install')
class TestPmbMenu(CampusHttpCommon):
    """The Admissions app tile."""

    def test_the_admissions_tile_is_gated(self):
        menu = self.env.ref('campus_pmb.menu_campus_pmb_root')
        self.assertTrue(menu.group_ids, "the Admissions root menu must be gated")

    def test_it_is_open_to_exactly_who_may_read_an_admission(self):
        groups = self.env.ref('campus_pmb.menu_campus_pmb_root').group_ids
        self.assertIn(self.env.ref('campus_pmb.group_pmb'), groups)
        self.assertIn(self.env.ref('campus_core.group_campus_administrator'), groups)
        self.assertNotIn(self.env.ref('base.group_user'), groups)
