from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import FastAPI, Request, Depends
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import beranda, require_user, verify_csrf
from app.database import get_db, settings
from app.models.auth import PERAN_DOKTER, Role, User
from app.models.emr import Pasien
from app.routers import administrasi_pendidikan, auth_routes, fasilitas, farmasi, mahasiswa, pasien, pembimbing, penunjang, rawat_inap, rawat_jalan, stok_obat
from app.services import identitas_pasien
from app.services.workflow import log
from app.templating import templates

app = FastAPI(title="SIMRS API")

app.add_middleware(
    SessionMiddleware, secret_key=settings.secret_key, session_cookie="simrz_session",
    max_age=8 * 3600, same_site="lax", https_only=settings.cookie_https_only,
)
# Keep the Tailwind v4 app independent of the main frontend build directory.
app.mount("/static/theme-customizer", StaticFiles(directory="static-theme-customizer", check_dir=False), name="static_theme")
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(auth_routes.router)
app.include_router(pembimbing.router)
app.include_router(administrasi_pendidikan.router)
app.include_router(mahasiswa.router)
app.include_router(rawat_jalan.router)
app.include_router(rawat_inap.router)
app.include_router(fasilitas.router)
app.include_router(pasien.router)
app.include_router(penunjang.router)
app.include_router(farmasi.router)
app.include_router(stok_obat.router)

# Who may use which part of the REAL medical record and hospital modules.
# Students are deliberately excluded: they work on their own practice copy (see /mahasiswa).
STAF = require_user(*PERAN_DOKTER, Role.NURSE, Role.ADMIN, Role.REGISTRAR, Role.PHARMACIST)


@app.get("/theme-customizer", response_class=HTMLResponse)
async def theme_customizer(request: Request, user: User = Depends(require_user())):
    return templates.TemplateResponse(
        request=request, name="theme_customizer.html", context={"beranda": beranda(user)},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/theme-customizer/preview", response_class=HTMLResponse)
async def theme_customizer_preview(request: Request, user: User = Depends(require_user())):
    lokasi = {"id": 1, "nama": "Lokasi contoh"}
    poli = {"id": 1, "nama": "Poli Umum"}
    igd = {"id": 2, "nama": "IGD Utama"}
    pasien = {"nama_lengkap": "Pasien Contoh A", "no_rm": "DEMO-001"}
    rows = []
    for nomor, jenis, unit, stasiun, prioritas in (
        (1, "rawat_jalan", poli, "Menunggu pemeriksaan", None),
        (2, "igd", igd, "Diperiksa", "kuning"),
        (3, "rawat_inap", {"id": 3, "nama": "Bangsal Melati"}, "Dirawat", None),
    ):
        rows.append({
            "kunjungan": {"id": nomor, "jenis": jenis, "poli": unit["nama"], "masuk_at": datetime.now(UTC)},
            "pasien": pasien if nomor == 1 else {"nama_lengkap": f"Pasien Contoh {chr(64 + nomor)}", "no_rm": f"DEMO-00{nomor}"},
            "lokasi": lokasi, "alamat": "#", "aktif": True, "rawat_jalan": jenis == "rawat_jalan",
            "jenis": rawat_jalan.POSISI_UTAMA[jenis], "stasiun": stasiun, "prioritas": prioritas,
            "diperiksa": nomor != 1, "ada_cppt": nomor == 3,
            "progres_penunjang": [("laboratorium", "menunggu", 1)] if nomor == 2 else [],
            "durasi_tahap": "12 mnt", "durasi_total": "28 mnt", "bed": "01" if nomor == 3 else None,
        })
    return templates.TemplateResponse(
        request=request, name="rawat_jalan.html",
        context={
            "preview_layout": True, "active_menu": "rawat_jalan",
            "preview_user": SimpleNamespace(role=Role.ADMIN, nama_lengkap="Akun Contoh", username="Akun Contoh"),
            "antrean": rows, "jumlah_pasien": len(rows), "jumlah_terdaftar": 1, "jumlah_diperiksa": 0,
            "posisi_utama": rawat_jalan.POSISI_UTAMA, "posisi_penunjang": rawat_jalan.POSISI_PENUNJANG,
            "boleh_daftar": True, "boleh_periksa": True, "pasien_terpilih": pasien,
            "lokasi": [lokasi], "unit": [(poli, lokasi), (igd, lokasi)],
            "jenis_unit_pendaftaran": {"rawat_jalan", "igd"},
            "filter_unit": [(poli, lokasi["nama"]), (igd, lokasi["nama"])],
            "penjamin": [{"id": 1, "nama": "Umum"}], "dokter": [],
        },
        headers={"Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'self'; form-action 'none'"},
    )


@app.get("/pendaftaran", response_class=HTMLResponse)
async def halaman_pendaftaran(request: Request, user: User = Depends(rawat_jalan.LOKET), db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Pasien).order_by(Pasien.id.desc()))
    daftar_pasien = res.scalars().all()
    return templates.TemplateResponse(
        request=request,
        name="pendaftaran.html",
        context={
            "active_menu": "pendaftaran",
            "daftar_pasien": daftar_pasien,
            "error_msg": None,
        },
    )


