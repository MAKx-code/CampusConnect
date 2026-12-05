# CampusConnect

> **Your Campus. Your People. Your Opportunities.**

CampusConnect is a **verified, campus-exclusive social networking and collaboration platform**. Every member is verified against their institution's official registry before gaining access. Each campus is a private, isolated community.

---

## Stack

| Layer | Technology |
|---|---|
| Web framework | Flask 3 (Python) — application factory pattern, blueprints |
| ORM | Flask-SQLAlchemy 3 + SQLAlchemy 2 |
| Migrations | Flask-Migrate (Alembic) |
| Auth | Flask-Login |
| Email | Flask-Mail (Mailtrap in development) |
| Rate limiting | Flask-Limiter |
| Forms / CSRF | Flask-WTF + WTForms |
| Image validation | Pillow |
| Database | SQLite (development) → PostgreSQL-ready schema |
| Frontend | Jinja2 server-rendered templates, vanilla JS |
| Landing visuals | Three.js + GSAP / ScrollTrigger |
| PWA | Service Worker + Web App Manifest |

---

## Project Structure

> **Abbreviated overview** — the full source tree is larger. Only primary directories and key files are shown.

```
campusconnect/
├── app/
│   ├── __init__.py              # Application factory: create_app()
│   ├── extensions.py            # db, login_manager, mail, limiter, migrate
│   ├── config.py                # DevelopmentConfig, ProductionConfig, TestingConfig
│   ├── cli.py                   # flask cleanup command
│   │
│   ├── blueprints/
│   │   ├── admin/               # Platform Admin dashboard and institution management
│   │   ├── auth/                # Registration, OTP, login, onboarding, account lifecycle
│   │   ├── discover/            # Student and faculty discovery (M5)
│   │   ├── principal/           # Principal dashboard, HOD appointments, faculty approvals
│   │   ├── profile/             # Profile view, edit, photo upload/serve (M5)
│   │   └── public/              # Landing page, college request form, offline fallback
│   │
│   ├── models/
│   │   ├── institution.py       # Institution, InstitutionalUnit, Department
│   │   ├── user.py              # User, AccountStatus
│   │   ├── registry.py          # StudentRegistry, FacultyRegistry, ImportHistory
│   │   ├── otp.py               # OTPRecord, PasswordResetToken
│   │   ├── rbac.py              # Role, Permission, RolePermission, RoleAppointment, AppointmentPermissionGrant
│   │   ├── profile.py           # StudentProfile, FacultyProfile, ProfileVisibility (M5)
│   │   ├── audit.py             # AuditLog
│   │   ├── college_request.py   # CollegeRequest
│   │   ├── principal_invitation.py  # PrincipalInvitation
│   │   └── account_deletion.py  # AccountDeletionRequest
│   │
│   ├── services/
│   │   ├── auth_service.py      # Registration, OTP, login, password reset
│   │   ├── rbac_service.py      # Appointments, permissions, decorators, require_active_user
│   │   ├── profile_service.py   # Profile CRUD, photo validation, build_profile_view (M5)
│   │   ├── discover_service.py  # Discovery queries with in-query visibility gating (M5)
│   │   ├── institution_service.py  # Institution and unit management
│   │   └── audit_service.py     # Audit log recording
│   │
│   ├── static/
│   │   ├── css/                 # design-system.css, components.css
│   │   ├── js/
│   │   │   ├── landing/         # Three.js + GSAP scene
│   │   │   └── sw.js            # Service Worker
│   │   ├── icons/               # PWA icons (192 px, 512 px, maskable)
│   │   └── manifest.json        # PWA manifest
│   │
│   └── templates/               # Jinja2 templates (per-blueprint subdirectories)
│
├── migrations/                  # Alembic migration chain (M2–M10)
│   └── versions/
│       ├── 484ba38f1698_milestone_2_institutional_architecture.py
│       ├── 5d63a1e080e8_milestone_3_auth_and_verification.py
│       ├── a1b2c3d4e5f6_milestone_4_rbac_and_account_lifecycle.py
│       ├── 9916239bab52_milestone_5_profiles_and_discovery.py
│       ├── 0a093fb62737_milestone_6_connections_messaging_.py
│       ├── 2bb8507b7681_milestone_7_team_rooms.py
│       ├── 3f9a1b2c4d5e_milestone_8_campus_activity.py
│       ├── a9b2c3d4e5f6_milestone_9_admin_support.py
│       └── b1c2d3e4f5a6_milestone_10_onboarding_pwa.py
│
├── seed/                        # Fictional development seed data scripts
│   ├── seed_milestone2.py
│   ├── seed_milestone3.py
│   ├── seed_milestone4.py
│   └── seed_milestone5.py
│
├── tests/                       # Pytest test suite (788 tests across M1–M11)
│   ├── test_milestone1.py                # 47 tests
│   ├── test_milestone2.py                # 77 tests
│   ├── test_milestone3.py                # 173 tests
│   ├── test_milestone4.py                # 55 tests
│   ├── test_milestone5.py                # 52 tests
│   ├── test_milestone6.py                # 89 tests (67 original + 17 security + 3 route + 2 null/multi-unit)
│   ├── test_milestone7.py                # 65 tests (57 original + 8 review corrections)
│   ├── test_milestone8.py                # 65 tests
│   ├── test_milestone9.py                # 83 tests (67 original + 16 post-approval correction/security tests)
│   ├── test_milestone10.py               # 46 tests (40 original + 6 multi-role/skip regression)
│   ├── test_milestone11_security.py      # 29 security verification tests (M11)
│   └── test_milestone11_performance.py   # 7 performance verification tests (M11)
│
├── uploads/                     # User-uploaded files (outside app package; excluded from git)
│   └── .gitkeep
├── .env.example                 # Environment variable template (copy to .env)
├── .gitignore
├── requirements.txt
├── run.py                       # Development server entry point
├── campusconnect-plan.md        # Master technical plan and milestone records
└── README.md
```

