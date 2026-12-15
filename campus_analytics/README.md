# Campus Analytics & Executive Dashboard (`campus_analytics`)

Interactive OWL 2 executive dashboard for the Campus Academic ERP suite (Odoo 19).

## Features

- **Filterable Executive View**: Filter all KPIs, charts, and watchlists by Academic Year, Faculty, and Study Program.
- **Core Academic KPIs & Charts**:
  - Active Students & breakdown by Study Program
  - Average CGPA & CGPA Distribution Bands (`< 2.00 Probation`, `2.00–2.74`, `2.75–3.49`, `>= 3.50 Cum Laude`)
  - KRS Approval Rate & Workflow Status Distribution
  - Class Room Occupancy (`>= 85%` near-full watchlist) & Lecturer Teaching Load (Top 8)
- **Optional Cross-Module Integration** (zero hard dependency):
  - Automatically displays **PMB Admission Funnel** when `campus_pmb` is installed and readable by the user.
  - Automatically displays **Thesis Lifecycle & Average Progress** when `campus_thesis` is installed and readable by the user.
- **Interactive Drill-Down**: Clicking any KPI card or watchlist item opens the corresponding filtered Odoo list view.

## Security & Jurisdiction

- Standalone top-level App (**Campus Dashboard**) and RPC service (`campus.analytics.dashboard.get_dashboard_data`) are restricted to **Campus Administrators** and **Academic Staff**.
- All ORM queries execute under the caller's own permissions (no blanket `sudo()`), so faculty/program jurisdiction rules from `campus_employees` automatically scope dashboard figures.
