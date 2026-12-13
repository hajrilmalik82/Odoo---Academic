# Campus Website (`campus_website`)

Production public website layout, bilingual (`en_US` / `id_ID`) guide homepage, and install-time website setup for **Campus Academic ERP (SIAKAD) — Odoo 19**.

## Key Responsibilities
- **Production Layout (`views/website_layout_core.xml`):** Customizes the footer copyright bar with `priority="20"` while preserving `portal.footer_language_selector`, `data-name="Copyright"`, and Website Builder compatibility.
- **Interactive SIAKAD Guide (`views/website_homepage_*.xml`):** Modular documentation tabs covering `campus_core`, `campus_employees`, `campus_pmb`, `campus_portal`, and `campus_thesis`, keeping Website Builder `oe_structure` drop zones intact.
- **Install & Uninstall Hooks (`__init__.py`):** Marks website configurator done, activates Indonesian (`id_ID`) as an optional secondary language without changing the default `en_US`, and localizes the `/` menu (`Guide` / `Panduan`) with safe restoration on uninstall.

## Dependencies
- `campus_core`, `website`
