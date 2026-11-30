# SIMRZ

SIMRZ is a patient-centered modular monolith for Indonesian healthcare facilities. The patient workspace brings together the visit history, clinical documentation, diagnostic requests, and prescriptions. **Antrean Pasien** gives staff a table view of each active visit, its current stage, and progress across services.

> **Status:** development prototype (v0.1.0) for evaluation with synthetic data.

## Implemented workflows

| Area | Available today |
|---|---|
| Patient identity | Registration assigns a medical record number (RM) and records identity using NIK, an authorized referral letter, or a temporary identity for an unidentified patient. Search by RM or name from the queue. Staff can resolve temporary identities and review suspected duplicates. Approved links connect related records while each record retains its own visit history. |
| Outpatient care | Registration and patient search stay in the queue workspace. The queue shows visit stages, waiting times, optional service targets, triage, an emergency marker, and progress for diagnostics and pharmacy. |
| Facility and access | Organization, locations, service units, payers, and physician assignments in **Master Fasilitas**. Visits support an optional attending physician (DPJP). Staff access by unit can be enabled after assignments are configured. |
| Clinical record | Visit-linked CPPT with a rich-text SOAP editor, additive templates, vital signs in Objective, and ICD suggestions in Assessment from a local catalog. Structured vital signs and diagnoses support audited corrections, including amendments after visit completion. |
| Laboratory and radiology | Clinicians submit requests from the visit. Service staff process requests in dedicated queues and publish narrative results back to the visit. Results remain available after the visit closes. |
| Pharmacy | Clinicians enter prescriptions manually or review medication lines detected in SOAP Plan in the right sidebar. Multiple complete items can be sent together without reloading the note. Pharmacists can approve or hold a prescription for clarification, prepare it, and record handover. |
| Inventory | Stock receipts and balances per unit and batch, expiration dates, and movement history. Dispensing previews how the prescribed quantity will be allocated across eligible batches within one unit, earliest expiry first. Batch stocktakes record the physical count and any adjustment. |
| Clinical teaching | Supervisors assign patients and grant students read-only access to individual chart sections. Models and services for student practice work and grading are available. The submission and grading screens are planned. |

## Getting started

Use Python 3.12 or later, uv, Node.js 20.19+ on the 20.x line or Node.js 22.12+, and a running PostgreSQL server. Create a development database and a PostgreSQL role that owns it, then configure the connection and session key in `.env`.

```bash
git clone https://github.com/mohammadrizki/simrz.git
cd simrz

cp .env.example .env
# Edit DATABASE_URL and SECRET_KEY before continuing.

uv sync --locked
uv run alembic upgrade head

npm install
npm run build

uv run python -m app.cli seed-demo
uv run fastapi dev app/main.py
```

Open [SIMRZ login](http://127.0.0.1:8000/login). The demo command prints the credentials for the demo administrator, registrar, teacher, and student once. For a separate account, use the command below and enter a password at the prompt. Available clinical and service roles include `doctor`, `nurse`, `laboratorium`, `radiologi`, and `pharmacist`.

```bash
uv run python -m app.cli create-user --username apoteker1 --name "Apoteker Demo" --role pharmacist
```

A new installation starts with **Lokasi Utama**, **Poli Umum**, and the **Umum** payer. Use **Master Fasilitas** to set the organization name, add service units, assign doctors to units, and grant staff access. From **Antrean Pasien**, register a visit, begin the examination, and open the patient workspace to record CPPT, request diagnostics, or prescribe.

Alembic updates the schema of the configured database. Existing SQLite installations need a separate, verified data transfer to preserve accounts, patients, and clinical records when switching to PostgreSQL.

### Load local catalogs

Import the facility's catalog files. ICD CSV files use the UTF-8 columns `kode,nama` and are imported one ICD version at a time. The medication CSV also uses `kode,nama`. Include strength and dosage form in the medication name when needed to distinguish products.

```bash
uv run python -m app.cli impor-icd --versi 10 katalog-icd.csv
uv run python -m app.cli impor-obat katalog-obat.csv
```

A fresh database has empty catalogs. Importing a file again updates existing entries by code, or by version and code for ICD. Before testing stock-linked dispensing, open **Farmasi → Stok obat** and record a receipt with the medication code, unit, quantity, batch number, and expiration date.

### Verify the installation

```bash
uv run python -m pytest -q
uv run alembic check
```

The standard test suite uses isolated SQLite databases. PostgreSQL is the development and deployment database. Verify changes involving migrations, constraints, or concurrent transactions on PostgreSQL as well.

## Configuration

| Variable | Default or example | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://simrz:change-me@localhost:5432/simrz` in `.env.example` | PostgreSQL connection used by SIMRZ and Alembic. |
| `SECRET_KEY` | `change-me` in `.env.example` | Replace with a long random key for signing session cookies. |
| `COOKIE_HTTPS_ONLY` | `false` | Set to `true` when serving over HTTPS. |
| `BATASI_AKSES_UNIT` | `false` | Enable staff access limits after assigning units in **Master Fasilitas**. |
| `TARGET_MENUNGGU_MENIT` and `TARGET_DIPERIKSA_MENIT` | Unset | Optional outpatient queue targets, in minutes. |

SIMRZ uses Argon2id password hashes, signed sessions, CSRF protection, and role-based access. Review the security and deployment work before using live clinical data. See [design and security notes](docs/DESIGN.md).

## Architecture and roadmap

FastAPI, async SQLAlchemy, and Alembic run the application and database layer. Jinja2, HTMX, Tailwind CSS, Preline, and Tiptap provide the interface. The main code lives in `app/models/`, `app/routers/`, `app/services/`, and `app/templates/`. Frontend sources are under `frontend/`, Vite builds assets into `static/`, and migrations live in `alembic/versions/`.

Planned work includes pharmacy returns, diagnostic result amendments and LIS/RIS integration, clinical teaching screens, and facility profiles. **IGD** and **Rawat Inap** are still placeholder workspaces. See [facility profiles, mLITE mapping, and the development roadmap](docs/DESIGN.md).

## Inspiration and attribution

SIMRZ is inspired by mLITE, basoro's lightweight, modular, fully web-based hospital information system. Its emphasis on simplicity and access through a browser helped shape SIMRZ's approach to hospital workflows. [mLITE by basoro](https://github.com/basoro/mlite.git)

For the workspace layout, SIMRZ draws on `hepatika-tailwind`, Mohammad Rizki's personal adaptation in his own fork of mLITE. SIMRZ implements its workflows in FastAPI and PostgreSQL. The repository review found no direct reuse of mLITE source code. Any future reuse will identify the reused files, their source, and the applicable license notices. [Design notes on the mLITE references](docs/DESIGN.md#2-alur-kunjungan-dan-pemetaan-mlite)

## License

See [LICENSE](LICENSE).
