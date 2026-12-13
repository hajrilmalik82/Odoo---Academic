from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from odoo.addons.campus_core.tests.common import TAG, CampusCommon


@tagged('post_install', '-at_install')
class TestAdmission(CampusCommon):
    """The admission state machine, and what registering an applicant creates.

    The buttons always enforced their own order, but nothing enforced it on a
    plain write - so a list-view inline edit could set Registered and skip the
    step that actually creates the student.
    """

    def _applicant(self, email='zz.pendaftar@contoh.test', **extra):
        vals = {
            'name': '%s Pendaftar' % TAG,
            'email': email,
            'faculty_id': self.faculty.id,
            'program_id': self.program.id,
            'academic_year_id': self.year.id,
        }
        vals.update(extra)
        return self.env['campus.admission'].create(vals)

    def _register(self, admission):
        admission.action_submit()
        admission.action_start_document_review()
        admission.document_line_ids.write({'received': True})
        admission.write({'registration_fee_paid': True})
        admission.action_accept()
        admission.write({'reregistration_fee_paid': True})
        admission.action_register()
        return admission

    # --- the graph ---------------------------------------------------------

    def test_a_direct_write_cannot_skip_to_registered(self):
        admission = self._applicant()
        with self.assertRaises(ValidationError):
            admission.write({'state': 'registered'})

    def test_a_direct_write_cannot_skip_document_review(self):
        admission = self._applicant()
        with self.assertRaises(ValidationError):
            admission.write({'state': 'accepted'})

    def test_a_record_cannot_be_created_past_draft(self):
        with self.assertRaises(ValidationError):
            self._applicant(email='zz.lompat@contoh.test', state='accepted')

    def test_a_registered_application_cannot_go_back(self):
        admission = self._register(self._applicant())
        with self.assertRaises(ValidationError):
            admission.write({'state': 'draft'})

    def test_the_sudo_path_is_held_to_the_same_graph(self):
        """Data integrity, not permission: it holds for sudo and admins too."""
        admission = self._applicant()
        with self.assertRaises(ValidationError):
            admission.sudo().write({'state': 'registered'})

    def test_every_transition_goes_through_the_shared_check(self):
        admission = self._applicant()
        admission.action_submit()
        with self.assertRaises(UserError):
            admission.action_submit()

    def test_direct_write_cannot_bypass_accept_or_register(self):
        """Even step-by-step valid transitions (document_review->accepted->registered) must fail on write()."""
        admission = self._applicant(email='zz.bypass.c10@contoh.test')
        admission.action_submit()
        admission.action_start_document_review()
        with self.assertRaises(ValidationError):
            admission.write({'state': 'accepted'})
        with self.assertRaises(ValidationError):
            admission.with_context(_pmb_state_token=True).write({'state': 'accepted'})

        admission.document_line_ids.write({'received': True})
        admission.write({'registration_fee_paid': True})
        admission.action_accept()
        with self.assertRaises(ValidationError):
            admission.write({'state': 'registered'})
        with self.assertRaises(ValidationError):
            admission.with_context(_pmb_state_token=True).write({'state': 'registered'})
        self.assertEqual(admission.state, 'accepted')
        self.assertFalse(admission.partner_id)
        self.assertFalse(admission.user_id)

    # --- what registering produces ----------------------------------------

    def test_registering_creates_the_student_and_the_portal_account(self):
        admission = self._register(self._applicant())
        self.assertEqual(admission.state, 'registered')
        self.assertTrue(admission.partner_id.nim)
        self.assertTrue(admission.partner_id.is_student)
        self.assertEqual(admission.user_id.login, admission.email)

    def test_the_nim_is_built_from_the_codes_not_the_names(self):
        admission = self._register(self._applicant())
        self.assertTrue(
            admission.partner_id.nim.startswith(
                '%s-%s-' % (self.faculty.code, self.program.code),
            ),
        )

    def test_an_existing_student_keeps_their_nim(self):
        """A NIM is on a transcript, a card and every KHS already issued.

        Re-registering must not quietly hand the student a new one.
        """
        existing = self.env['res.partner'].create({
            'name': '%s Mahasiswa Lama' % TAG,
            'email': 'zz.lama@contoh.test',
            'is_student': True,
            'nim': '%s-LAMA-0001' % TAG,
            'program_id': self.program.id,
        })
        self._register(self._applicant(email='zz.lama@contoh.test'))
        self.assertEqual(existing.nim, '%s-LAMA-0001' % TAG)

    def test_reusing_existing_student_preserves_phone_when_blank_and_logs_nim(self):
        existing_nim = '%s-LAMA-PHONE' % TAG
        existing = self.env['res.partner'].create({
            'name': '%s Mahasiswa Lama Phone' % TAG,
            'email': 'zz.lama.phone@contoh.test',
            'phone': '08111222333',
            'is_student': True,
            'nim': existing_nim,
            'program_id': self.program.id,
        })
        applicant = self._applicant(email='zz.lama.phone@contoh.test', phone=False)
        with self.assertLogs('odoo.addons.campus_pmb.models.admission', level='INFO') as logs:
            self._register(applicant)
        self.assertEqual(existing.phone, '08111222333')
        self.assertTrue(any(existing_nim in msg for msg in logs.output))
        self.assertFalse(any('NIM: None' in msg for msg in logs.output))

    def test_reusing_a_student_does_not_burn_a_sequence_number(self):
        # Ensure the NIM sequence for this faculty/program/year exists first.
        self._register(self._applicant(email='zz.seed.seq@contoh.test'))
        self.env['res.partner'].create({
            'name': '%s Mahasiswa Lama 2' % TAG,
            'email': 'zz.lama2@contoh.test',
            'is_student': True,
            'nim': '%s-LAMA-0002' % TAG,
            'program_id': self.program.id,
        })
        code = 'student.nim.%s-%s-' % (self.faculty.code, self.program.code)
        sequence = self.env['ir.sequence'].sudo().search([('code', '=like', code + '%')], limit=1)
        self.assertTrue(sequence)
        before = sequence.number_next_actual
        self._register(self._applicant(email='zz.lama2@contoh.test'))
        sequence.invalidate_recordset()
        self.assertEqual(sequence.number_next_actual, before)

    def test_a_non_student_contact_is_never_renamed(self):
        """res.partner.email is not unique, so a vendor may share an address."""
        vendor = self.env['res.partner'].create({
            'name': '%s PT Vendor' % TAG, 'email': 'zz.vendor@contoh.test',
        })
        admission = self._register(self._applicant(email='zz.vendor@contoh.test'))
        self.assertEqual(vendor.name, '%s PT Vendor' % TAG)
        self.assertNotEqual(admission.partner_id, vendor)

    def _account_for(self, partner, login):
        """A login that already exists in the system, pointing at this contact."""
        return self.env['res.users'].sudo().create({
            'name': partner.name,
            'login': login,
            'partner_id': partner.id,
            'group_ids': [Command.set([self.env.ref('base.group_portal').id])],
        })

    def test_an_account_belonging_to_someone_who_is_not_a_student_is_refused(self):
        """The branch above the partner search, which runs first and wins.

        A lecturer enrolling on a postgraduate programme with their work
        address is ordinary here, and it used to turn their personnel contact
        into a student - listed under Students, writable by academic staff
        through rule_academic_staff_partner_write, with a NIM. res.users.login
        is unique, so there is no second account to create instead, and only
        the admissions desk can say whether this is the same person.
        """
        lecturer = self.env['res.partner'].create({
            'name': '%s Pak Dosen' % TAG, 'email': 'zz.dosen.pmb@contoh.test',
        })
        self._account_for(lecturer, 'zz.dosen.pmb@contoh.test')
        admission = self._applicant(email='zz.dosen.pmb@contoh.test')
        with self.assertRaises(UserError) as caught:
            self._register(admission)
        self.assertIn('zz.dosen.pmb@contoh.test', str(caught.exception))

    def test_the_refused_contact_is_left_exactly_as_it_was(self):
        """Refusing is only worth anything if nothing was written on the way."""
        lecturer = self.env['res.partner'].create({
            'name': '%s Bu Dosen' % TAG, 'email': 'zz.dosen2.pmb@contoh.test',
        })
        self._account_for(lecturer, 'zz.dosen2.pmb@contoh.test')
        with self.assertRaises(UserError):
            self._register(self._applicant(email='zz.dosen2.pmb@contoh.test'))
        self.assertFalse(lecturer.is_student)
        self.assertFalse(lecturer.nim)
        # Empty on purpose: the old branch wrote the admission's programme here.
        self.assertFalse(lecturer.program_id)

    def test_a_student_who_already_has_an_account_is_still_reused(self):
        """The guard must refuse the collision, not everybody. A student
        re-registering keeps their account, their contact and their NIM."""
        student = self.env['res.partner'].create({
            'name': '%s Mahasiswa Berakun' % TAG,
            'email': 'zz.berakun@contoh.test',
            'is_student': True,
            'nim': '%s-AKUN-0001' % TAG,
            'program_id': self.program.id,
        })
        user = self._account_for(student, 'zz.berakun@contoh.test')
        admission = self._register(self._applicant(email='zz.berakun@contoh.test'))
        self.assertEqual(admission.user_id, user)
        self.assertEqual(admission.partner_id, student)
        self.assertEqual(student.nim, '%s-AKUN-0001' % TAG)

    # --- the public form ---------------------------------------------------

    def test_the_public_form_refuses_a_programme_that_does_not_exist(self):
        """MissingError would hand an anonymous visitor the model, the record id
        and the internal uid."""
        with self.assertRaises(ValidationError):
            self.env['campus.admission'].sudo()._create_admission_from_portal({
                'name': 'X', 'email': 'zz.palsu@contoh.test', 'program_id': '99999999',
            })

    def test_the_public_form_refuses_a_programme_from_another_faculty(self):
        other_faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas Silang' % TAG, 'code': 'ZFS',
        })
        with self.assertRaises(ValidationError):
            self.env['campus.admission'].sudo()._create_admission_from_portal({
                'name': 'X', 'email': 'zz.silang@contoh.test',
                'faculty_id': str(other_faculty.id),
                'program_id': str(self.program.id),
            })

    def test_a_duplicate_application_is_reported_to_the_applicant(self):
        """Not as a system error: a UNIQUE violation is an IntegrityError and
        fell through the controller to the catch-all branch.

        Both applications go through the public form, because that is what
        decides which academic year they land in.
        """
        if not self.env['academic.year']._get_current():
            self.skipTest("no academic year is currently open for admission")
        payload = {
            'name': 'X', 'email': 'zz.ganda@contoh.test',
            'program_id': str(self.program.id),
        }
        self.env['campus.admission'].sudo()._create_admission_from_portal(dict(payload))
        self.env.flush_all()
        with self.assertRaises(ValidationError):
            self.env['campus.admission'].sudo()._create_admission_from_portal(dict(payload))

    # --- the checklist -----------------------------------------------------

    def test_the_document_checklist_arrives_with_the_record(self):
        admission = self._applicant(email='zz.checklist@contoh.test')
        self.assertEqual(
            len(admission.document_line_ids),
            len(self.env['campus.admission.document']._default_document_types()),
        )

    def test_documents_complete_is_stored_so_it_can_be_tracked(self):
        self.assertTrue(self.env['campus.admission']._fields['documents_complete'].store)

    def test_the_checklist_follows_the_admission_path(self):
        """The case the hard-coded list could not express: a transfer applicant
        brings a transcript from their previous institution, a school leaver
        has none."""
        Document = self.env['campus.admission.document']
        regular = Document._default_document_types('regular')
        transfer = Document._default_document_types('transfer')
        self.assertNotIn('transcript', regular)
        self.assertIn('transcript', transfer)

    def test_a_transfer_applicant_gets_the_extra_document(self):
        admission = self._applicant(email='zz.pindahan@contoh.test', admission_path='transfer')
        self.assertIn('transcript', admission.document_line_ids.mapped('document_type'))

    def test_the_checklist_is_configuration_not_code(self):
        """Adding a document must not need a code change."""
        self.env['campus.admission.requirement'].create({
            'document_type': 'other', 'admission_path': 'scholarship',
        })
        admission = self._applicant(email='zz.beasiswa@contoh.test', admission_path='scholarship')
        self.assertIn('other', admission.document_line_ids.mapped('document_type'))

    def test_an_optional_requirement_is_created_as_not_required(self):
        """Unchecking Required on a requirement must carry over to new applicants."""
        self.env['campus.admission.requirement'].create({
            'document_type': 'other',
            'admission_path': 'scholarship',
            'required': False,
        })
        admission = self._applicant(email='zz.opsional@contoh.test', admission_path='scholarship')
        other_line = admission.document_line_ids.filtered(lambda line: line.document_type == 'other')
        self.assertTrue(other_line)
        self.assertFalse(other_line.required)

    # --- admission fees (pendaftaran & daftar ulang) -----------------------

    def test_fees_are_computed_from_configuration(self):
        regular = self._applicant(email='zz.fee.reg@contoh.test', admission_path='regular')
        transfer = self._applicant(email='zz.fee.trf@contoh.test', admission_path='transfer')
        scholarship = self._applicant(email='zz.fee.sch@contoh.test', admission_path='scholarship')

        self.assertGreater(regular.registration_fee, 0)
        self.assertGreater(regular.reregistration_fee, 0)
        self.assertGreater(transfer.registration_fee, regular.registration_fee)
        self.assertEqual(scholarship.registration_fee, 0.0)
        self.assertEqual(scholarship.reregistration_fee, 0.0)

    def test_program_specific_reregistration_fee_overrides_default(self):
        self.env['campus.admission.fee'].create({
            'fee_type': 'reregistration',
            'admission_path': 'all',
            'program_id': self.program.id,
            'amount': 6750000.0,
        })
        admission = self._applicant(email='zz.fee.prodi@contoh.test', admission_path='regular')
        self.assertEqual(admission.reregistration_fee, 6750000.0)

    def test_accept_requires_registration_fee_paid(self):
        admission = self._applicant(email='zz.belum.bayar.reg@contoh.test', admission_path='regular')
        admission.action_submit()
        admission.action_start_document_review()
        admission.document_line_ids.write({'received': True})
        with self.assertRaises(UserError):
            admission.action_accept()
        admission.registration_fee_paid = True
        admission.action_accept()
        self.assertEqual(admission.state, 'accepted')

    def test_register_requires_reregistration_fee_paid(self):
        admission = self._applicant(email='zz.belum.bayar.du@contoh.test', admission_path='regular')
        admission.action_submit()
        admission.action_start_document_review()
        admission.document_line_ids.write({'received': True})
        admission.registration_fee_paid = True
        admission.action_accept()
        with self.assertRaises(UserError):
            admission.action_register()
        admission.reregistration_fee_paid = True
        admission.action_register()
        self.assertEqual(admission.state, 'registered')

    def test_zero_fee_scholarship_does_not_require_payment_checkbox(self):
        admission = self._applicant(email='zz.gratis.beasiswa@contoh.test', admission_path='scholarship')
        admission.action_submit()
        admission.action_start_document_review()
        admission.document_line_ids.write({'received': True})
        admission.action_accept()
        admission.action_register()
        self.assertEqual(admission.state, 'registered')

    def test_phone_validation_accepts_valid_and_rejects_invalid(self):
        admission = self._applicant(email='zz.telepon.valid@contoh.test')
        admission.phone = '+62 812-3456-7890'
        self.assertEqual(admission.phone, '+62 812-3456-7890')
        with self.assertRaises(ValidationError):
            admission.phone = 'bukan-nomor-telepon'

    def test_renaming_institution_keeps_generated_nim_prefix(self):
        before, _year = self.env['campus.admission']._generate_nim(
            self.faculty, self.program, self.year,
        )
        self.faculty.name = '%s Fakultas Baru' % TAG
        self.program.name = '%s Program Baru' % TAG
        after, _year = self.env['campus.admission']._generate_nim(
            self.faculty, self.program, self.year,
        )
        self.assertEqual(before.rsplit('-', 1)[0], after.rsplit('-', 1)[0])

    def test_faculty_program_mismatch_and_invalid_email_rejected(self):
        other_faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas Mismatch' % TAG, 'code': 'ZFM',
        })
        with self.assertRaises(ValidationError):
            self._applicant(
                email='zz.mismatch@contoh.test',
                faculty_id=other_faculty.id,
                program_id=self.program.id,
            )
        with self.assertRaises(ValidationError):
            self._applicant(email='not-an-email')

    def test_re_reject_blocked_and_activities_follow_workflow(self):
        doc_act = self.env.ref('campus_pmb.mail_activity_type_document_review')
        pay_act = self.env.ref('campus_pmb.mail_activity_type_payment_verification')
        acc_act = self.env.ref('campus_pmb.mail_activity_type_create_account')

        adm_reject = self._applicant(email='zz.reject.twice@contoh.test')
        adm_reject.action_submit()
        self.assertTrue(adm_reject.activity_ids.filtered(lambda a: a.activity_type_id == doc_act))
        adm_reject.action_reject()
        self.assertFalse(adm_reject.activity_ids)
        with self.assertRaises(UserError):
            adm_reject.action_reject()

        adm = self._applicant(email='zz.activity.flow@contoh.test', admission_path='regular')
        adm.action_submit()
        self.assertTrue(adm.activity_ids.filtered(lambda a: a.activity_type_id == pay_act))
        adm.action_start_document_review()
        adm.document_line_ids.write({'received': True})
        adm.registration_fee_paid = True
        adm.action_accept()
        self.assertTrue(adm.activity_ids.filtered(lambda a: a.activity_type_id == acc_act))
        adm.reregistration_fee_paid = True
        adm.action_register()
        self.assertFalse(adm.activity_ids)

    def test_post_acceptance_locks_and_path_checklist_sync(self):
        adm = self._applicant(email='zz.sync.path@contoh.test', admission_path='transfer')
        self.assertIn('transcript', adm.document_line_ids.mapped('document_type'))
        adm.write({'admission_path': 'regular'})
        self.assertNotIn('transcript', adm.document_line_ids.mapped('document_type'))

        adm.action_submit()
        adm.action_start_document_review()
        adm.document_line_ids.write({'received': True})
        adm.registration_fee_paid = True
        adm.action_accept()

        with self.assertRaises(ValidationError):
            adm.write({'program_id': self.program.id})
        with self.assertRaises(ValidationError):
            adm.document_line_ids[0].write({'received': False})

        # Re-registration payment remains editable while accepted until registered
        adm.reregistration_fee_paid = True
        adm.action_register()
        with self.assertRaises(ValidationError):
            adm.write({'reregistration_fee_paid': False})
        with self.assertRaises(ValidationError):
            adm.write({'name': 'Tampered Name'})
        with self.assertRaises(ValidationError):
            adm.write({'phone': '08199999999'})
        with self.assertRaises(ValidationError):
            adm.unlink()

        draft_adm = self._applicant(email='zz.doc.move.src@contoh.test')
        with self.assertRaises(ValidationError):
            draft_adm.document_line_ids[0].write({'admission_id': adm.id})

    def test_pmb_staff_config_models_are_read_only(self):
        pmb_user = self.env['res.users'].create({
            'name': '%s PMB ACL Check' % TAG,
            'login': 'zz.pmb.acl@contoh.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('campus_pmb.group_pmb').id,
            ])],
        })
        for model in ('campus.admission.fee', 'campus.admission.requirement'):
            with self.subTest(model=model):
                env_model = self.env[model].with_user(pmb_user)
                self.assertTrue(env_model.has_access('read'))
                self.assertFalse(env_model.has_access('write'))
                self.assertFalse(env_model.has_access('create'))
                self.assertFalse(env_model.has_access('unlink'))

    def test_pmb_activity_assignee_respects_faculty_jurisdiction(self):
        """An officer with all_programs=True on Faculty A must not get activities for Faculty B."""
        pmb_group = self.env.ref('campus_pmb.group_pmb')
        internal_group = self.env.ref('base.group_user')
        other_faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas Ekonomi C9' % TAG, 'code': 'ZEC',
        })
        other_program = self.env['academic.program'].create({
            'name': '%s Manajemen C9' % TAG, 'code': 'ZMC',
            'faculty_id': other_faculty.id,
        })
        officer_a_user = self.env['res.users'].create({
            'name': '%s PMB FTI' % TAG, 'login': 'zz.pmb.fti.c9@contoh.test',
            'group_ids': [Command.set([internal_group.id, pmb_group.id])],
        })
        officer_a_emp = self.env['hr.employee'].create({
            'name': '%s PMB FTI' % TAG, 'academic_role': 'pmb',
            'user_id': officer_a_user.id,
        })
        self.env['campus.jurisdiction'].create({
            'employee_id': officer_a_emp.id, 'scope': 'pmb',
            'faculty_ids': [Command.set([self.faculty.id])], 'all_programs': True,
        })

        adm_other = self._applicant(
            email='zz.c9.feb1@contoh.test',
            faculty_id=other_faculty.id, program_id=other_program.id,
        )
        adm_other.action_submit()
        self.assertTrue(adm_other.activity_ids)
        self.assertNotIn(officer_a_user, adm_other.activity_ids.mapped('user_id'))
        self.assertEqual(set(adm_other.activity_ids.mapped('user_id').ids), {self.env.user.id})

        officer_b_user = self.env['res.users'].create({
            'name': '%s PMB FEB' % TAG, 'login': 'zz.pmb.feb.c9@contoh.test',
            'group_ids': [Command.set([internal_group.id, pmb_group.id])],
        })
        officer_b_emp = self.env['hr.employee'].create({
            'name': '%s PMB FEB' % TAG, 'academic_role': 'pmb',
            'user_id': officer_b_user.id,
        })
        self.env['campus.jurisdiction'].create({
            'employee_id': officer_b_emp.id, 'scope': 'pmb',
            'faculty_ids': [Command.set([other_faculty.id])], 'all_programs': True,
        })
        adm_other_2 = self._applicant(
            email='zz.c9.feb2@contoh.test',
            faculty_id=other_faculty.id, program_id=other_program.id,
        )
        adm_other_2.action_submit()
        self.assertEqual(set(adm_other_2.activity_ids.mapped('user_id').ids), {officer_b_user.id})

    def test_existing_student_partner_with_different_login_cannot_be_hijacked(self):
        student = self.env['res.partner'].create({
            'name': '%s Student Original' % TAG,
            'email': 'zz.hijack@contoh.test',
            'is_student': True,
            'nim': '%s-HIJ-0001' % TAG,
            'program_id': self.program.id,
        })
        self._account_for(student, 'nim.login.hijack@contoh.test')
        admission = self._applicant(email='zz.hijack@contoh.test', name='Attacker')
        with self.assertRaises(UserError):
            self._register(admission)
        self.assertEqual(student.name, '%s Student Original' % TAG)

    def test_accepted_no_show_can_be_rejected_and_copy_raises_user_error(self):
        admission = self._applicant(email='zz.noshow@contoh.test')
        admission.action_submit()
        admission.action_start_document_review()
        admission.document_line_ids.write({'received': True})
        admission.registration_fee_paid = True
        admission.action_accept()
        admission.action_reject()
        self.assertEqual(admission.state, 'rejected')
        self.assertFalse(admission.activity_ids)
        with self.assertRaises(UserError):
            admission.copy()

    def test_portal_signup_token_prepared_and_cross_program_hijack_refused(self):
        adm = self._register(self._applicant(email='zz.onboard.c5@contoh.test'))
        self.assertTrue(adm.partner_id.sudo().signup_type)
        self.assertIn(self.env.company, adm.user_id.sudo().company_ids)

        other_faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas Hijack C6' % TAG, 'code': 'ZHC',
        })
        other_program = self.env['academic.program'].create({
            'name': '%s Prodi Hijack C6' % TAG, 'code': 'ZHP',
            'faculty_id': other_faculty.id,
        })
        cross_adm = self._applicant(
            email='zz.onboard.c5@contoh.test',
            faculty_id=other_faculty.id,
            program_id=other_program.id,
            academic_year_id=self.year_retake.id,
        )
        with self.assertRaises(UserError):
            self._register(cross_adm)
        self.assertEqual(adm.partner_id.program_id, self.program)

    def test_document_reparenting_blocked_and_fee_increase_resets_paid_flag(self):
        adm_a = self._applicant(email='zz.reparent.a@contoh.test', admission_path='regular')
        adm_b = self._applicant(email='zz.reparent.b@contoh.test', admission_path='regular')
        with self.assertRaises(ValidationError):
            adm_a.document_line_ids[0].write({'admission_id': adm_b.id})

        adm_a.write({'registration_fee_paid': True})
        with self.assertRaises(ValidationError):
            adm_a.unlink()

        # Switching regular -> transfer increases registration fee and must reset paid flag
        adm_a.write({'admission_path': 'transfer'})
        self.assertFalse(adm_a.registration_fee_paid)

    def test_pmb_staff_cannot_change_document_type_on_required_line(self):
        base_group = self.env.ref('base.group_user')
        pmb_group = self.env.ref('campus_pmb.group_pmb')
        pmb_user = self.env['res.users'].create({
            'name': '%s Staf PMB Doc Guard' % TAG,
            'login': 'zz.pmb.doc.guard@contoh.test',
            'group_ids': [Command.set([base_group.id, pmb_group.id])],
        })
        pmb_emp = self.env['hr.employee'].create({
            'name': '%s Staf PMB Doc Guard Emp' % TAG,
            'academic_role': 'pmb',
            'user_id': pmb_user.id,
        })
        self.env['campus.jurisdiction'].create({
            'employee_id': pmb_emp.id,
            'scope': 'pmb',
            'all_faculties': True,
            'all_programs': True,
        })
        adm = self._applicant(email='zz.doc.type.guard@contoh.test')
        req_line = adm.document_line_ids.filtered('required')[:1]
        with self.assertRaises(AccessError):
            req_line.with_user(pmb_user).write({'document_type': 'other'})

    def test_pmb_jurisdiction_guard_raises_access_error_and_invite_rejects_internal_user(self):
        base_group = self.env.ref('base.group_user')
        pmb_group = self.env.ref('campus_pmb.group_pmb')
        other_faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas PMB Luar' % TAG, 'code': 'ZPL',
        })
        other_program = self.env['academic.program'].create({
            'name': '%s Prodi PMB Luar' % TAG, 'code': 'ZPP',
            'faculty_id': other_faculty.id,
        })
        scoped_user = self.env['res.users'].create({
            'name': '%s Staf PMB Scoped' % TAG,
            'login': 'zz.pmb.scoped.guard@contoh.test',
            'group_ids': [Command.set([base_group.id, pmb_group.id])],
        })
        scoped_emp = self.env['hr.employee'].create({
            'name': '%s Staf PMB Scoped Emp' % TAG,
            'academic_role': 'pmb',
            'user_id': scoped_user.id,
        })
        self.env['campus.jurisdiction'].create({
            'employee_id': scoped_emp.id,
            'scope': 'pmb',
            'faculty_ids': [Command.set([self.faculty.id])],
            'all_programs': True,
        })
        with self.assertRaises(AccessError):
            self.env['campus.admission'].with_user(scoped_user).create({
                'name': '%s Pendaftar Luar' % TAG,
                'email': 'zz.luar.juris@contoh.test',
                'faculty_id': other_faculty.id,
                'program_id': other_program.id,
                'academic_year_id': self.year.id,
            })

        # H-2: action_send_portal_invite must refuse non-portal (internal) accounts
        adm = self._register(self._applicant(email='zz.internal.invite@contoh.test'))
        adm.user_id.sudo().write({'group_ids': [Command.set([base_group.id])]})
        with self.assertRaises(UserError):
            adm.action_send_portal_invite()
