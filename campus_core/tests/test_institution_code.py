from psycopg2.errors import UniqueViolation

from odoo.exceptions import ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .common import TAG, CampusCommon
from ..models.academic_institution import _derive_code


@tagged('post_install', '-at_install')
class TestInstitutionCode(CampusCommon):
    """academic.faculty.code and academic.program.code: the NIM prefix."""

    def test_derivation_matches_the_old_nim_prefix(self):
        """The seed reproduces exactly what the old name-based prefix produced.

        That is what lets an existing campus keep its numbering series across
        the upgrade instead of starting a new one.
        """
        self.assertEqual(_derive_code('Teknik Informatika'), 'TI')
        self.assertEqual(_derive_code('Fakultas Teknologi Industri'), 'FT')
        self.assertEqual(_derive_code('Hukum'), 'H')
        self.assertEqual(_derive_code(''), 'XX')
        self.assertEqual(_derive_code(None), 'XX')

    def test_code_is_seeded_on_create_when_not_given(self):
        program = self.env['academic.program'].create({
            'name': '%s Sistem Informasi' % TAG,
            'faculty_id': self.faculty.id,
        })
        self.assertTrue(program.code, "a programme must never be left without a code")
        self.assertEqual(program.code, _derive_code('%s Sistem Informasi' % TAG))

    def test_an_explicit_code_is_kept(self):
        program = self.env['academic.program'].create({
            'name': '%s Teknik Mesin' % TAG,
            'code': 'TM',
            'faculty_id': self.faculty.id,
        })
        self.assertEqual(program.code, 'TM')

    def test_renaming_does_not_move_the_codes(self):
        before = (self.faculty.code, self.program.code)
        self.faculty.name = '%s Fakultas Teknologi Industri' % TAG
        self.program.name = '%s Teknik Informatika dan Komputer' % TAG
        self.assertEqual(
            (self.faculty.code, self.program.code), before,
            "renaming a faculty or programme must not change the NIM prefix codes",
        )

    def test_code_is_locked_once_a_nim_has_been_issued(self):
        self.env['res.partner'].create({
            'name': '%s Mahasiswa Ber-NIM' % TAG,
            'is_student': True,
            'nim': '%s-0001' % TAG,
            'program_id': self.program.id,
        })
        with self.assertRaises(ValidationError):
            self.program.code = 'ZZ'
        # Writing the same code or resaving must not raise a false-positive ValidationError
        self.program.code = self.program.code
        self.faculty.code = self.faculty.code

    def test_code_may_still_be_corrected_before_any_nim(self):
        program = self.env['academic.program'].create({
            'name': '%s Teknik Industri' % TAG,
            'faculty_id': self.faculty.id,
            'code': 'ZTI',
        })
        program.code = 'ZTD'
        self.assertEqual(program.code, 'ZTD')

    def test_code_normalizes_whitespace_and_case_and_outgoing_head_clears_manager(self):
        program = self.env['academic.program'].create({
            'name': '%s Teknik Elektro' % TAG,
            'faculty_id': self.faculty.id,
            'code': ' zte ',
        })
        self.assertEqual(program.code, 'ZTE')
        program.code = ' ztx '
        self.assertEqual(program.code, 'ZTX')

        emp_kwargs = {}
        if 'academic_role' in self.env['hr.employee']._fields:
            emp_kwargs = {
                'academic_role': 'lecturer',
                'faculty_id': self.faculty.id,
                'program_id': program.id,
            }
        dean = self.env['hr.employee'].create(dict({'name': '%s Dekan Kode' % TAG}, **emp_kwargs))
        head_a = self.env['hr.employee'].create(dict({'name': '%s Kaprodi A' % TAG}, **emp_kwargs))
        head_b = self.env['hr.employee'].create(dict({'name': '%s Kaprodi B' % TAG}, **emp_kwargs))
        self.faculty.dean_id = dean
        program.head_id = head_a
        self.assertEqual(head_a.parent_id, dean)
        program.head_id = head_b
        self.assertFalse(head_a.parent_id)
        self.assertEqual(head_b.parent_id, dean)

    def test_two_programmes_cannot_share_a_code(self):
        """Without this, two programmes under one faculty produce the same NIM.

        'Teknik Informatika' and 'Teknik Industri' both reduce to TI, so the
        automatic derivation collides on exactly the pair a real campus has.
        """
        # savepoint() so the failed INSERT does not poison the test transaction.
        with mute_logger('odoo.sql_db'), self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['academic.program'].create({
                'name': '%s Teknik Industri Lain' % TAG,
                'faculty_id': self.faculty.id,
                'code': self.program.code,
            })
            self.env.flush_all()

    def test_the_same_code_is_refused_whatever_the_case(self):
        with mute_logger('odoo.sql_db'), self.assertRaises(UniqueViolation), self.cr.savepoint():
            self.env['academic.program'].create({
                'name': '%s Huruf Kecil' % TAG,
                'faculty_id': self.faculty.id,
                'code': self.program.code.lower(),
            })
            self.env.flush_all()


