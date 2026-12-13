# Campus Student Portal (`campus_portal`)

Self-service Student Portal (`/my/krs` and `/my/khs`) for **Campus Academic ERP (SIAKAD) — Odoo 19**.

## Key Responsibilities
- **Thin HTTP Adapter (`controllers/portal.py`):** Handles authentication, ownership verification (`campus_core.portal_utils.get_own_record`), CSRF protection, `int4` ID validation, and one-shot session flash messages while delegating KRS business rules to `academic.krs`.
- **Self-Service Study Plan (`/my/krs`):** Lets active students register a KRS during open registration windows, inspect live seat quotas, add/remove class schedules without time overlaps, and submit to their Academic Advisor.
- **Grades & Official PDFs (`/my/khs`):** Lists semester KHS records with pagination and serves official KRS, KHS, and cumulative Academic Transcript PDFs.

## Dependencies
- `campus_core`, `portal`
