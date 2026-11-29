import json
from fastapi import FastAPI, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.emr import Pasien, CatatanSOAP
from app.utils.tiptap_renderer import tiptap_to_html

app = FastAPI(title="SIMRS API")

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="app/templates")
templates.env.filters["tiptap_html"] = tiptap_to_html


@app.get("/", response_class=HTMLResponse)
async def halaman_emr(
    request: Request,
    pasien_id: int | None = None,
    db: AsyncSession = Depends(get_db),
):
    all_res = await db.execute(select(Pasien).order_by(Pasien.id.desc()))
    semua_pasien = all_res.scalars().all()

    if not semua_pasien:
        pasien_awal = Pasien(no_rm="RM-000001", nama_lengkap="Budi Santoso", nik="5201010101900001")
        db.add(pasien_awal)
        await db.commit()
        await db.refresh(pasien_awal)
        semua_pasien = [pasien_awal]

    pasien = next((p for p in semua_pasien if p.id == pasien_id), semua_pasien[0])

    soap_res = await db.execute(
        select(CatatanSOAP)
        .where(CatatanSOAP.pasien_id == pasien.id)
        .order_by(CatatanSOAP.created_at.desc())
    )
    riwayat_soap = soap_res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "active_menu": "poli",
            "pasien": pasien,
            "semua_pasien": semua_pasien,
            "riwayat_soap": riwayat_soap,
        },
    )


@app.get("/api/cari-pasien", response_class=HTMLResponse)
async def api_cari_pasien(
    request: Request,
    q: str = "",
    db: AsyncSession = Depends(get_db),
):
    keyword = q.strip()
    hasil = []
    if keyword:
        pattern = f"%{keyword}%"
        stmt = (
            select(Pasien)
            .where(
                or_(
                    Pasien.no_rm.ilike(pattern),
                    Pasien.nama_lengkap.ilike(pattern),
                    Pasien.nik.ilike(pattern),
                )
            )
            .order_by(Pasien.id.desc())
            .limit(8)
        )
        res = await db.execute(stmt)
        hasil = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="partials/hasil_cari_pasien.html",
        context={"q": keyword, "hasil": hasil},
    )


@app.post("/simpan-soap")
async def simpan_soap(
    pasien_id: int = Form(...),
    soap_data: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    parsed_json = json.loads(soap_data) if soap_data else {}
    catatan_baru = CatatanSOAP(
        pasien_id=pasien_id,
        dokter_nama="dr. Ahmad Sp.PD",
        konten_tiptap=parsed_json,
    )
    db.add(catatan_baru)
    await db.commit()
    return RedirectResponse(url=f"/?pasien_id={pasien_id}", status_code=303)


@app.get("/pendaftaran", response_class=HTMLResponse)
async def halaman_pendaftaran(request: Request, db: AsyncSession = Depends(get_db)):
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


@app.post("/pendaftaran", response_class=HTMLResponse)
async def proses_pendaftaran(
    request: Request,
    nama_lengkap: str = Form(...),
    nik: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    max_id_res = await db.execute(select(func.max(Pasien.id)))
    next_num = (max_id_res.scalar() or 0) + 1
    no_rm_baru = f"RM-{next_num:06d}"

    nik_bersih = nik.strip() if nik and nik.strip() else None

    pasien_baru = Pasien(
        no_rm=no_rm_baru,
        nama_lengkap=nama_lengkap.strip(),
        nik=nik_bersih,
    )
    db.add(pasien_baru)

    try:
        await db.commit()
        await db.refresh(pasien_baru)
        return RedirectResponse(url=f"/?pasien_id={pasien_baru.id}", status_code=303)
    except IntegrityError:
        await db.rollback()
        res = await db.execute(select(Pasien).order_by(Pasien.id.desc()))
        daftar_pasien = res.scalars().all()
        return templates.TemplateResponse(
            request=request,
            name="pendaftaran.html",
            context={
                "active_menu": "pendaftaran",
                "daftar_pasien": daftar_pasien,
                "error_msg": f"NIK {nik_bersih} sudah terdaftar pada pasien lain.",
            },
            status_code=400,
        )


@app.get("/igd", response_class=HTMLResponse)
async def modul_igd(request: Request):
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
async def modul_rawat_inap(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="modul_placeholder.html",
        context={
            "active_menu": "rawat_inap",
            "judul_modul": "Rawat Inap & Manajemen Bangsal",
            "deskripsi_modul": "Pemantauan ketersediaan tempat tidur (BED), visite dokter harian, dan asuhan keperawatan.",
        },
    )


@app.get("/farmasi", response_class=HTMLResponse)
async def modul_farmasi(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="modul_placeholder.html",
        context={
            "active_menu": "farmasi",
            "judul_modul": "Farmasi & E-Resep",
            "deskripsi_modul": "Verifikasi resep elektronik dari poli/IGD, telaah obat, dan manajemen stok gudang farmasi.",
        },
    )
