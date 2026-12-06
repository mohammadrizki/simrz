from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import and_, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import AdmisiRawatInap, Kunjungan, Lokasi, Pasien, Penjamin, PerpindahanRawatInap, Role, TempatTidur, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.routers.fasilitas import Kode, Nama
from app.services import cakupan_petugas as cakupan
from app.services.kunjungan import STATUS_AKTIF
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/rawat-inap")
PERAN_SELESAI = (*PERAN_DOKTER, Role.NURSE, Role.ADMIN)
PERAN_ADMISI = (Role.REGISTRAR, Role.ADMIN)
akses = require_user(*PERAN_SELESAI, Role.REGISTRAR)
petugas_admisi = require_user(*PERAN_ADMISI)
petugas_selesai = require_user(*PERAN_SELESAI)
admin = require_user(Role.ADMIN)


def data_admisi(user: User):
    return (
        select(AdmisiRawatInap, Kunjungan, TempatTidur, UnitLayanan, Lokasi)
        .join(Kunjungan, Kunjungan.id == AdmisiRawatInap.kunjungan_id)
        .join(TempatTidur, TempatTidur.id == AdmisiRawatInap.tempat_tidur_id)
        .join(UnitLayanan, UnitLayanan.id == Kunjungan.unit_layanan_id)
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .where(Kunjungan.jenis == "rawat_inap", cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )


@router.get("", response_class=HTMLResponse)
async def bangsal(
    request: Request, no_rm: Annotated[str, Query(max_length=20)] = "", riwayat: bool = False,
    sebelum: Annotated[int | None, Query(gt=0)] = None,
    user: User = Depends(akses), db: AsyncSession = Depends(get_db),
):
    wards = (await db.execute(
        select(UnitLayanan, Lokasi).join(Lokasi)
        .where(UnitLayanan.jenis == "rawat_inap", cakupan.unit_diizinkan(UnitLayanan.id, user))
        .order_by(Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )).all()
    lokasi = (await db.scalars(select(Lokasi).order_by(Lokasi.nama, Lokasi.id))).all() if user.role == Role.ADMIN else []
    rows = []
    available = []
    berikut = None
    if riwayat:
        query = data_admisi(user).add_columns(Pasien).join(Pasien, Pasien.id == AdmisiRawatInap.pasien_id)
        query = query.where(AdmisiRawatInap.selesai_at.is_not(None))
        if sebelum is not None:
            query = query.where(AdmisiRawatInap.kunjungan_id < sebelum)
        rows = (await db.execute(query.order_by(AdmisiRawatInap.kunjungan_id.desc()).limit(51))).all()
        berikut = rows[49].AdmisiRawatInap.kunjungan_id if len(rows) > 50 else None
        rows = rows[:50]
    elif wards:
        rows = (await db.execute(
            select(TempatTidur, UnitLayanan, Lokasi, AdmisiRawatInap, Kunjungan, Pasien)
            .join(UnitLayanan, UnitLayanan.id == TempatTidur.unit_id)
            .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
            .outerjoin(AdmisiRawatInap, and_(AdmisiRawatInap.tempat_tidur_id == TempatTidur.id,
                                             AdmisiRawatInap.selesai_at.is_(None)))
            .outerjoin(Kunjungan, Kunjungan.id == AdmisiRawatInap.kunjungan_id)
            .outerjoin(Pasien, Pasien.id == AdmisiRawatInap.pasien_id)
            .where(TempatTidur.unit_id.in_([item.id for item, _ in wards]))
            .order_by(Lokasi.nama, UnitLayanan.nama, TempatTidur.kode, TempatTidur.id)
        )).all()
        available = [row for row in rows if row.AdmisiRawatInap is None]
    return templates.TemplateResponse(
        request=request, name="rawat_inap.html",
        context={"active_menu": "rawat_inap", "rows": rows, "bangsal": wards, "lokasi": lokasi,
                 "tersedia": available, "riwayat": riwayat, "berikut": berikut,
                 "boleh_admisi": user.role in PERAN_ADMISI, "admin": user.role == Role.ADMIN,
                 "no_rm": no_rm, "id_permintaan": uuid4()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/bangsal", dependencies=[Depends(verify_csrf)])
async def tambah_bangsal(
    request: Request, lokasi_id: Annotated[int, Form(gt=0)], kode: Kode, nama: Nama,
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    if await db.get(Lokasi, lokasi_id) is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    ward = UnitLayanan(lokasi_id=lokasi_id, kode=kode.upper(), nama=nama, jenis="rawat_inap")
    db.add(ward)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Kode unit sudah digunakan di lokasi ini.") from None
    await log(db, user, "create_ward", "unit_layanan", ward.id, ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/rawat-inap#bangsal", status_code=303)


@router.post("/tempat-tidur", dependencies=[Depends(verify_csrf)])
async def tambah_tempat_tidur(
    request: Request, unit_id: Annotated[int, Form(gt=0)], kode: Kode,
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    ward = await db.get(UnitLayanan, unit_id)
    if ward is None or ward.jenis != "rawat_inap":
        raise HTTPException(422, "Pilih bangsal rawat inap.")
    bed = TempatTidur(unit_id=unit_id, kode=kode.upper())
    db.add(bed)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Kode tempat tidur sudah digunakan di bangsal ini.") from None
    await log(db, user, "create", "tempat_tidur", bed.id, ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/rawat-inap#bangsal", status_code=303)


def respons_admisi(request: Request, visit: Kunjungan, *, langsung: bool):
    if request.headers.get("accept") == "application/json":
        data = {"unit_id": visit.unit_layanan_id, "unit": visit.poli}
        if langsung:
            data["url"] = f"/rawat-inap/admisi/{visit.id}"
        return JSONResponse(data, headers={"Cache-Control": "no-store"})
    return RedirectResponse(f"/rawat-inap/admisi/{visit.id}", status_code=303)


async def admisi_tersimpan(db: AsyncSession, nomor: str, pasien_id: int, bed_id: int, asal_id: int | None, penjamin_id: int | None):
    row = (await db.execute(
        select(Kunjungan, AdmisiRawatInap)
        .outerjoin(AdmisiRawatInap, AdmisiRawatInap.kunjungan_id == Kunjungan.id)
        .where(Kunjungan.no_kunjungan == nomor)
    )).one_or_none()
    if row is None:
        return None
    visit, admisi = row
    if (visit.jenis != "rawat_inap" or visit.pasien_id != pasien_id or not admisi
            or (asal_id is None and visit.penjamin_id != penjamin_id)
            or admisi.tempat_tidur_id != bed_id or admisi.kunjungan_asal_id != asal_id):
        raise HTTPException(409, "Nomor pengiriman sudah digunakan.")
    return visit


def kunjungan_asal_admisi(user: User, kunjungan_id: int):
    return select(Kunjungan).where(
        Kunjungan.id == kunjungan_id, Kunjungan.jenis.in_(("rawat_jalan", "igd")),
        cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
    )


@router.get("/admisi/dari/{kunjungan_id}", response_class=HTMLResponse)
async def formulir_admisi_antrean(
    request: Request, kunjungan_id: int,
    user: User = Depends(petugas_admisi), db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(kunjungan_asal_admisi(user, kunjungan_id).add_columns(Pasien)
                            .join(Pasien, Pasien.id == Kunjungan.pasien_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Kunjungan asal tidak ditemukan.")
    asal, pasien = row
    if asal.status not in STATUS_AKTIF or await db.scalar(select(AdmisiRawatInap.kunjungan_id).where(
        AdmisiRawatInap.pasien_id == pasien.id, AdmisiRawatInap.selesai_at.is_(None),
    ).limit(1)):
        raise HTTPException(409, "Kunjungan asal sudah berakhir atau pasien sudah dirawat.")
    return templates.TemplateResponse(
        request=request, name="partials/admisi_antrean.html", headers={"Cache-Control": "no-store"},
        context={"asal": asal, "pasien": pasien, "id_permintaan": uuid4(),
                 "tempat_tersedia": await bed_tersedia_di_lokasi(db, user, asal.lokasi_id)},
    )


@router.post("/admisi", dependencies=[Depends(verify_csrf)])
async def buat_admisi(
    request: Request, no_rm: Annotated[str, Form(min_length=1, max_length=20)],
    tempat_tidur_id: Annotated[int, Form(gt=0)], id_permintaan: Annotated[UUID, Form()],
    kunjungan_asal_id: Annotated[int | None, Form(gt=0)] = None,
    alasan_admisi: Annotated[str | None, Form(max_length=250)] = None,
    penjamin_id: Annotated[int | None, Form(gt=0)] = None,
    user: User = Depends(petugas_admisi), db: AsyncSession = Depends(get_db),
):
    ward = await db.scalar(
        select(UnitLayanan).join(TempatTidur, TempatTidur.unit_id == UnitLayanan.id)
        .where(TempatTidur.id == tempat_tidur_id, UnitLayanan.jenis == "rawat_inap")
    )
    if ward is None or not await cakupan.kunci_akses_pendaftaran(db, user, ward.id):
        raise HTTPException(404, "Tempat tidur tidak tersedia.")
    pasien_id = await db.scalar(select(Pasien.id).where(Pasien.no_rm == no_rm.strip().upper()))
    if pasien_id is None:
        raise HTTPException(404, "Nomor rekam medis tidak ditemukan.")
    penjamin = await db.get(Penjamin, penjamin_id) if penjamin_id is not None else None
    if penjamin_id is not None and (penjamin is None or kunjungan_asal_id is not None):
        raise HTTPException(422, "Penjamin tidak tersedia untuk admisi tersebut.")
    asal = None
    if kunjungan_asal_id is not None:
        alasan_admisi = (alasan_admisi or "").strip()
        if not alasan_admisi:
            raise HTTPException(422, "Isi alasan admisi.")
        asal = await db.scalar(kunjungan_asal_admisi(user, kunjungan_asal_id).with_for_update())
        if (asal is None or asal.pasien_id != pasien_id or asal.lokasi_id != ward.lokasi_id
                or (cakupan.dibatasi(user) and asal.unit_layanan_id != ward.id
                    and not await cakupan.kunci_akses_pendaftaran(db, user, asal.unit_layanan_id))):
            raise HTTPException(404, "Kunjungan asal atau bangsal tujuan tidak tersedia di lokasi ini.")
    nomor = str(id_permintaan)
    sebelumnya = await admisi_tersimpan(db, nomor, pasien_id, tempat_tidur_id, kunjungan_asal_id, penjamin_id)
    if sebelumnya is not None:
        return respons_admisi(request, sebelumnya, langsung=kunjungan_asal_id is None)

    if asal is not None:
        diakhiri = await db.scalar(update(Kunjungan).where(
            Kunjungan.id == asal.id, Kunjungan.status.in_(STATUS_AKTIF),
        ).values(status="selesai", keluar_at=datetime.now(UTC),
                 disposisi_igd="rawat_inap" if asal.jenis == "igd" else None).returning(Kunjungan.id))
        if diakhiri is None:
            raise HTTPException(409, "Kunjungan asal sudah berakhir.")
    visit = Kunjungan(no_kunjungan=nomor, pasien_id=pasien_id, lokasi_id=ward.lokasi_id, unit_layanan_id=ward.id,
                      jenis="rawat_inap", kelas_encounter="IMP", status="diperiksa", poli=ward.nama,
                      penjamin_id=asal.penjamin_id if asal else penjamin_id,
                      penjamin=asal.penjamin if asal else (penjamin.nama if penjamin else None))
    db.add(visit)
    try:
        await db.flush()
        db.add(AdmisiRawatInap(kunjungan_id=visit.id, pasien_id=pasien_id, tempat_tidur_id=tempat_tidur_id,
                               kunjungan_asal_id=kunjungan_asal_id, alasan_admisi=alasan_admisi))
        await db.flush()
    except IntegrityError:
        await db.rollback()
        sebelumnya = await admisi_tersimpan(db, nomor, pasien_id, tempat_tidur_id, kunjungan_asal_id, penjamin_id)
        if sebelumnya is not None:
            return respons_admisi(request, sebelumnya, langsung=kunjungan_asal_id is None)
        bentrok = await db.scalar(select(AdmisiRawatInap.kunjungan_id).where(
            AdmisiRawatInap.selesai_at.is_(None),
            or_(AdmisiRawatInap.pasien_id == pasien_id, AdmisiRawatInap.tempat_tidur_id == tempat_tidur_id),
        ).limit(1))
        if bentrok is not None:
            raise HTTPException(409, "Pasien sudah dirawat atau tempat tidur sudah terisi.") from None
        raise
    await log(db, user, "admit", "kunjungan", visit.id, pasien_id, request.client.host if request.client else None)
    if asal is not None:
        await log(db, user, "admit_from_visit", "kunjungan", asal.id, pasien_id,
                  request.client.host if request.client else None)
    respons = respons_admisi(request, visit, langsung=kunjungan_asal_id is None)
    await db.commit()
    return respons


async def bed_tersedia_di_lokasi(db: AsyncSession, user: User, lokasi_id: int | None):
    terisi = select(AdmisiRawatInap.kunjungan_id).where(
        AdmisiRawatInap.tempat_tidur_id == TempatTidur.id,
        AdmisiRawatInap.selesai_at.is_(None),
    ).exists()
    stmt = (
        select(TempatTidur, UnitLayanan.nama).join(UnitLayanan, UnitLayanan.id == TempatTidur.unit_id)
        .where(UnitLayanan.jenis == "rawat_inap", cakupan.unit_diizinkan(UnitLayanan.id, user), ~terisi)
        .order_by(UnitLayanan.nama, TempatTidur.kode, TempatTidur.id)
    )
    if lokasi_id is not None:
        stmt = stmt.where(UnitLayanan.lokasi_id == lokasi_id)
    return (await db.execute(stmt)).all()


async def perpindahan_terakhir_id(db: AsyncSession, kunjungan_id: int) -> int:
    terakhir = await db.scalar(select(PerpindahanRawatInap.id)
                              .where(PerpindahanRawatInap.kunjungan_id == kunjungan_id)
                              .order_by(PerpindahanRawatInap.id.desc()).limit(1))
    return terakhir or 0


@router.get("/admisi/{kunjungan_id}/pindah", response_class=HTMLResponse)
async def formulir_pindah(
    request: Request, kunjungan_id: int,
    user: User = Depends(petugas_selesai), db: AsyncSession = Depends(get_db),
):
    versi = select(PerpindahanRawatInap.id).where(
        PerpindahanRawatInap.kunjungan_id == kunjungan_id,
    ).order_by(PerpindahanRawatInap.id.desc()).limit(1).scalar_subquery()
    row = (await db.execute(data_admisi(user).add_columns(Pasien, versi)
                            .join(Pasien, Pasien.id == AdmisiRawatInap.pasien_id)
                            .where(AdmisiRawatInap.kunjungan_id == kunjungan_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Admisi rawat inap tidak ditemukan.")
    admisi, visit, bed, ward, lokasi, pasien, terakhir = row
    if admisi.selesai_at is not None or visit.status != "diperiksa":
        raise HTTPException(409, "Perpindahan hanya bisa dicatat untuk admisi aktif.")
    return templates.TemplateResponse(
        request=request, name="partials/pindah_antrean.html", headers={"Cache-Control": "no-store"},
        context={"visit": visit, "bed": bed, "ward": ward, "pasien": pasien,
                 "tempat_tersedia": await bed_tersedia_di_lokasi(db, user, lokasi.id),
                 "perpindahan_terakhir": terakhir or 0},
    )


@router.get("/admisi/{kunjungan_id}", response_class=HTMLResponse)
async def detail_admisi(
    request: Request, kunjungan_id: int, user: User = Depends(akses), db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(data_admisi(user).add_columns(Pasien)
                            .join(Pasien, Pasien.id == AdmisiRawatInap.pasien_id)
                            .where(AdmisiRawatInap.kunjungan_id == kunjungan_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Admisi rawat inap tidak ditemukan.")
    admisi, visit, bed, ward, lokasi, pasien = row
    kunjungan_asal = await db.scalar(kunjungan_asal_admisi(user, admisi.kunjungan_asal_id)) if admisi.kunjungan_asal_id else None
    dari, ke = aliased(TempatTidur), aliased(TempatTidur)
    asal, tujuan = aliased(UnitLayanan), aliased(UnitLayanan)
    perpindahan = (await db.execute(
        select(PerpindahanRawatInap, dari.kode, asal.nama, ke.kode, tujuan.nama, User.nama_lengkap)
        .join(dari, dari.id == PerpindahanRawatInap.dari_tempat_tidur_id)
        .join(asal, asal.id == dari.unit_id)
        .join(ke, ke.id == PerpindahanRawatInap.ke_tempat_tidur_id)
        .join(tujuan, tujuan.id == ke.unit_id)
        .join(User, User.id == PerpindahanRawatInap.petugas_id)
        .where(PerpindahanRawatInap.kunjungan_id == kunjungan_id)
        .order_by(PerpindahanRawatInap.id.desc())
    )).all()
    tempat_tersedia = []
    if user.role in PERAN_SELESAI and admisi.selesai_at is None:
        tempat_tersedia = await bed_tersedia_di_lokasi(db, user, visit.lokasi_id)
    await log(db, user, "view", "kunjungan", visit.id, pasien.id, request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="admisi_rawat_inap.html", headers={"Cache-Control": "no-store"},
        context={"active_menu": "rawat_inap", "admisi": admisi, "visit": visit, "bed": bed, "ward": ward,
                 "lokasi": lokasi, "pasien": pasien, "boleh_selesai": user.role in PERAN_SELESAI,
                 "perpindahan": perpindahan, "tempat_tersedia": tempat_tersedia, "kunjungan_asal": kunjungan_asal,
                 "perpindahan_terakhir": perpindahan[0].PerpindahanRawatInap.id if perpindahan else 0},
    )


@router.post("/admisi/{kunjungan_id}/selesai", dependencies=[Depends(verify_csrf)])
async def selesaikan(
    request: Request, kunjungan_id: int, user: User = Depends(petugas_selesai), db: AsyncSession = Depends(get_db),
):
    selesai = datetime.now(UTC)
    cakupan_visit = (
        Kunjungan.id == kunjungan_id, Kunjungan.jenis == "rawat_inap",
        cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
    )
    pasien_id = await db.scalar(
        update(AdmisiRawatInap).where(
            AdmisiRawatInap.kunjungan_id == kunjungan_id, AdmisiRawatInap.selesai_at.is_(None),
            AdmisiRawatInap.kunjungan_id.in_(select(Kunjungan.id).where(*cakupan_visit)),
        ).values(selesai_at=selesai).returning(AdmisiRawatInap.pasien_id)
    )
    if pasien_id is None:
        if await db.scalar(select(Kunjungan.id).where(*cakupan_visit)) is None:
            raise HTTPException(404, "Admisi rawat inap tidak ditemukan.")
        raise HTTPException(409, "Admisi sudah selesai.")
    visit = await db.scalar(update(Kunjungan).where(*cakupan_visit, Kunjungan.status == "diperiksa")
                            .values(status="selesai", keluar_at=selesai).returning(Kunjungan.id))
    if visit is None:
        raise HTTPException(409, "Status kunjungan telah berubah.")
    await log(db, user, "finish_inpatient", "kunjungan", visit, pasien_id, request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/rawat-inap/admisi/{kunjungan_id}", status_code=303)


@router.post("/admisi/{kunjungan_id}/pindah", dependencies=[Depends(verify_csrf)])
async def pindah_tempat_tidur(
    request: Request, kunjungan_id: int,
    tempat_tidur_id: Annotated[int, Form(gt=0)],
    perpindahan_terakhir: Annotated[int, Form(ge=0)],
    alasan: Annotated[str, Form(min_length=1, max_length=250)],
    user: User = Depends(petugas_selesai), db: AsyncSession = Depends(get_db),
):
    alasan = alasan.strip()
    if not alasan:
        raise HTTPException(422, "Isi alasan perpindahan.")
    dalam_cakupan = (Kunjungan.id == kunjungan_id, Kunjungan.jenis == "rawat_inap",
                     cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    # Completion and transfer lock the same admission row before changing the visit.
    aktif = await db.scalar(update(AdmisiRawatInap).where(
        AdmisiRawatInap.kunjungan_id == kunjungan_id, AdmisiRawatInap.selesai_at.is_(None),
        AdmisiRawatInap.kunjungan_id.in_(select(Kunjungan.id).where(*dalam_cakupan)),
    ).values(tempat_tidur_id=AdmisiRawatInap.tempat_tidur_id).returning(AdmisiRawatInap.tempat_tidur_id))
    visit = await db.scalar(select(Kunjungan).where(*dalam_cakupan))
    if visit is None:
        raise HTTPException(404, "Admisi rawat inap tidak ditemukan.")
    if aktif is None or visit.status != "diperiksa":
        raise HTTPException(409, "Perpindahan hanya bisa dicatat untuk admisi aktif.")
    terakhir = await perpindahan_terakhir_id(db, kunjungan_id)
    if terakhir != perpindahan_terakhir or aktif == tempat_tidur_id:
        raise HTTPException(409, "Posisi pasien telah berubah atau tempat tidur tujuan sama.")
    ward = await db.scalar(
        select(UnitLayanan).join(TempatTidur, TempatTidur.unit_id == UnitLayanan.id)
        .where(TempatTidur.id == tempat_tidur_id, UnitLayanan.lokasi_id == visit.lokasi_id,
               UnitLayanan.jenis == "rawat_inap", cakupan.unit_diizinkan(UnitLayanan.id, user))
    )
    if ward is None:
        raise HTTPException(404, "Tempat tidur tujuan tidak tersedia di lokasi ini.")
    try:
        await db.execute(update(AdmisiRawatInap).where(AdmisiRawatInap.kunjungan_id == kunjungan_id)
                         .values(tempat_tidur_id=tempat_tidur_id))
    except IntegrityError as error:
        await db.rollback()
        if any(nama in str(error.orig) for nama in ("uq_admisi_bed_aktif", "admisi_rawat_inap.tempat_tidur_id")):
            raise HTTPException(409, "Tempat tidur tujuan sudah terisi.") from None
        raise
    berubah = await db.scalar(
        update(Kunjungan).where(*dalam_cakupan, Kunjungan.status == "diperiksa",
                                cakupan.unit_diizinkan(literal(ward.id), user))
        .values(unit_layanan_id=ward.id, poli=ward.nama).returning(Kunjungan.id)
    )
    if berubah is None:
        raise HTTPException(409, "Status atau akses bangsal telah berubah.")
    catatan = PerpindahanRawatInap(
        kunjungan_id=kunjungan_id, dari_tempat_tidur_id=aktif, ke_tempat_tidur_id=tempat_tidur_id,
        petugas_id=user.id, alasan=alasan, dipindah_at=datetime.now(UTC),
    )
    db.add(catatan)
    await db.flush()
    await log(db, user, "transfer", "perpindahan_rawat_inap", catatan.id, visit.pasien_id,
              request.client.host if request.client else None)
    tujuan = {"unit_id": ward.id, "unit": ward.nama}
    await db.commit()
    if request.headers.get("accept") == "application/json":
        return JSONResponse(tujuan,
                            headers={"Cache-Control": "no-store"})
    return RedirectResponse(f"/rawat-inap/admisi/{kunjungan_id}", status_code=303)
