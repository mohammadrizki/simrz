import json
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import CatatanSOAP, Diagnosis, Kunjungan, Lokasi, Pasien, PenempatanDokter, Role, TandaVital, User
from app.routers import rawat_jalan
from app.services import pemeriksaan
from app.services.fasilitas import dokter_aktif_per_unit
from app.services.kunjungan import cppt_pertama, kronologi, mulai_periksa_tercatat
from app.services.workflow import log
from app.templating import templates
from app.utils.tiptap_renderer import render_tiptap_node

router = APIRouter()
otorisasi_diagnosis = require_user(*pemeriksaan.PERAN_DIAGNOSIS)


@router.get("/", response_class=HTMLResponse)
async def beranda_rekam_medis(
    request: Request,
    pasien_id: int | None = None,
    kunjungan_id: int | None = None,
    user: User = Depends(rawat_jalan.KLINIS),
    db: AsyncSession = Depends(get_db),
):
    # Retain old patient and visit links while new links use /pasien/{id}.
    if kunjungan_id is not None and pasien_id is None:
        kunjungan = await db.get(Kunjungan, kunjungan_id)
        if kunjungan is None:
            raise HTTPException(404, "Kunjungan tidak ditemukan.")
        pasien_id = kunjungan.pasien_id
    if pasien_id is not None:
        return await tampilkan_pasien(request, pasien_id, kunjungan_id, user, db)
    return await cari_pasien(request, user)


@router.get("/pasien", response_class=HTMLResponse)
async def cari_pasien(request: Request, user: User = Depends(rawat_jalan.ANTREAN)):
    return templates.TemplateResponse(request=request, name="pasien.html", context={"active_menu": "poli"})


@router.get("/pasien/{pasien_id}", response_class=HTMLResponse)
async def tampilkan_pasien(
    request: Request,
    pasien_id: int,
    kunjungan_id: int | None = None,
    user: User = Depends(rawat_jalan.ANTREAN),
    db: AsyncSession = Depends(get_db),
    koreksi_vital: int | None = None,
    koreksi_diagnosis: int | None = None,
):
    pasien = await db.get(Pasien, pasien_id)
    if pasien is None:
        raise HTTPException(404, "Pasien tidak ditemukan.")

    riwayat = (await db.execute(
        select(Kunjungan, Lokasi.nama.label("lokasi"), User.nama_lengkap.label("dokter"))
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .outerjoin(User, User.id == Kunjungan.dokter_id)
        .where(Kunjungan.pasien_id == pasien_id, Kunjungan.jenis == "rawat_jalan")
        .order_by(Kunjungan.masuk_at.desc(), Kunjungan.id.desc())
    )).all()
    terpilih = next((row for row in riwayat if row.Kunjungan.id == kunjungan_id), None)
    if kunjungan_id is not None and terpilih is None:
        raise HTTPException(404, "Kunjungan rawat jalan tidak ditemukan untuk pasien ini.")

    aktif = [row for row in riwayat if row.Kunjungan.status in rawat_jalan.STATUS_AKTIF]
    boleh_baca = user.role in rawat_jalan.PERAN_KLINIS
    kunjungan_aktif = terpilih is not None and terpilih.Kunjungan.status in rawat_jalan.STATUS_AKTIF
    boleh_tulis = kunjungan_aktif and boleh_baca
    boleh_daftar = user.role in (Role.REGISTRAR, Role.ADMIN)
    kandidat_dpjp = []
    boleh_kelola_dpjp = boleh_daftar and kunjungan_aktif and terpilih.Kunjungan.unit_layanan_id is not None
    if boleh_kelola_dpjp:
        kandidat_dpjp = (await db.execute(
            dokter_aktif_per_unit()
            .where(PenempatanDokter.unit_layanan_id == terpilih.Kunjungan.unit_layanan_id,
                   User.id != terpilih.Kunjungan.dokter_id)
            .order_by(User.nama_lengkap, User.id)
        )).all()
    boleh_diagnosis = user.role in pemeriksaan.PERAN_DIAGNOSIS
    if koreksi_vital is not None or koreksi_diagnosis is not None:
        if not boleh_tulis or (koreksi_diagnosis is not None and not boleh_diagnosis):
            raise HTTPException(403, "Anda tidak dapat mengoreksi catatan ini.")
    ip = request.client.host if request.client else None
    catatan = []
    tanda_vital = []
    diagnosis = []
    if terpilih and boleh_baca:
        catatan = (await db.scalars(
            select(CatatanSOAP)
            .where(CatatanSOAP.pasien_id == pasien_id, CatatanSOAP.kunjungan_id == kunjungan_id)
            .order_by(CatatanSOAP.created_at.desc(), CatatanSOAP.id.desc())
        )).all()
        tanda_vital = await pemeriksaan.tanda_vital_kunjungan(db, kunjungan_id)
        diagnosis = await pemeriksaan.diagnosis_kunjungan(db, kunjungan_id)
        for bagian in ("catatan_soap", "tanda_vital", "diagnosis"):
            await log(db, user, "view", bagian, None, pasien_id, ip)
    perjalanan = []
    cppt_awal = None
    if terpilih:
        mulai_periksa, cppt_awal = (await db.execute(
            select(mulai_periksa_tercatat(), cppt_pertama()).select_from(Kunjungan)
            .where(Kunjungan.id == kunjungan_id)
        )).one()
        perjalanan = kronologi(terpilih.Kunjungan, mulai_periksa, cppt_awal)
    vital_terakhir = next((catatan for catatan, _ in tanda_vital if catatan.digantikan_at is None), None)
    edit_vital = catatan_untuk_koreksi(tanda_vital, koreksi_vital)
    edit_diagnosis = catatan_untuk_koreksi(diagnosis, koreksi_diagnosis)
    await log(db, user, "view", "kunjungan" if terpilih else "pasien",
              kunjungan_id if terpilih else pasien_id, pasien_id, ip)
    await db.commit()

    return templates.TemplateResponse(request=request, name="pasien.html", context={
        "active_menu": "poli",
        "pasien": pasien,
        "riwayat": riwayat,
        "aktif": aktif,
        "terpilih": terpilih,
        "catatan": catatan,
        "perjalanan": perjalanan,
        "ada_cppt": cppt_awal is not None,
        "tanda_vital": tanda_vital,
        "vital_terakhir": vital_terakhir,
        "teks_vital_terakhir": pemeriksaan.teks_tanda_vital(vital_terakhir) if vital_terakhir else "",
        "diagnosis": diagnosis,
        "boleh_diagnosis": boleh_diagnosis,
        "edit_vital": edit_vital,
        "edit_diagnosis": edit_diagnosis,
        "boleh_daftar": boleh_daftar,
        "boleh_kelola_dpjp": boleh_kelola_dpjp,
        "kandidat_dpjp": kandidat_dpjp,
        "boleh_baca": boleh_baca,
        "boleh_tulis": boleh_tulis,
    })