---

## Architecture Notes

- **Application factory:** `create_app(config_name)` in [`app/__init__.py`](app/__init__.py).
- **Primary keys:** All tables in all migrations use `uuid.uuid4()` (36-char string). No integer IDs anywhere.
- **RBAC:** Server-side only. `role_appointments` is the sole source of truth — no `user_roles` table. The `require_active_user` decorator issues a fresh database read of `account_status` on every protected request.
- **Production guard:** `ProductionConfig.__init__()` raises `RuntimeError` if `SECRET_KEY` or `OTP_PEPPER` starts with `CHANGEME-` when started with `FLASK_ENV=production`.
- **Campus boundary:** Every query is scoped to `unit_id`. Cross-campus data access is architecturally prevented.
- **OTP security:** All OTPs are stored as `HMAC-SHA256(key=OTP_PEPPER, msg=otp_plaintext)`. Never stored in plaintext, never in logs, never in API responses.
- **Profile visibility:** Controlled at query level for discovery (private fields excluded from search results before pagination), and again at projection level in `build_profile_view` / `build_card_view`.
- **Photo security:** `Cache-Control: no-store` on all photo responses; unit boundary, `visibility_photo`, and owner `ACTIVE` status enforced before serving.

---

## PWA Notes (v1)

The initial PWA supports exactly:
1. **Installability** — `manifest.json` + deferred `beforeinstallprompt`
2. **Cached static assets** — CSS, JS, icons served cache-first after first load
3. **Offline fallback page** — `/offline.html` shown when navigation fails offline

**What the PWA does NOT cache:** authenticated pages, API responses, or any private campus data.

---

## Setup

### Prerequisites

- Python 3.10+
- pip

### 1. Clone and create virtual environment

```bash
git clone <repo-url> campusconnect
cd campusconnect
python -m venv venv
# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment

```bash
cp .env.example .env
```

Edit `.env` and set at minimum:

| Variable | Description |
|---|---|
| `SECRET_KEY` | High-entropy random string. **Required** before any non-local deployment. |
| `OTP_PEPPER` | Separate high-entropy secret for OTP HMAC. **Must differ from `SECRET_KEY`**. Required before deployment. |
| `DATABASE_URL` | SQLite path for development; PostgreSQL URL for production. |
| `MAIL_USERNAME` | Mailtrap SMTP username (development). |
| `MAIL_PASSWORD` | Mailtrap SMTP password (development). |

> ⚠️ **Never deploy with `CHANGEME-` prefixed secrets.** The app will raise `RuntimeError` at startup in production if these are not replaced.

### 4. Apply existing migrations

> ⚠️ **Do NOT run `flask db init` or generate a new initial migration.** The project already contains a complete Alembic migration chain. Running `flask db init` would overwrite the `migrations/` directory and destroy the existing migration history.

Apply all existing migrations to create the database schema:

```bash
flask db upgrade
```

This runs all migrations in sequence:

```
M2:  484ba38f1698  institutional architecture
M3:  5d63a1e080e8  auth and verification
M4:  a1b2c3d4e5f6  RBAC and account lifecycle
M5:  9916239bab52  profiles and discovery
M6:  0a093fb62737  connections and messaging
M7:  2bb8507b7681  team rooms
M8:  3f9a1b2c4d5e  campus activity
M9:  a9b2c3d4e5f6  administration and support
M10: b1c2d3e4f5a6  onboarding and PWA          ← current head
```

After upgrade, verify the head:

```bash
flask db current
# Expected output: b1c2d3e4f5a6 (head)
```

### 5. (Optional) Load fictional seed data

```bash
python seed/seed_milestone2.py
python seed/seed_milestone3.py
python seed/seed_milestone4.py
python seed/seed_milestone5.py
```

> All seed records are clearly labelled as fictional test data. They do not represent real Brindavan College of Engineering students or faculty.

### 6. Run development server

```bash
python run.py
```

Server starts at `http://127.0.0.1:5000`.

