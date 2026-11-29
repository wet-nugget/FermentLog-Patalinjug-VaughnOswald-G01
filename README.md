# FermentLog

**FermentLog** is a full-stack Django web application for home fermentation schedule and jar management. It enables home fermentation hobbyists to organize their fermentation jars, calculate brine salt and sugar ratios, monitor batch progress, and manage standard culture baselines backed by PostgreSQL / Supabase or SQLite for local testing.

## Core & Standard Features

### Batch & Jar Logger (`batches`)
- **Batch & Jar Entry Management (`/batches/`, `/batches/new/`, `/batches/<id>/`)**
  - Create, view, edit, archive/restore, and delete fermentation batches (`JarBatch`) linked to standard `FermentType` categories and `RatioTemplate` presets.
  - Enforces unique jar labels per user (`unique_user_jar_id`, case-insensitive), positive jar capacity (`0.01–100,000 mL`), bounded target duration (`0–3,650 days`), bounded salt/sugar ratios (`0–100%`), non-future start/completion dates, lifecycle status (`FERMENTING`, `COLD STORAGE`, `COMPLETED`), and completion-date rules (`BR-09`).
  - Tracks elapsed fermentation days, remaining target days, progress percentages, and recipe ingredient notes.
- **Recipe & Ratio Calculator (`/batches/calculator/`)**
  - Restricted server-side to Home Fermenter accounts (`FermenterBatchMixin`, HTTP `403` for Administrators).
  - Computes working vessel volume after headspace allowance (default 15%), brine salt weights, produce + brine salt totals, and sugar weights in grams, with clear flash feedback on valid and invalid inputs.
  - Supports loading standard ratio presets and launching a new jar batch pre-filled with the calculated values.
- **Culture & Ratio Reference Library (`/batches/categories/`)**
  - Seeded with standard fermentation baselines (`Sauerkraut`, `Kimchi`, `Hot Sauce`, `Kombucha`) and default ratio templates.
  - Administrator-only creation and editing of ferment categories and ratio presets (`BR-12`) with server-side validation and case-insensitive uniqueness checks.

### Account, Role Dashboards & Profile (`accounts`, `dashboard`)
- **Account Registration (`/accounts/signup/`)**: Validates required fields, valid email format, case-insensitive unique email, unique username, optional contact number format, and matching password confirmation with Django password hashing.
- **Session Login & Logout (`/accounts/login/`, `/accounts/logout/`)**: Authenticates users with explicit invalid-credential feedback, requires `POST` for logout, and protects private routes from anonymous access.
- **Role-Based Dashboards (`/`, `/dashboard/fermenter/`, `/dashboard/admin/`)**: Separates **Home Fermenter** (`FERMENTER`) and **Administrator** (`ADMIN`) workspaces with `RoleRequiredMixin` (`403 Forbidden` on cross-role access).
- **User Profile (`/accounts/profile/`)**: Allows logged-in users to view and edit only their own profile details (`first_name`, `last_name`, `email`, `contact_number`, `preferred_ferment`, `bio`, and `profile_photo`).

> **Role Key Note (ISS-02):** `CustomUser.Role.ADMIN` stores `"ADMIN"` in the database with the display label `"Administrator"` (rather than `"ADMINISTRATOR"` used in SDD v1.0 prose). This value is intentionally preserved to maintain compatibility with the `valid_user_role` database `CheckConstraint` and existing records; see `accounts/models.py`.

## Hardening & Security Highlights (PD3)

