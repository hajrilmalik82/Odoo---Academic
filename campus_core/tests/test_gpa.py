from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .common import CampusCommon


@tagged('post_install', '-at_install')
class TestGpa(CampusCommon):
    """How a term GPA and a CGPA are built, and what must not count."""

    def _locked_krs_with_khs(self, year=None, schedules=None):
        """Walk a study plan all the way to Locked and return it with its KHS.

        Goes through the real buttons rather than writing `state`: the state
        machine refuses a direct jump, and locking is what generates the KHS.
        """
        year = year or self.year
        krs = self._make_krs(year=year, schedules=schedules)
        krs.action_submit()
        krs.action_approve()
        krs.action_lock()
        khs = self.env['academic.khs'].search([
            ('student_id', '=', self.student.id),
            ('academic_year_id', '=', year.id),
        ], limit=1)
        return krs, khs

    def test_ungraded_lines_do_not_sink_the_cgpa(self):
        """Locking a KRS generates an empty KHS; it must not read as all E.

        A Float grade defaults to 0.0, which converts to an E worth 0 points, so
        counting ungraded lines dropped the student's CGPA the moment their plan
        was locked and cut next term's credit limit with it.
        """
        self.student.invalidate_recordset()
        cgpa_before = self.student.cgpa
        _krs, khs = self._locked_krs_with_khs()
        self.student.invalidate_recordset()

        self.assertTrue(khs.line_ids, "locking should generate the grade lines")
        self.assertFalse(any(khs.line_ids.mapped('is_graded')))
        self.assertEqual(khs.graded_credits, 0)
        self.assertEqual(khs.term_gpa, 0.0)
        self.assertGreater(khs.total_credits, 0, "credits taken are still shown")
        self.assertEqual(self.student.cgpa, cgpa_before, "CGPA must not move")

    def test_grading_a_line_marks_it_graded(self):
        _krs, khs = self._locked_krs_with_khs()
        line = khs.line_ids[0]
        line.write({'numeric_grade': 85.0})
        self.assertTrue(line.is_graded)
        self.assertEqual(line.letter_grade, 'A')
        self.assertEqual(line.grade_points, 4.0)
        self.assertEqual(khs.graded_credits, line.credits)
        self.assertEqual(khs.term_gpa, 4.0)

    def test_retake_counts_once_with_the_better_grade(self):
        """A repeat replaces the earlier attempt instead of joining it."""
        _krs, khs = self._locked_krs_with_khs()
        failed = khs.line_ids[0]
        failed.write({'numeric_grade': 20.0})
        self.assertEqual(failed.letter_grade, 'E')

        # The retake gets its own study plan rather than a bare KHS: a KHS may
        # only exist where an approved KRS does, which academic.khs enforces.
        _retake_krs, retake_khs = self._locked_krs_with_khs(
            year=self.year_retake, schedules=self.schedule_retake,
        )
        retake_khs.line_ids[0].write({'numeric_grade': 90.0})
        self.student.invalidate_recordset()

        recognised = self.student._recognised_khs_lines()
        subject_ids = [line.subject_id.id for line in recognised]
        self.assertEqual(
            subject_ids.count(failed.subject_id.id), 1,
            "a repeated subject must appear once",
        )
        self.assertEqual(self.student.cgpa, 4.0)
        self.assertEqual(self.student.graded_credits, failed.subject_id.credits)
        self.assertTrue(retake_khs.exists())

    def test_earned_credits_exclude_failures(self):
        _krs, khs = self._locked_krs_with_khs()
        khs.line_ids[0].write({'numeric_grade': 20.0})
        self.student.invalidate_recordset()
        self.assertGreater(self.student.graded_credits, 0)
        self.assertEqual(
            self.student.earned_credits, 0,
            "a failed subject is graded but not earned",
        )

    def test_khs_needs_an_approved_krs(self):
        with self.assertRaises(ValidationError):
            self.env['academic.khs'].create({
                'student_id': self.student.id,
                'academic_year_id': self.year_next.id,
            })

    def test_credits_are_a_snapshot(self):
        """Editing a subject's SKS must not rewrite plans already locked."""
        krs, khs = self._locked_krs_with_khs()
        before_krs = krs.total_credits
        before_khs = khs.line_ids[0].credits
        self.subject_a.credits = 1
        krs.invalidate_recordset()
        khs.invalidate_recordset()
        self.assertEqual(krs.total_credits, before_krs)
        self.assertEqual(khs.line_ids[0].credits, before_khs)

    def test_creating_khs_line_with_zero_grade_marks_it_graded(self):
        krs, khs = self._locked_krs_with_khs()
        line = self.env['academic.khs.line'].create({
            'khs_id': khs.id,
            'subject_id': self.subject_b.id,
            'numeric_grade': 0.0,
        })
        self.assertTrue(line.is_graded)
        self.assertEqual(line.letter_grade, 'E')

    def test_clearing_numeric_grade_does_not_mark_line_graded(self):
        _krs, khs = self._locked_krs_with_khs()
        line = khs.line_ids[0]
        self.assertFalse(line.is_graded)

        for empty_val in (False, None):
            payload = {'numeric_grade': empty_val}
            line.write(payload)
            self.assertNotIn('is_graded', payload, "write() must not mutate caller vals")
            self.assertFalse(line.is_graded)
            self.assertEqual(line.letter_grade, '')
            self.assertEqual(khs.graded_credits, 0)

        line.write({'numeric_grade': 0.0})
        self.assertTrue(line.is_graded)
        self.assertEqual(line.letter_grade, 'E')

    def test_out_of_bounds_grade_and_locked_khs_are_rejected(self):
        _krs, khs = self._locked_krs_with_khs()
        line = khs.line_ids[0]
        for bad_score in (-1.0, 100.5):
            with mute_logger('odoo.sql_db'), self.assertRaises(IntegrityError), self.env.cr.savepoint():
                line.write({'numeric_grade': bad_score})
                line.flush_recordset()

        khs.action_lock_khs()
        staff_user = self.env['res.users'].create({
            'name': 'ZZTEST Staf Locked KHS',
            'login': 'zz.staf.locked.khs.test',
            'group_ids': [Command.set([
                self.env.ref('base.group_user').id,
                self.env.ref('campus_core.group_campus_academic_staff').id,
            ])],
        })
        if 'campus.jurisdiction' in self.env:
            staff_emp = self.env['hr.employee'].create({
                'name': 'ZZTEST Staf Locked KHS Emp',
                'academic_role': 'academic',
                'user_id': staff_user.id,
            })
            self.env['campus.jurisdiction'].create({
                'employee_id': staff_emp.id,
                'scope': 'academic',
                'all_faculties': True,
                'all_programs': True,
            })
        with self.assertRaises(ValidationError):
            line.with_user(staff_user).write({'numeric_grade': 90.0})