---

## Running Tests

```bash
pytest tests/
```

All twelve test files run as a single suite (788 tests total):

```
tests/test_milestone1.py                 47 tests
tests/test_milestone2.py                 77 tests
tests/test_milestone3.py                173 tests
tests/test_milestone4.py                 55 tests
tests/test_milestone5.py                 52 tests
tests/test_milestone6.py                 89 tests  (67 + 17 security + 3 route + 2 null/multi-unit)
tests/test_milestone7.py                 65 tests  (57 + 8 review corrections)
tests/test_milestone8.py                 65 tests
tests/test_milestone9.py                 83 tests  (67 + 16 post-approval corrections/security)
tests/test_milestone10.py                46 tests  (40 + 6 multi-role/skip regression)
tests/test_milestone11_security.py       29 tests  (M11 security verification)
tests/test_milestone11_performance.py     7 tests  (M11 performance verification)
─────────────────────────────────────────────────
Total                                   788 tests
```

Expected result: `788 passed` (no failures; some `LegacyAPIWarning` from SQLAlchemy in test helpers and a pytest plugin advisory are expected and non-fatal).

To run only a specific milestone:

```bash
pytest tests/test_milestone10.py -v
pytest tests/test_milestone11_security.py -v -s
pytest tests/test_milestone11_performance.py -v -s
```

---

## Environment Variables Reference

| Variable | Default | Description |
|---|---|---|
| `FLASK_ENV` | `development` | `development` or `production` |
| `SECRET_KEY` | `CHANGEME-...` | Flask session signing key |
| `OTP_PEPPER` | `CHANGEME-...` | HMAC key for OTP hashing |
| `DATABASE_URL` | `sqlite:///campusconnect.db` | SQLAlchemy database URI |
| `MAIL_SERVER` | `sandbox.smtp.mailtrap.io` | SMTP host |
| `MAIL_PORT` | `587` | SMTP port |
| `MAIL_USE_TLS` | `true` | Enable STARTTLS |
| `MAIL_USERNAME` | — | SMTP username |
| `MAIL_PASSWORD` | — | SMTP password |
| `MAIL_DEFAULT_SENDER` | `noreply@campusconnect.in` | From address |
| `OTP_EXPIRY_SECONDS` | `300` | OTP validity window (must be < `CLAIM_TTL_SECONDS`) |
| `MAX_OTP_ATTEMPTS` | `5` | Max incorrect OTP attempts before lockout |
| `RESEND_COOLDOWN_SECONDS` | `60` | Minimum gap between OTP resend requests |
| `CLAIM_TTL_SECONDS` | `600` | Registry claim TTL (must be > `OTP_EXPIRY_SECONDS`) |
| `UPLOAD_FOLDER` | `uploads` | Path to uploads directory (relative to project root) |
| `MAX_UPLOAD_SIZE_MB` | `5` | Maximum file upload size in megabytes |
| `CLEANUP_INTERVAL_SECONDS` | `600` | Interval for expired-claim background cleanup |

---

## Development Milestones

