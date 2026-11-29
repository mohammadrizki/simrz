# SIMRZ

Lightweight hospital information system (SIMRS) for outpatient workflows, built with FastAPI, async SQLAlchemy, Jinja2, HTMX, Tailwind/Preline, and a Tiptap rich-text editor.

> **Status:** early prototype (v0.1.0). Not ready for real patient data. See [docs/DESIGN.md](docs/DESIGN.md) for the roadmap.

## Features

| Module | Status |
|---|---|
| Patient registration (auto medical record number, unique NIK) | Working |
| Patient search (HTMX live search by RM / name / NIK) | Working |
| Outpatient EMR: SOAP notes with rich-text editor | Working |
| IGD (emergency), Rawat Inap (inpatient), Farmasi (pharmacy) | Placeholder |

## Tech stack

- **Backend:** FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic Settings
- **Database:** SQLite for development (`aiosqlite`); PostgreSQL-ready (JSONB variant already used for notes)
- **Frontend:** Jinja2 templates, HTMX, Tailwind CSS 3, Preline, Tiptap, bundled with Vite

## Getting started

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js 20+.

```bash
git clone https://github.com/mohammadrizki/simrz.git
cd simrz

# 1. Configuration
cp .env.example .env

# 2. Python dependencies
uv sync

# 3. Database schema
uv run alembic upgrade head

# 4. Frontend assets (generates ./static, which is not committed)
npm install
npm run build        # or `npm run dev` to rebuild on change

# 5. Run
uv run fastapi dev app/main.py
```

Open http://127.0.0.1:8000.

## Project layout

```
app/
  main.py              routes (EMR, registration, placeholders)
  database.py          settings, async engine, session dependency
  models/emr.py        Pasien, CatatanSOAP
  templates/           Jinja2 pages and HTMX partials
  utils/tiptap_renderer.py   Tiptap JSON -> escaped HTML
alembic/               migrations
frontend/              Vite entry (main.js, style.css)
static/                build output (generated, git-ignored)
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./simrs.db` | For PostgreSQL use `postgresql+asyncpg://...` and add `asyncpg` |

## Security notice

There is currently **no authentication or audit logging**. Do not expose this app to a network or store real patient data until the items in [docs/DESIGN.md](docs/DESIGN.md) (auth, roles, audit trail) are done.

## License

See [LICENSE](LICENSE).
