# Campus Portfolio Demo (`campus_portfolio_demo`)

> **Demo / Showcase Only — Do NOT install on production databases.**

Optional portfolio showcase overlay for **Campus Academic ERP (SIAKAD) — Odoo 19**.

## Key Responsibilities
- **Fail-Closed Demo Login Panel (`views/portfolio_login_templates.xml`):** Only renders when all three system parameters (`campus_portfolio_demo.show_demo_login`, `demo_login_email`, `demo_login_password`) are explicitly configured.
- **Odoo 19 Native `Interaction` JS (`static/src/js/portfolio_demo.js`):** Uses `@web/public/interaction` and `public.interactions` registry with full `registerCleanup()` support for Website Builder compatibility and `web.user_switch` handling.
- **Portfolio Footer Overlay (`views/portfolio_footer_templates.xml`):** Adds developer showcase links while keeping the production `campus_website` module completely clean of demo credentials.

## Dependencies
- `campus_core`, `campus_website`
