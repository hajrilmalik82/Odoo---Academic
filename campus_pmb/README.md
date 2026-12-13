# Campus Admissions / PMB (`campus_pmb`)

New Student Admissions (Penerimaan Mahasiswa Baru) workflow, fee/document verification, public REST API, and student onboarding for **Odoo 19**.

## Key Responsibilities
- **Admissions Workflow (`campus.admission`):** Tracks applicants from `draft` → `submitted` → `document_review` → `accepted` → `registered` (or `rejected`), guarded by an unforgeable per-process state transition token.
- **Configurable Fees & Document Checklists:** Supports per-track (`regular`, `scholarship`, `transfer`) and per-programme fee matrices (`campus.admission.fee`) plus mandatory/optional document checklists (`campus.admission.document`).
- **Concurrency-Safe NIM & Portal Provisioning (`admission_registration.py`):** Serializes concurrent registrations via `FOR UPDATE NOWAIT` and PostgreSQL `pg_advisory_xact_lock` (per NIM sequence and per applicant email), then provisions student partners and `auth_signup` portal accounts.
- **Hardened Public REST API (`controllers/main.py`):** Exposes `/api/admission/options` and `/api/admission/submit` with fail-closed CORS allowlist (`campus_pmb.cors_origin`), strict `application/json`, 16 KB payload limit, `int4`/NUL-byte validation, and per-IP rate limiting.

## Dependencies
- `campus_core`, `campus_employees`, `auth_signup`, `portal`