- **Server-Side Validation & Model Integrity:** Every core form (`JarBatchForm`, `RatioTemplateForm`, `FermentTypeForm`, `RatioCalculatorForm`) validates ranges, required fields, dates, and case-insensitive uniqueness server-side, backed by `JarBatch.clean()`, `RatioTemplate.clean()`, field validators, and database `CheckConstraint` / `UniqueConstraint` rules (`batches/migrations/0004_harden_validators_and_constraints.py`).
- **Access Control & IDOR Protection:** All core routes require authentication (`LoginRequiredMixin`), enforce role checks server-side in views (`FermenterBatchMixin`, `AdminReferenceMixin`, `RoleRequiredMixin`), and isolate batch records per owner (`OwnerBatchMixin` returns `403 Forbidden` on GET/POST for another user's jar ID). Mutating actions (create, edit, archive toggle, delete, logout) are `POST`-only with CSRF protection and confirmation pages for deletions.
- **Atomic Writes & Query Optimization:** Multi-step and mutating views (`batches/views.py`, `accounts/views.py`, `seed_demo_data.py`) run inside `transaction.atomic()` with graceful `IntegrityError` handling and Post/Redirect/Get (PRG). List and dashboard views use `select_related`, filtered `Prefetch`, and `aggregate()` counts to eliminate N+1 queries.
- **Safe Rendering & Environment Security:** Zero raw SQL queries and zero `|safe` template filters on user input. `fermentlog/settings.py` loads secrets exclusively from `.env`, defaults `DEBUG` to `False` when omitted, raises `ImproperlyConfigured` if `DEBUG=False` with a missing or `django-insecure-` `SECRET_KEY`, and enables `SECURE_CONTENT_TYPE_NOSNIFF`, `SESSION_COOKIE_HTTPONLY`, and env-gated `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE`.
- **Custom Error Pages (`403`, `404`, `500`):**
  - `templates/403.html` and `templates/404.html` render branded FermentLog recovery pages when `DEBUG=False` (and `get_object_or_404` / `SingleObjectMixin` handle missing record IDs cleanly).
  - `templates/500.html` is a standalone HTML/CSS error template with zero dependency on `base.html`, `request`, `user`, or template context processors so server errors never cascade.

## Tech Stack

- **Backend & Templates:** Python, Django 6.1.3, Django Templates, Bootstrap 5.3.3
- **Database:** PostgreSQL / Supabase (`psycopg[binary]`) or SQLite (local testing)
- **Media / Config:** Pillow, `python-dotenv`

## Local Setup

### 1. Create a Virtual Environment & Install Dependencies
```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS / Linux:
source venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure Database Environment

#### Option A: PostgreSQL / Supabase (Production / Primary Setup)
1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Fill in your `SECRET_KEY`, `DEBUG` (`True` for local development, `False` for production with a non-`django-insecure-` key), and PostgreSQL / Supabase credentials (`DB_ENGINE=django.db.backends.postgresql`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_SSLMODE`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`).

#### Option B: SQLite Setup (For Local Testing Without Supabase)
If you want to run or test FermentLog locally without connecting to Supabase/PostgreSQL:
1. Copy `.env.example` to `.env` (or edit your existing `.env`).
2. Comment out the PostgreSQL `DB_*` variables and enable the SQLite variables at the bottom of `.env`:
   ```env
   DB_ENGINE=django.db.backends.sqlite3
   DB_NAME=db.sqlite3
   ```
   *(Alternatively, override for the current terminal session only using environment variables shown in Step 4 below.)*
3. Note: `*.sqlite3`, `db.sqlite3`, and `.env` are listed in `.gitignore` so local databases and secrets are never committed.

### 3. Apply Migrations, Seed Demo Data & Run Server
```bash
python manage.py migrate
python manage.py seed_demo_data
python manage.py runserver
```
The `seed_demo_data` command creates sample batches and two test accounts:
- **Administrator:** `benchadmin` (`admin@fermentlog.test`) / `BrineAdmin!2026`
- **Home Fermenter:** `krautkeeper` (`kraut@fermentlog.test`) / `BrineBatch!2026`

### 4. Run Automated Tests

FermentLog includes **51 automated Django tests** (`batches`: 28, `accounts`: 16, `dashboard`: 7) covering authentication, validation, business rules, IDOR/role security, POST-only mutations, custom 404/500 error pages, FK integrity, XSS escaping, and dashboard N+1 query regression checks.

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

*(Optionally run `python manage.py check` to confirm zero Django system check warnings.)*
