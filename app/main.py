from fastapi import FastAPI, Request, Depends
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db, settings
from app.models.auth import PERAN_DOKTER, Role, User
from app.models.emr import Pasien
from app.routers import auth_routes, fasilitas, farmasi, mahasiswa, pasien, pembimbing, penunjang, rawat_jalan, stok_obat
from app.services import identitas_pasien
from app.services.workflow import log
from app.templating import templates

app = FastAPI(title="SIMRS API")

app.add_middleware(
    SessionMiddleware, secret_key=settings.secret_key, session_cookie="simrz_session",
    max_age=8 * 3600, same_site="lax", https_only=settings.cookie_https_only,
)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(auth_routes.router)
app.include_router(pembimbing.router)
app.include_router(mahasiswa.router)
app.include_router(rawat_jalan.router)
app.include_router(fasilitas.router)
app.include_router(pasien.router)
app.include_router(penunjang.router)
app.include_router(farmasi.router)
app.include_router(stok_obat.router)

# Who may use which part of the REAL medical record and hospital modules.
# Students are deliberately excluded: they work on their own practice copy (see /mahasiswa).
STAF = require_user(*PERAN_DOKTER, Role.NURSE, Role.ADMIN, Role.REGISTRAR, Role.PHARMACIST)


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


@app.get("/rawat-inap", response_class=HTMLResponse)
async def modul_rawat_inap(request: Request, user: User = Depends(STAF)):
    return templates.TemplateResponse(
        request=request,
        name="modul_placeholder.html",
        context={
            "active_menu": "rawat_inap",
            "judul_modul": "Rawat Inap & Manajemen Bangsal",
            "deskripsi_modul": "Pemantauan ketersediaan tempat tidur (BED), visite dokter harian, dan asuhan keperawatan.",
        },
    )