@tagged('post_install', '-at_install')
class TestMirroredDepartments(CampusCommon):
    """academic.faculty and academic.program each keep an hr.department in step.

    The sync is one-directional, so an HR manager editing the mirrored
    department left the two representations disagreeing with nothing to detect
    it. These pin the guard that closes that.
    """

    def test_a_faculty_gets_a_mirrored_department(self):
        self.assertTrue(self.faculty.department_id)
        self.assertEqual(self.faculty.department_id.name, self.faculty.name)

    def test_renaming_the_faculty_still_reaches_the_department(self):
        """The guard must not block the sync it exists to protect."""
        self.faculty.name = '%s Fakultas Berganti Nama' % TAG
        self.assertEqual(self.faculty.department_id.name, self.faculty.name)

    def test_the_department_cannot_be_renamed_from_hr(self):
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.faculty.department_id.write({'name': 'Diubah dari HR'})

    def test_the_department_cannot_be_deleted_from_hr(self):
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.faculty.department_id.unlink()

    def test_deleting_the_faculty_takes_its_department_with_it(self):
        faculty = self.env['academic.faculty'].create({
            'name': '%s Fakultas Sementara' % TAG, 'code': 'ZFM',
        })
        department = faculty.department_id
        self.assertTrue(department)
        faculty.unlink()
        self.assertFalse(department.exists())

    def test_an_ordinary_department_is_untouched(self):
        """Only mirrored ones are guarded; HR keeps working normally."""
        department = self.env['hr.department'].create({'name': '%s Keuangan' % TAG})
        department.name = '%s Keuangan dan Akuntansi' % TAG
        self.assertEqual(department.name, '%s Keuangan dan Akuntansi' % TAG)
        department.unlink()

    def test_multi_record_copy_on_master_models(self):
        """Batch copy() must not raise Expected singleton on master models."""
        fac2 = self.env['academic.faculty'].create({'name': '%s Fakultas Kedua' % TAG, 'code': 'ZFC'})
        copied_facs = (self.faculty | fac2).copy()
        self.assertEqual(len(copied_facs), 2)
        self.assertEqual(len(set(copied_facs.mapped('code'))), 2)

        prog2 = self.env['academic.program'].create({
            'name': '%s Prodi Kedua' % TAG, 'faculty_id': self.faculty.id, 'code': 'ZPC',
        })
        copied_progs = (self.program | prog2).copy()
        self.assertEqual(len(copied_progs), 2)
        self.assertEqual(len(set(copied_progs.mapped('code'))), 2)

        # Repeated copy of the same faculty/program must keep codes within size=4
        # and avoid colliding across faculties.
        fac_copy_2 = fac2.copy()
        fac_copy_3 = fac2.copy()
        self.assertLessEqual(len(fac_copy_2.code), 4)
        self.assertLessEqual(len(fac_copy_3.code), 4)
        self.assertEqual(len({fac2.code, copied_facs[1].code, fac_copy_2.code, fac_copy_3.code}), 4)

        other_fac = self.env['academic.faculty'].create({'name': '%s Fakultas Lintas Copy' % TAG, 'code': 'ZFL'})
        prog_copy_2 = prog2.copy({'faculty_id': other_fac.id})
        prog_copy_3 = prog2.copy({'faculty_id': other_fac.id})
        self.assertLessEqual(len(prog_copy_2.code), 4)
        self.assertLessEqual(len(prog_copy_3.code), 4)
        self.assertEqual(len({prog2.code, copied_progs[1].code, prog_copy_2.code, prog_copy_3.code}), 4)

        b1 = self.env['campus.building'].create({'name': '%s Gedung 1' % TAG, 'code': 'ZB1', 'location': 'A'})
        b2 = self.env['campus.building'].create({'name': '%s Gedung 2' % TAG, 'code': 'ZB2', 'location': 'B'})
        copied_buildings = (b1 | b2).copy()
        self.assertEqual(len(copied_buildings), 2)

        r1 = self.env['campus.room'].create({'name': '%s Ruang 1' % TAG, 'building_id': b1.id, 'capacity': 30})
        r2 = self.env['campus.room'].create({'name': '%s Ruang 2' % TAG, 'building_id': b2.id, 'capacity': 30})
        copied_rooms = (r1 | r2).copy()
        self.assertEqual(len(copied_rooms), 2)

        subj1 = self.env['academic.subject'].create({
            'name': '%s Algoritma' % TAG, 'code': 'ZAL1', 'credits': 3,
            'program_id': self.program.id, 'term_type': 'odd',
        })
        subj2 = self.env['academic.subject'].create({
            'name': '%s Basis Data' % TAG, 'code': 'ZBD1', 'credits': 3,
            'program_id': self.program.id, 'term_type': 'odd',
        })
        copied_subjs = (subj1 | subj2).copy()
        self.assertEqual(len(copied_subjs), 2)
        second_copy = subj1.copy()
        self.assertNotEqual(second_copy.code, copied_subjs[0].code)