def catatan_untuk_koreksi(rows, asal_id: int | None):
    if asal_id is None:
        return None
    for catatan, _ in rows:
        if catatan.id == asal_id and catatan.digantikan_at is None:
            return catatan
    raise HTTPException(404, "Catatan aktif tidak ditemukan pada kunjungan ini.")


@router.get("/api/cari-pasien", response_class=HTMLResponse)
async def api_cari_pasien(
    request: Request,
    q: str = "",
    tampilan: Literal["pilih"] | None = None,
    user: User = Depends(rawat_jalan.ANTREAN),
    db: AsyncSession = Depends(get_db),
):
    pilih = tampilan == "pilih"
    if pilih and user.role not in (Role.REGISTRAR, Role.ADMIN):
        raise HTTPException(403, "Anda tidak dapat memilih pasien untuk pendaftaran.")
    keyword = q.strip()
    hasil = []
    if keyword:
        kriteria = [
            Pasien.no_rm.icontains(keyword, autoescape=True),
            Pasien.nama_lengkap.icontains(keyword, autoescape=True),
        ]
        if not pilih:
            kriteria.append(Pasien.nik.icontains(keyword, autoescape=True))
        hasil = (await db.scalars(
            select(Pasien)
            .where(or_(*kriteria))
            .order_by((Pasien.no_rm == keyword.upper()).desc(), Pasien.id.desc())
            .limit(8)
        )).all()

    return templates.TemplateResponse(
        request=request,
        name="partials/pilihan_pasien.html" if pilih else "partials/hasil_cari_pasien.html",
        context={"q": keyword, "hasil": hasil},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/simpan-soap", dependencies=[Depends(verify_csrf)])
async def simpan_soap(
    request: Request,
    pasien_id: int = Form(...),
    kunjungan_id: int = Form(...),
    soap_data: str = Form(...),
    user: User = Depends(rawat_jalan.KLINIS),
    db: AsyncSession = Depends(get_db),
):
    try:
        parsed_json = json.loads(soap_data)
        if not isinstance(parsed_json, dict) or parsed_json.get("type") != "doc":
            raise ValueError
        render_tiptap_node(parsed_json)
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        raise HTTPException(422, "Format catatan SOAP tidak valid.") from None

    await kunci_kunjungan_aktif(db, pasien_id, kunjungan_id, status_baru="diperiksa")
    catatan = CatatanSOAP(
        pasien_id=pasien_id, kunjungan_id=kunjungan_id,
        dokter_nama=user.nama_lengkap, konten_tiptap=parsed_json,
    )
    db.add(catatan)
    await db.flush()
    await log(db, user, "create", "catatan_soap", catatan.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(url=f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#cppt", status_code=303)


async def kunci_kunjungan_aktif(
    db: AsyncSession, pasien_id: int, kunjungan_id: int, *, status_baru: str | None = None,
):
    """Serialize clinical writes with cancellation or completion of this visit."""
    matched = await db.scalar(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, Kunjungan.pasien_id == pasien_id,
               Kunjungan.jenis == "rawat_jalan", Kunjungan.status.in_(rawat_jalan.STATUS_AKTIF))
        .values(status=status_baru if status_baru is not None else Kunjungan.status)
        .returning(Kunjungan.id)
    )
    if matched is None:
        raise HTTPException(409, "Pilih kunjungan aktif milik pasien ini.")


UkuranBulat = Annotated[int | None, Form(ge=0, le=999)]
Suhu = Annotated[Decimal | None, Form(ge=0, max_digits=4, decimal_places=1)]
Berat = Annotated[Decimal | None, Form(ge=0, max_digits=5, decimal_places=1)]


async def siapkan_koreksi(
    db: AsyncSession, catatan: TandaVital | Diagnosis, koreksi_id: int | None, alasan: str | None,
) -> None:
    if koreksi_id is None:
        if alasan:
            raise HTTPException(422, "Pilih catatan untuk dikoreksi.")
        return
    if not alasan or not alasan.strip():
        raise HTTPException(422, "Isi alasan koreksi.")
    if not await pemeriksaan.tandai_digantikan(db, catatan, koreksi_id):
        raise HTTPException(409, "Catatan sudah diganti atau tidak tersedia pada kunjungan ini.")
    catatan.mengoreksi_id = koreksi_id
    catatan.alasan_koreksi = alasan.strip()


async def simpan_pemeriksaan(
    db: AsyncSession, request: Request, user: User, pasien_id: int, catatan: TandaVital | Diagnosis,
) -> None:
    nama_tabel = type(catatan).__tablename__
    db.add(catatan)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if isinstance(catatan, Diagnosis) and catatan.utama:
            raise HTTPException(409, "Kunjungan sudah memiliki diagnosis utama.") from None
        raise
    ip = request.client.host if request.client else None
    if catatan.mengoreksi_id is not None:
        await log(db, user, "correct", nama_tabel, catatan.mengoreksi_id, pasien_id, ip)
    await log(db, user, "create", nama_tabel, catatan.id, pasien_id, ip)
    await db.commit()


KoreksiId = Annotated[int | None, Form(gt=0)]
AlasanKoreksi = Annotated[str | None, Form(max_length=250)]


@router.post("/pasien/{pasien_id}/kunjungan/{kunjungan_id}/tanda-vital", dependencies=[Depends(verify_csrf)])
async def simpan_tanda_vital(
    request: Request, pasien_id: int, kunjungan_id: int,
    user: User = Depends(rawat_jalan.KLINIS), db: AsyncSession = Depends(get_db),
    sistolik: UkuranBulat = None, diastolik: UkuranBulat = None,
    nadi: UkuranBulat = None, respirasi: UkuranBulat = None,
    suhu: Suhu = None, saturasi: Annotated[int | None, Form(ge=0, le=100)] = None,
    berat: Berat = None, koreksi_id: KoreksiId = None, alasan_koreksi: AlasanKoreksi = None,
):
    if all(nilai is None for nilai in (sistolik, diastolik, nadi, respirasi, suhu, saturasi, berat)):
        raise HTTPException(422, "Isi setidaknya satu pengukuran.")
    if (sistolik is None) != (diastolik is None):
        raise HTTPException(422, "Isi tekanan darah sistolik dan diastolik bersama.")
    await kunci_kunjungan_aktif(db, pasien_id, kunjungan_id)
    catatan = TandaVital(
        kunjungan_id=kunjungan_id, dicatat_oleh_id=user.id, sistolik=sistolik,
        diastolik=diastolik, nadi=nadi, respirasi=respirasi, suhu=suhu,
        saturasi=saturasi, berat=berat,
    )
    await siapkan_koreksi(db, catatan, koreksi_id, alasan_koreksi)
    await simpan_pemeriksaan(db, request, user, pasien_id, catatan)
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#tanda-vital", status_code=303)


@router.post("/pasien/{pasien_id}/kunjungan/{kunjungan_id}/diagnosis", dependencies=[Depends(verify_csrf)])
async def simpan_diagnosis(
    request: Request, pasien_id: int, kunjungan_id: int,
    versi_icd: Annotated[Literal["10", "11"], Form()],
    kode_icd: Annotated[str, Form(pattern=r"^[a-zA-Z0-9]+(?:[.][a-zA-Z0-9]+)?$", max_length=15)],
    keterangan: Annotated[str, Form(min_length=1, max_length=150)],
    utama: Annotated[bool, Form()] = False,
    koreksi_id: KoreksiId = None, alasan_koreksi: AlasanKoreksi = None,
    user: User = Depends(otorisasi_diagnosis), db: AsyncSession = Depends(get_db),
):
    if not keterangan.strip():
        raise HTTPException(422, "Isi keterangan diagnosis.")
    await kunci_kunjungan_aktif(db, pasien_id, kunjungan_id)
    catatan = Diagnosis(kunjungan_id=kunjungan_id, dicatat_oleh_id=user.id, versi_icd=versi_icd,
                       kode_icd=kode_icd.upper(), keterangan=keterangan.strip(), utama=utama)
    await siapkan_koreksi(db, catatan, koreksi_id, alasan_koreksi)
    await simpan_pemeriksaan(db, request, user, pasien_id, catatan)
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#diagnosis", status_code=303)
