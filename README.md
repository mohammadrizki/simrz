<img src="docs/simrz-logo.svg" alt="SIMRZ logo" width="216">

# SIMRZ

SIMRZ is a patient-centered hospital information system for Indonesian healthcare facilities. It is built as a modular monolith with FastAPI and PostgreSQL. Designed to be use in an academic hospital, it supports student-created medical records separate from original medical records. It also supports workplace-based assessments management.

**Antrean Pasien** or Patient Queue is the central workspace for tracking patients through registration, examination, diagnostics, pharmacy, and inpatient care. Staff can filter by care setting, ward, or pending service. Each patient workspace brings together visit history, clinical notes, orders, and results. It is built with a conveyor-belt supervision in mind. 

> **Project status** · Development prototype (v0.1.0) for evaluation with synthetic data.

[Quick start](#quick-start) · [Workflows](#implemented-workflows) · [Catalogs](#load-local-catalogs) · [Theme Customizer](#theme-customizer) · [Roadmap](#roadmap)

## Implemented workflows

| Area | Available today |
| --- | --- |
| Registration and identity | Search by medical record number (RM) or name. Register patients with NIK, an authorized referral letter, or a temporary identity. Resolve temporary identities and review suspected duplicates with visit history preserved. |
| Patient queue | Register outpatient and emergency visits from the queue. Track stages, wait times, optional service targets, and progress in diagnostics and pharmacy. Emergency visits have a triage action. |
| Clinical documentation | Write visit-linked CPPT in a rich-text SOAP editor. Vital signs populate Objective, ICD suggestions appear in Assessment, and templates append to existing notes. Authorized staff can make audited corrections. |
| Laboratory and radiology | Select examination tags in SOAP Plan, add clinical details in the right sidebar, and send requests to service queues. Results and their amendments remain accessible from the visit. |
| Prescriptions and dispensing | Review medication lines detected in SOAP Plan or create a prescription manually. Pharmacy can approve or hold orders for clarification, prepare medications, and record handover. |
| Pharmacy inventory | Manage stock receipts, batches, expiry dates, stocktakes, and returns. Dispensing allocates eligible stock by earliest expiry within a unit. **Stok Obat** offers 10, 25, 50, 100, custom, or all rows per page. |
| Inpatient operations | Configure wards and beds, admit patients, view occupancy, transfer patients between beds or wards within a location, and release beds at discharge. |
| Facility and access | Configure organizations, locations, service units, payers, and physician assignments. Limit staff access by unit and configure which services are available at each location. |
| Clinical teaching | Assign patients to students, grant section-level read access, and review practice SOAP notes. Supervisors can request revisions and grade submissions with rubrics. Administrators manage rotations, placements, and teaching accounts. |

## Quick start

**Requirements** · Python 3.12+, uv, Node.js 20.19+ on the 20.x line or Node.js 22.12+, and PostgreSQL.

Create a development database and a PostgreSQL role that owns it. For example in Debian you can use these commands to install and setup `simrz` database with `simrz` user.

```bash
# 1. Install PostgreSQL
sudo apt update && sudo apt install postgresql postgresql-contrib

# 2. Create the user and set a password (answer 'n' to all three role prompts)
sudo -u postgres createuser --interactive --pwprompt simrz

# 3. Create the database and assign the new user as owner
sudo -u postgres createdb -O simrz simrz
```

*(Tip: To skip the three y/n prompts entirely on Debian or Arch, run `sudo -u postgres createuser -SDRP simrz` instead. This automatically sets Superuser=no, createDb=no, createRole=no, and prompts for the Password.)*

Set `DATABASE_URL` and a random `SECRET_KEY` in `.env` before running the migration.

```bash
git clone https://github.com/mohammadrizki/simrz.git
cd simrz

cp .env.example .env
# Edit DATABASE_URL and SECRET_KEY before continuing.

uv sync --locked
uv run alembic upgrade head

npm ci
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

Import the facility's catalog files. ICD CSV files use the UTF-8 columns `kode,nama` and are imported one ICD version at a time. The medication and examination CSV files also use `kode,nama`. Import the examination catalog separately for Laboratory and Radiology. Include strength and dosage form in the medication name when needed to distinguish products.

```bash
uv run python -m app.cli impor-icd --versi 10 katalog-icd.csv
uv run python -m app.cli impor-obat katalog-obat.csv
uv run python -m app.cli impor-pemeriksaan --jenis laboratorium katalog-lab.csv
uv run python -m app.cli impor-pemeriksaan --jenis radiologi katalog-radiologi.csv
```

To import active SATUSEHAT KFA medicines (product codes 92 and 93), set
`SATUSEHAT_CLIENT_ID` and `SATUSEHAT_CLIENT_SECRET` in your local `.env`.
Run `uv run python -m app.cli impor-kfa-obat --dry-run`, then repeat without
`--dry-run` to save new catalogue entries. Existing local names are preserved
when codes already exist. Catalogue entries do not create stock balances or units.

For a KFA CSV exported by mLITE, run `uv run python -m app.cli impor-kfa-mlite path/to/export.csv --dry-run`,
then repeat without `--dry-run` to import. SIMRZ preserves the source details in
`referensi_kfa` and adds medicine codes 92/93 to the Pharmacy catalogue. Packaging
codes (94) are available as reference entries.

A fresh database has empty catalogs. Importing a file again updates existing entries. ICD entries are keyed by version and code, and examinations by service and code. Before testing stock-linked dispensing, open **Farmasi → Stok obat** and record a receipt with the medication code, unit, quantity, batch number, and expiration date.

### Try clinical teaching

Sign in as a student and open **Pasien Saya → SOAP latihan**. After submission, the assigned supervisor opens **Pendidikan Klinis → Telaah karya**. Revision requests are available immediately. Grading requires an active SOAP rubric. An administrator can create one from **Pendidikan Klinis → Administrasi pendidikan**. For local evaluation, a sample rubric is also available:

```bash
uv run python -m app.cli buat-rubrik-soap-demo
```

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

## Architecture

[FastAPI](https://github.com/fastapi/fastapi) serves the modules in one application. Async SQLAlchemy handles PostgreSQL access, and Alembic manages schema changes. The interface uses [Jinja2](https://github.com/pallets/jinja), [HTMX](https://github.com/bigskysoftware/htmx), [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss), [Preline](https://github.com/htmlstreamofficial/preline), and [Tiptap](https://github.com/ueberdosis/tiptap).

| Path | Contents |
| --- | --- |
| `app/models/`, `app/routers/`, `app/services/` | Data models, HTTP routes, and workflow logic |
| `app/templates/`, `frontend/` | Jinja templates and main workspace styles and scripts |
| `src/styles/themes.css`, `src/theme-customizer/` | Theme tokens and live preview controls |
| `alembic/versions/` | Database migrations |

## Theme Customizer

Sign in and open **Account → Theme Customizer**, or visit `/theme-customizer`. The preview renders the actual SIMRZ patient-queue template with synthetic data and disabled service actions. **Terapkan Tema** applies the preview colors and Light/Dark mode to the SIMRZ workspace and sign-in page on the same browser. To return to a built-in theme, select one from **Account → Tema tampilan**.

- `src/styles/themes.css` defines the semantic tokens, Tailwind CSS v4 bindings, and the preview’s 60–30–10 color roles.
- `src/theme-customizer/` handles palette selection, HSL harmony and contrast calculations, Preline initialization, and application to SIMRZ.
- `app/templates/theme_customizer.html` renders the dashboard preview and controls.
- Run `npm ci` and `npm run build` to build SIMRZ and the customizer. Use `npm run build:theme` or `npm run dev:theme` to build or watch only the customizer. Run `npm run test:theme` for the color calculation and preference tests. If a Vite watcher is already active, run `npm run build:theme -- --bypass-lock` to build the separate customizer assets.


## Roadmap

Planned work includes LIS/RIS integration, inpatient clinical documentation, ward-based teaching assignments, and additional facility profiles. Emergency registration and triage are available in the patient queue. The dedicated IGD workspace is still planned. [Facility profiles, mLITE mapping, and development roadmap](docs/DESIGN.md)

## Inspiration and attribution

SIMRZ is inspired by [mLITE](https://github.com/basoro/mlite.git), Basoro's lightweight, modular, fully web-based hospital information system. Its emphasis on simplicity and access through a browser helped shape SIMRZ's approach to hospital workflows.

For the workspace layout, SIMRZ draws on `hepatika-tailwind`, Mohammad Rizki's personal adaptation in his own fork of mLITE. SIMRZ implements its workflows in FastAPI and PostgreSQL. The repository review found no direct reuse of mLITE source code. Any future reuse will identify the reused files, their source, and the applicable license notices. [Design notes on the mLITE references](docs/DESIGN.md#2-alur-kunjungan-dan-pemetaan-mlite)

## License

See [LICENSE](LICENSE).