@app.post("/pendaftaran", response_class=HTMLResponse, dependencies=[Depends(verify_csrf)])
async def proses_pendaftaran(
    request: Request,
    user: User = Depends(rawat_jalan.LOKET),
    db: AsyncSession = Depends(get_db),
):
    input_pasien = identitas_pasien.baca_form(await request.form())
    format_json = request.headers.get("accept") == "application/json"
    try:
        data_pasien = identitas_pasien.validasi(input_pasien)
    except ValueError as error:
        pesan = str(error)
    else:
        nomor_berikutnya = (await db.scalar(select(func.max(Pasien.id))) or 0) + 1
        no_rm = f"RM-{nomor_berikutnya:06d}"
        if data_pasien["dasar_identitas"] == "tidak_dikenal":
            data_pasien["nama_lengkap"] = f"Pasien tidak dikenal ({no_rm})"
        pasien_baru = Pasien(no_rm=no_rm, **data_pasien)
        db.add(pasien_baru)
        try:
            await db.flush()
            await log(db, user, "create", "pasien", pasien_baru.id, pasien_baru.id,
                      request.client.host if request.client else None)
            await db.commit()
        except IntegrityError:
            await db.rollback()
            nik_bersih = data_pasien["nik"]
            nik_terdaftar = nik_bersih and await db.scalar(select(Pasien.id).where(Pasien.nik == nik_bersih))
            pesan = "NIK sudah terdaftar pada pasien lain." if nik_terdaftar else "Pendaftaran bentrok dengan data lain. Coba simpan kembali."
            if format_json:
                return JSONResponse({"detail": pesan}, status_code=409)
            await db.refresh(user)
        else:
            if format_json:
                return JSONResponse({"no_rm": pasien_baru.no_rm, "nama_lengkap": pasien_baru.nama_lengkap},
                                    status_code=201, headers={"Cache-Control": "no-store"})
            return RedirectResponse(url=f"/pasien/{pasien_baru.id}", status_code=303)

    if format_json:
        return JSONResponse({"detail": pesan}, status_code=422)
    daftar_pasien = (await db.scalars(select(Pasien).order_by(Pasien.id.desc()))).all()
    return templates.TemplateResponse(
        request=request, name="pendaftaran.html",
        context={"active_menu": "pendaftaran", "daftar_pasien": daftar_pasien, "error_msg": pesan,
                 "input_pasien": input_pasien},
        status_code=400,
    )


@app.get("/igd", response_class=HTMLResponse)
async def modul_igd(request: Request, user: User = Depends(STAF)):
    return templates.TemplateResponse(
        request=request,
        name="modul_placeholder.html",
        context={
            "active_menu": "igd",
            "judul_modul": "Instalasi Gawat Darurat (IGD)",
            "deskripsi_modul": "Triase pasien gawat darurat, observasi tanda-tanda vital, dan tindakan segera.",
        },
    )
