# SIMRZ

Modular monolith for Indonesian healthcare facilities, built around outpatient workflows and an optional teaching layer. The prototype starts with outpatient care and supervised clinical training. The [facility profiles and module roadmap](docs/DESIGN.md#arsitektur-modular-monolith-dan-profil-faskes) describe the planned expansion. Built with FastAPI, async SQLAlchemy, Jinja2, HTMX, Tailwind/Preline, and a Tiptap rich-text editor.

> **Status:** early prototype (v0.1.0). Not ready for real patient data. See [docs/DESIGN.md](docs/DESIGN.md) for the roadmap.

## Features

| Module | Status |
|---|---|
| Patient registration (auto medical record number, unique NIK) | Working |
| Patient search and visit history workspace | Working |
| Facility settings, locations, outpatient units, and payers | Working |
| Outpatient registration, queue, and visit status | Working |
| Clinician placements and attending physician (DPJP) assignment for active visits | Working |
| Outpatient EMR: visit-linked SOAP notes with rich-text editor | Working |
| Structured vital signs and manually coded ICD diagnoses per visit | Working |
| Audited corrections for vital signs and diagnoses on active visits | Working |
| Login, roles, CSRF, audit log | Working |
| Supervisor grants for read-only SOAP, vital signs, and diagnosis per student and patient | Working |
| Academic workflow: students fill their own practice copy of the record for assigned patients; teachers grade with rubrics and feedback (models, access rules, audit, migration, tests) | Backend done, UI pending |
| IGD (emergency), Rawat Inap (inpatient), Farmasi (pharmacy) | Placeholder |

## Tech stack

- **Backend:** FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic Settings
- **Database:** PostgreSQL with `asyncpg` for development and deployment. The existing automated tests use isolated SQLite databases.
- **Frontend:** Jinja2 templates, HTMX, Tailwind CSS 3, Preline, Tiptap, bundled with Vite

## Getting started

For an existing SQLite installation, keep its current connection until a data transfer has been planned and verified. Alembic applies the schema to the configured database. Moving existing patients, accounts, and clinical records requires a separate data transfer.

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 20+, and a running PostgreSQL instance. Create a development database and a PostgreSQL role that owns it before running Alembic.

```bash
git clone https://github.com/mohammadrizki/simrz.git
cd simrz

# 1. Configuration
cp .env.example .env
#    set DATABASE_URL to the PostgreSQL database and role you created
#    set SECRET_KEY to a long random value (see .env.example)

# 2. Python dependencies
uv sync

# 3. Database schema (use a fresh PostgreSQL database for a new installation)
uv run alembic upgrade head

# 4. Frontend assets (generates ./static, which is not committed)
npm install
npm run build        # or `npm run dev` to rebuild on change

# 5. Users (pick one)
uv run python -m app.cli seed-demo                 # demo teacher/student/registrar/admin (passwords printed once)
uv run python -m app.cli create-user --username dosen1 --name "dr. Ahmad" --role teacher

# 6. Tests
uv run python -m pytest

# 7. Run
uv run fastapi dev app/main.py
```

Open http://127.0.0.1:8000. As admin, open **Master Fasilitas** to set the organization name and add locations, outpatient units, and payers. A new installation starts with Lokasi Utama, Poli Umum, and Umum. Use **Penempatan dokter** to attach an active doctor or teacher account to a unit. Create a clinical-only account with `uv run python -m app.cli create-user --username dokter1 --name "dr. Ratna" --role doctor`. As registrar, open **Antrean Pasien** and register a visit by medical record number, outpatient unit, and payer. The attending physician (DPJP) is optional and must have an active placement in the selected unit. As clinical staff, open **Buka kunjungan** from the queue, check the patient and visit summary, save the CPPT note, then complete the visit. The patient history retains completed notes.

The [mLite mapping and migration roadmap](docs/DESIGN.md#2-alur-kunjungan-dan-pemetaan-mlite) covers the outpatient workflow, teaching workflow, and planned hospital modules.

## Project layout

```
app/
  main.py              application setup and core routes
  database.py          settings, async engine, session dependency
  models/emr.py        Pasien, Kunjungan, CatatanSOAP
  routers/rawat_jalan.py   outpatient queue and visit status
  templates/           Jinja2 pages and HTMX partials
  utils/tiptap_renderer.py   Tiptap JSON -> escaped HTML
alembic/               migrations
frontend/              Vite entry (main.js, style.css)
static/                build output (generated, git-ignored)
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://simrz:change-me@localhost:5432/simrz` in `.env.example` | Set this to your PostgreSQL connection URL. Existing installations can still use their SQLite URL during transition. |

## Security notes

- Login uses argon2id password hashes and signed session cookies; every POST needs a CSRF token; students cannot reach the real EMR, only their own patients' practice records and any chart parts their supervisor enabled (read-only).
- Set `SECRET_KEY` and `COOKIE_HTTPS_ONLY=true` for any deployment, and serve only over HTTPS. See [docs/DESIGN.md](docs/DESIGN.md) for the remaining hardening list (password reset, multi-worker throttling, etc.).
- Do not store real patient data until you have reviewed those items and your hospital's data-protection requirements.

## License

See [LICENSE](LICENSE).
