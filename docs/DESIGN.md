# SIMRZ design notes

Proposed next steps, in priority order. Code blocks are sketches, not drop-in code.

## 1. Authentication, roles, audit (do first)

**Why:** `/simpan-soap` hardcodes the doctor name and every route is public.

### Models

```python
class Role(str, enum.Enum):
    ADMIN = "admin"
    REGISTRAR = "registrar"   # loket pendaftaran
    DOCTOR = "doctor"
    NURSE = "nurse"
    PHARMACIST = "pharmacist"

class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))   # argon2id
    full_name: Mapped[str] = mapped_column(String(150))
    role: Mapped[Role]
    str_number: Mapped[str | None] = mapped_column(String(30))  # STR (practice registration), doctors/nurses
    is_active: Mapped[bool] = mapped_column(default=True)

class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    action: Mapped[str] = mapped_column(String(30))     # view / create / update / print
    entity: Mapped[str] = mapped_column(String(50))     # "pasien", "catatan_soap", ...
    entity_id: Mapped[int]
    ip: Mapped[str | None] = mapped_column(String(45))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

### Implementation notes

- Session cookie (HttpOnly, SameSite=Lax, Secure in production) with server-side sessions, which fits HTMX better than JWT. Add CSRF tokens on POST forms.
- A `require_role(*roles)` FastAPI dependency; replace the hardcoded doctor with `current_user`.
- **Log reads, not just writes.** Viewing a medical record is the access that matters for privacy audits.
- Make audit rows append-only (no update/delete routes; revoke UPDATE/DELETE on PostgreSQL).
- Rate-limit `/login`.

## 2. Encounter (kunjungan) model

**Why:** notes currently hang directly off the patient. A hospital record is organised by visit, and diagnoses, prescriptions, and billing all attach to a visit.

```
Pasien 1 ── * Kunjungan 1 ── * CatatanSOAP
                     │
                     ├── * Diagnosis   (ICD-10 / ICD-11 code, primary flag)
                     ├── * Resep       (e-prescription -> Farmasi)
                     └── * TandaVital  (vitals: BP, HR, temp, SpO2, weight)
```

```python
class Kunjungan(Base):
    __tablename__ = "kunjungan"
    id: Mapped[int] = mapped_column(primary_key=True)
    no_kunjungan: Mapped[str] = mapped_column(String(20), unique=True)
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    jenis: Mapped[str]            # rawat_jalan / igd / rawat_inap
    poli: Mapped[str | None]
    dokter_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    penjamin: Mapped[str]         # umum / bpjs / asuransi
    status: Mapped[str]           # terdaftar / diperiksa / selesai / batal
    masuk_at: Mapped[datetime]
    keluar_at: Mapped[datetime | None]

class Diagnosis(Base):
    __tablename__ = "diagnosis"
    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"), index=True)
    kode_icd: Mapped[str] = mapped_column(String(15), index=True)
    versi_icd: Mapped[str] = mapped_column(String(5), default="10")   # "10" or "11"
    utama: Mapped[bool] = mapped_column(default=False)
```

Migration path: add `kunjungan_id` (nullable) to `catatan_soap`, backfill one visit per existing note, then make it non-null.

### Related fixes

- **No-RM generation:** stop deriving it from `max(id)+1`. Use a counter table (or a PostgreSQL sequence) updated in the same transaction, so concurrent registrations can't collide. Keep the number independent from the row id.
- **Patient fields:** date of birth, sex, address, phone, and emergency contact are missing; add them with registration. Age and sex drive most clinical decisions.
- **Soft delete:** medical records should not be hard-deleted; use `is_voided` plus reason and actor.
- **Validate SOAP input:** check the patient exists and catch invalid JSON (return 422, not 500).
- **Structured SOAP:** consider four Tiptap fields (S, O, A, P) or a JSON schema with named sections, so Assessment can link to coded diagnoses.

## 3. Integrations (later)

- **SATUSEHAT** (Kemenkes) FHIR API: map `Pasien`, `Kunjungan`, `Diagnosis` to FHIR `Patient`, `Encounter`, `Condition`.
- **BPJS** (VClaim / Antrean) if serving JKN patients.
- **ICD-11**: WHO ICD API for diagnosis search; keep `versi_icd` so ICD-10 and ICD-11 can coexist during transition.

## 4. Engineering hygiene

- Tests: pytest + httpx `AsyncClient` against an in-memory SQLite DB; start with registration duplicate-NIK and SOAP save/render.
- CI: GitHub Actions running ruff, pytest, and `npm run build`.
- Alembic: configure `render_as_batch=True` for SQLite so migrations work on both engines.
- Run `uv lock` after the Python version change so `uv.lock` matches `pyproject.toml`.
