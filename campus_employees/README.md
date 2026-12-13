# Campus Employees (`campus_employees`)

Academic personnel, lecturer profiles, and row-level jurisdiction management for the **Campus Academic ERP (SIAKAD) — Odoo 19** suite.

## Key Responsibilities
- **Academic Roles & Group Sync (`hr_employee_role_sync.py`):** Maps `hr.employee.academic_role` (`lecturer`, `academic`, plus `pmb` via `campus_pmb`) to campus security groups using Odoo 19's `res.groups.all_implied_ids` closure.
- **Row-Level Jurisdiction (`campus.jurisdiction` & `res.users`):** Overrides `res.users._campus_*_domain()` hooks from `campus_core` to enforce per-faculty and per-programme access across `res.partner`, `academic.krs`, `academic.krs.line`, `academic.khs`, and `academic.khs.line`.
- **Public Directory Routing (`hr_employee_public.py`):** Routes non-HR Lecturers and Academic Staff to the read-only `hr.employee.public` directory, while HR Officers and Campus Administrators manage full `hr.employee` records.
- **Move/Archive/Delete Guards (`hr_employee_move_guard.py`):** Blocks transferring, archiving, or deleting lecturers who still hold active teaching schedules, upcoming sessions, institutional posts (Dean/Head of Programme), or active advisees.
- **HR Chatter Isolation (`hr_employee_chatter_security.py`):** Masks colleague HR chatter, activities, followers, and attachments on `read()`, `web_read()`, and `export_data()` for non-HR campus users.

## Dependencies
- `campus_core`, `hr`
