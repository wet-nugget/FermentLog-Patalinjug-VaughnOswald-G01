# FermentLog

**FermentLog** is a full-stack Django web application for home fermentation schedule and jar management, deployed live on **Render** and backed by **Supabase (PostgreSQL)**. It enables home fermentation hobbyists to organize fermentation jars, calculate headspace-adjusted brine salt and sugar ratios, follow auto-generated maintenance schedules, log pH and tasting inspections, and review batch outcome reports.

## Live Deployment & Test Accounts

- **Live Deployment Link:** [https://fermentlog.onrender.com/](https://fermentlog.onrender.com/)
- **GitHub Repository:** [https://github.com/wet-nugget/FermentLog-Patalinjug-VaughnOswald-G01](https://github.com/wet-nugget/FermentLog-Patalinjug-VaughnOswald-G01)
- **Final SDD (PDF):** [`docs/FermentLog-Patalinjug-VaughnOswald-G01-SDD.pdf`](docs/FermentLog-Patalinjug-VaughnOswald-G01-SDD.pdf)

> **Note:** Render's free-tier web service sleeps after inactivity. If the site was idle, the first page load may take 30–50 seconds to wake.

### Demo Test Accounts (Seeded Automatically)

| Role | Username | Email | Password |
| --- | --- | --- | --- |
| **Administrator** | `benchadmin` | `admin@fermentlog.test` | `BrineAdmin!2026` |
| **Home Fermenter** | `krautkeeper` | `kraut@fermentlog.test` | `BrineBatch!2026` |

*(Demo accounts and sample batches are idempotently created by `python manage.py seed_demo_data`.)*

---

## Core & Standard Features

### Batch, Schedule & Inspection Management (`batches`)
- **Batch & Jar Logger (`/batches/`, `/batches/new/`, `/batches/<id>/`)**
  - Create, inspect, search/filter, edit, archive/restore, and delete fermentation batches (`JarBatch`) linked to standard `FermentType` categories and `RatioTemplate` presets.
  - Enforces unique jar labels per user (`unique_user_jar_id`, case-insensitive), positive jar capacity (`0.01–100,000 mL`), bounded target duration (`0–3,650 days`), bounded salt/sugar ratios (`0–100%`), non-future start/completion dates, lifecycle status (`FERMENTING`, `COLD STORAGE`, `COMPLETED`), and completion-date rules (`BR-09`).
  - Tracks elapsed fermentation days, remaining target days, visual maturity progress bars, and recipe ingredient notes.
- **Recipe & Ratio Calculator (`/batches/calculator/`)**
  - Restricted server-side to Home Fermenter accounts (`FermenterBatchMixin`, HTTP `403` for Administrators).
  - Computes working vessel volume after headspace allowance (default 15%), brine salt weights, produce + brine salt totals, and sugar weights in grams, with one-click pre-filled batch creation.
- **Culture & Ratio Reference Library (`/batches/categories/`)**
  - Seeded with standard fermentation baselines (`Sauerkraut`, `Kimchi`, `Hot Sauce`, `Kombucha`) and default ratio presets.
  - Administrator-only creation and editing of ferment categories and ratio presets (`BR-12`) with server-side validation and case-insensitive uniqueness checks.
- **Automated Maintenance Scheduler & Alerts (`/batches/tasks/`, `/dashboard/fermenter/`)**
  - Auto-generates ferment-specific maintenance tasks (e.g., CO₂ burping, SCOBY health checks, cold-storage maturity checks) when a batch is logged, safely refreshes pending tasks when schedule fields change (preserving completed and manual tasks), and supports custom tasks and `POST`-only completion toggles.
  - Surfaces overdue, due-today, and ready-to-transition batch alerts on **Fermenter Station**.
- **Taste & Inspection Logging (`/batches/<id>/inspections/new/`)**
  - Records pH readings (`0.00–14.00`), flavor profiles, visual notes, and bottling dates with optional atomic completion of the parent `JarBatch` (`BR-09`).
- **Batch Summary Reports (`/batches/reports/`)**
  - Computes owner-scoped completion rate, average fermentation duration, average pH, task adherence rate, per-category performance breakdown, and sensory flavor profile distribution.

### Account, Role Dashboards & UI Polish (`accounts`, `dashboard`, `static`)
- **Account Registration (`/accounts/signup/`)**: Validates required fields, valid email format, case-insensitive unique email, unique username, optional contact number format, and matching password confirmation with Django password hashing.
- **Session Login, Logout & Password Management (`/accounts/login/`, `/accounts/logout/`, `/accounts/password-change/`, `/accounts/password-reset/`)**: Session-based authentication, `POST`-only logout, authenticated password change, and token-based password reset (uses SMTP when `EMAIL_HOST` is configured, with a safe console backend fallback).
- **Role-Based Dashboards (`/`, `/dashboard/fermenter/`, `/dashboard/admin/`)**: Separates **Home Fermenter** (`FERMENTER`) and **Administrator** (`ADMIN`) workspaces with `RoleRequiredMixin` (`403 Forbidden` on cross-role access) and query-optimized live metrics.
- **User Profile (`/accounts/profile/`)**: Self-scoped profile viewing and editing (`first_name`, `last_name`, `email`, `contact_number`, `preferred_ferment`, `bio`, `profile_photo`).
- **Production Hardening & UX Polish**: Custom `403`/`404`/`500` templates (standalone `500.html`), zero `|safe` filters on user input, `transaction.atomic()` writes, FermentLog SVG/PNG brand icons, pre-paint dark/light theme persistence, route-aware loading skeletons (`static/js/navigation.js`), dismissible alerts, and print-friendly detail/report styles.

> **Role Key Note (ISS-02):** `CustomUser.Role.ADMIN` stores `"ADMIN"` in the database with the display label `"Administrator"`. This value is intentionally preserved to maintain compatibility with the `valid_user_role` database `CheckConstraint` and existing records; see [`accounts/models.py`](accounts/models.py).

---

## Tech Stack

- **Backend & Templates:** Python 3.14, Django 6.1.3, Django Templates, Bootstrap 5.3.3
- **Database:** PostgreSQL / Supabase (`psycopg[binary]`, `dj-database-url`) or SQLite (local testing)
- **Production Serving:** Gunicorn, WhiteNoise (`CompressedManifestStaticFilesStorage`), Render Web Service
- **Media / Config:** Pillow, `python-dotenv`

---

## Deployment Steps (Render + Supabase)

1. **Provision Supabase PostgreSQL**
   - Create a Supabase project and obtain the **Session Pooler** connection URI (`aws-0-<region>.pooler.supabase.com:5432`, IPv4-compatible for Render free tier) along with `SUPABASE_URL` and `SUPABASE_ANON_KEY`.
2. **Configure Render Web Service (`main` branch)**
   - Connect `wet-nugget/FermentLog-Patalinjug-VaughnOswald-G01` to a Render Python Web Service deploying from `main` (configured via [`render.yaml`](render.yaml) and [`build.sh`](build.sh)):
     - **Build Command:** `./build.sh` (installs `requirements.txt`, runs `collectstatic --no-input`, applies `migrate`, and runs idempotent `seed_demo_data`)
     - **Start Command:** `gunicorn fermentlog.wsgi:application --workers 2 --threads 4 --timeout 60`
     - **Health Check Path:** `/accounts/login/`
3. **Set Production Environment Variables on Render**
   - `DEBUG=False`
   - `SECRET_KEY` (generated 50+ character key, never `django-insecure-...`)
   - `DATABASE_URL` (Supabase Session Pooler URI)
   - `DB_ENGINE=django.db.backends.postgresql`
   - `DB_SSLMODE=require`
   - `SECURE_SSL_REDIRECT=True`
   - `ALLOWED_HOSTS=fermentlog.onrender.com` (Render's `RENDER_EXTERNAL_HOSTNAME` is also appended automatically)
   - `CSRF_TRUSTED_ORIGINS=https://fermentlog.onrender.com`
   - `SUPABASE_URL` & `SUPABASE_ANON_KEY`
4. **Verify in Incognito Browser**
   - Confirm HTTPS access at `https://fermentlog.onrender.com/`, WhiteNoise-hashed static assets, login for both `benchadmin` and `krautkeeper`, full CRUD/calculator/task/inspection/report flows, and custom `404.html` on unknown routes.

---

## Local Setup & Automated Tests

### 1. Create Virtual Environment & Install Dependencies
```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS / Linux:
source venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure Database Environment
Copy `.env.example` to `.env` and configure either:
- **PostgreSQL / Supabase:** set `DATABASE_URL` (or `DB_ENGINE=django.db.backends.postgresql`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_SSLMODE`).
- **Local SQLite Testing:** set `DB_ENGINE=django.db.backends.sqlite3` and `DB_NAME=db.sqlite3`.

### 3. Apply Migrations, Seed Demo Data & Run Server
```bash
python manage.py migrate
python manage.py seed_demo_data
python manage.py runserver
```

### 4. Run Automated Tests

FermentLog includes **72 automated Django tests** (`accounts`, `batches`, `dashboard`) covering authentication, password change/reset, batch/task/inspection validation, business rules, IDOR/role security, `POST`-only mutations, custom `404`/`500` error pages, FK integrity, XSS escaping, N+1 query regression checks, and Render/WhiteNoise deployment readiness.

#### With PostgreSQL / Supabase (configured in `.env`)
```bash
python manage.py test -v 2
```

#### With In-Memory SQLite (offline / fast local run without modifying `.env`)
**Windows PowerShell:**
```powershell
$env:DB_ENGINE="django.db.backends.sqlite3"
$env:DB_NAME=":memory:"
python manage.py test -v 2
```

**macOS / Linux:**
```bash
DB_ENGINE=django.db.backends.sqlite3 DB_NAME=":memory:" python manage.py test -v 2
```

*(Optionally run `python manage.py check` and `python manage.py makemigrations --check --dry-run` to confirm zero warnings or pending migrations.)*

---

## Documentation Archive

- **Final Software Design Document (PD4):** [`docs/FermentLog-Patalinjug-VaughnOswald-G01-SDD.pdf`](docs/FermentLog-Patalinjug-VaughnOswald-G01-SDD.pdf)
- **PD4 Checkpoint Progress Report:** [`docs/FermentLog-Patalinjug-VaughnOswald-G01-Progress.pdf`](docs/FermentLog-Patalinjug-VaughnOswald-G01-Progress.pdf)
- **PD3 Hardening Report:** [`docs/FermentLog-Patalinjug-VaughnOswald-G01-PD3.pdf`](docs/FermentLog-Patalinjug-VaughnOswald-G01-PD3.pdf)
- **PD2 Core Feature Report:** [`docs/FermentLog-Patalinjug-VaughnOswald-G1-PD2.pdf`](docs/FermentLog-Patalinjug-VaughnOswald-G1-PD2.pdf)