| Milestone | Status | Description |
|---|---|---|
| 1 — Foundation | ✅ Complete | Project structure, config, design system, landing page, PWA baseline |
| 2 — Institutional Architecture | ✅ Complete | Institutions, units, departments, college requests, Platform Admin |
| 3 — Authentication | ✅ Complete | Registration, OTP, login, password reset, seed data |
| 4 — RBAC | ✅ Complete | Roles, permissions, appointments, HOD delegation, succession |
| 5 — Profiles & Discovery | ✅ Complete | Student/faculty profiles, discovery, privacy, photo upload |
| 6 — Connections & Messaging | ✅ Complete | Connection requests, blocking, messaging, notifications |
| 7 — Team Rooms | ✅ Complete | Project teams, invitations, join requests, faculty mentors |
| 8 — Campus Activity | ✅ Complete | Feed, announcements, events, opportunities, mentorship, moderation, Student↔Faculty messaging |
| 9 — Administration & Support | ✅ Complete | Principal registry/CSV/audit, HOD dashboard, support ticket system |
| 10 — Onboarding & PWA | ✅ Complete | Per-role wizard, Help Centre, contextual tips, PWA install prompt |
| 11 — Testing & Release | ✅ Complete | 788 tests, security verification, performance verification, deployment docs |

---

---

## Deployment

### Production environment variables

Before deploying to any non-local environment, update `.env` (or set environment variables directly):

```ini
FLASK_ENV=production
SECRET_KEY=<high-entropy-random-64-chars>
OTP_PEPPER=<separate-high-entropy-random-64-chars>
DATABASE_URL=postgresql+psycopg2://user:password@host:5432/campusconnect
MAIL_SERVER=<your-smtp-host>
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=<smtp-username>
MAIL_PASSWORD=<smtp-password>
MAIL_DEFAULT_SENDER=noreply@yourdomain.com
SUPPORT_EMAIL=support@yourdomain.com
UPLOAD_FOLDER=/var/campusconnect/uploads
```

> ⚠️ The application raises `RuntimeError` at startup if `SECRET_KEY` or `OTP_PEPPER` starts with `CHANGEME-` when `FLASK_ENV=production`.

### Database migration (production)

```bash
# Activate venv, set env vars, then:
flask db upgrade
flask db current   # verify head is b1c2d3e4f5a6
```

### Gunicorn (WSGI server)

```bash
pip install gunicorn

# Basic single-worker (development-like):
gunicorn "app:create_app('production')" --bind 0.0.0.0:8000

# Production (4 sync workers):
gunicorn "app:create_app('production')" \
  --workers 4 \
  --bind 0.0.0.0:8000 \
  --timeout 60 \
  --access-logfile /var/log/campusconnect/access.log \
  --error-logfile /var/log/campusconnect/error.log
```

> **SQLite note:** SQLite has a write-lock constraint. For multi-worker Gunicorn, migrate to PostgreSQL before going to production. With a single worker, SQLite is acceptable for limited-pilot deployments.

### Nginx reverse proxy (example)

```nginx
server {
    listen 80;
    server_name campusconnect.yourdomain.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name campusconnect.yourdomain.com;

    ssl_certificate     /etc/letsencrypt/live/campusconnect.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/campusconnect.yourdomain.com/privkey.pem;

    client_max_body_size 10M;

    location /static/ {
        alias /path/to/campusconnect/app/static/;
        expires 7d;
        add_header Cache-Control "public, max-age=604800, immutable";
    }

    location /uploads/ {
        # Serve user uploads — ensure upload path matches UPLOAD_FOLDER
        alias /var/campusconnect/uploads/;
        expires off;
        add_header Cache-Control "no-store, no-cache, must-revalidate";
    }

    location / {
        proxy_pass         http://127.0.0.1:8000;
        proxy_set_header   Host $host;
        proxy_set_header   X-Real-IP $remote_addr;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }
}
```

### Scheduled cleanup (cron)

The `flask cleanup` command removes expired OTP records and releases stale registry claims. Schedule it to run hourly:

```cron
# /etc/cron.d/campusconnect
0 * * * * www-data cd /path/to/campusconnect && \
  FLASK_ENV=production /path/to/venv/bin/flask cleanup --apply --quiet >> /var/log/campusconnect/cleanup.log 2>&1
```

> `flask cleanup` without `--apply` runs in dry-run mode (reports counts, makes no changes). Always test with dry-run first.

### Upload directory

Create the uploads directory outside the application package:

```bash
mkdir -p /var/campusconnect/uploads
chown www-data:www-data /var/campusconnect/uploads
chmod 750 /var/campusconnect/uploads
```

---

## Licence

Internal development project. Not licensed for public distribution.
