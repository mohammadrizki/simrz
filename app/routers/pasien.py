import json
import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import case, func, literal, or_, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import AdmisiRawatInap, AmendemenHasilPenunjang, CatatanSOAP, Diagnosis, KatalogICD, Kunjungan, Lokasi, MutasiStokObat, Pasien, PenempatanDokter, PermintaanPenunjang, Resep, ReturObat, Role, TandaVital, TautanIdentitas, TelaahResep, TinjauanDuplikat, Triase, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.routers import farmasi, penunjang, rawat_inap, rawat_jalan
from app.services import cakupan_petugas as cakupan
from app.services.profil_fasilitas import layanan_lokasi
from app.services import identitas_pasien, konsolidasi_pasien, pemeriksaan, triase as layanan_triase, wilayah
from app.services.fasilitas import dokter_aktif_per_unit
from app.services.kunjungan import admisi_tercatat, cppt_pertama, kronologi, mulai_periksa_tercatat, triase_pertama
from app.services.workflow import log
from app.templating import templates
from app.utils.tiptap_renderer import render_tiptap_node

router = APIRouter()
admin_identitas = require_user(Role.ADMIN)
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
    pasien = await db.scalar(select(Pasien).where(
        Pasien.id == pasien_id, cakupan.pasien_diizinkan(Pasien.id, user),
    ))
    if pasien is None:
        raise HTTPException(404, "Pasien tidak ditemukan.")

    rekam_rujukan = (await db.execute(
        select(Pasien.id, Pasien.no_rm)
        .join(TinjauanDuplikat, TinjauanDuplikat.kandidat_id == Pasien.id)
        .join(TautanIdentitas, TautanIdentitas.tinjauan_id == TinjauanDuplikat.id)
        .where(TautanIdentitas.sementara_id == pasien_id, TautanIdentitas.aktif.is_(True),
               cakupan.pasien_diizinkan(Pasien.id, user))
    )).one_or_none()

    rekam_tertaut = (await db.execute(
        select(Pasien.id, Pasien.no_rm)
        .join(TautanIdentitas, TautanIdentitas.sementara_id == Pasien.id)
        .join(TinjauanDuplikat, TinjauanDuplikat.id == TautanIdentitas.tinjauan_id)
        .where(TinjauanDuplikat.kandidat_id == pasien_id, TautanIdentitas.aktif.is_(True),
               cakupan.pasien_diizinkan(Pasien.id, user))
        .order_by(Pasien.no_rm)
    )).all()

    riwayat = (await db.execute(
        select(Kunjungan, Lokasi.nama.label("lokasi"), User.nama_lengkap.label("dokter"))
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .outerjoin(User, User.id == Kunjungan.dokter_id)
        .where(Kunjungan.pasien_id == pasien_id, Kunjungan.jenis.in_(("rawat_jalan", "igd", "rawat_inap")),
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .order_by(Kunjungan.masuk_at.desc(), Kunjungan.id.desc())
    )).all()
    terpilih = next((row for row in riwayat if row.Kunjungan.id == kunjungan_id), None)
    if kunjungan_id is not None and terpilih is None:
        raise HTTPException(404, "Kunjungan tidak ditemukan untuk pasien ini.")

    riwayat_inap = (await db.execute(
        rawat_inap.data_admisi(user).where(AdmisiRawatInap.pasien_id == pasien_id)
        .order_by(Kunjungan.masuk_at.desc(), Kunjungan.id.desc())
    )).all()
    aktif = [row for row in riwayat if row.Kunjungan.status in rawat_jalan.STATUS_AKTIF]
    boleh_baca = user.role in rawat_jalan.PERAN_KLINIS
    kunjungan_aktif = terpilih is not None and terpilih.Kunjungan.status in rawat_jalan.STATUS_AKTIF
    kunjungan_igd = terpilih is not None and terpilih.Kunjungan.jenis == "igd"
    kunjungan_inap = terpilih is not None and terpilih.Kunjungan.jenis == "rawat_inap"
    boleh_tulis_triase = kunjungan_igd and kunjungan_aktif and boleh_baca
    boleh_tulis_vital = kunjungan_aktif and boleh_baca
    boleh_tulis = boleh_tulis_vital and (not kunjungan_igd or terpilih.Kunjungan.status == "diperiksa")
    kunjungan_selesai = terpilih is not None and terpilih.Kunjungan.status == "selesai"
    boleh_koreksi = boleh_baca and (kunjungan_aktif or kunjungan_selesai)
    boleh_daftar = user.role in (Role.REGISTRAR, Role.ADMIN)
    boleh_admisi = boleh_daftar and not any(admisi.selesai_at is None for admisi, *_ in riwayat_inap) and bool(
        await db.scalar(select(UnitLayanan.id).where(
            UnitLayanan.jenis == "rawat_inap", cakupan.unit_diizinkan(UnitLayanan.id, user),
        ).limit(1))
    )
    kandidat_dpjp = []
    boleh_kelola_dpjp = boleh_daftar and not (kunjungan_igd or kunjungan_inap) and kunjungan_aktif and terpilih.Kunjungan.unit_layanan_id is not None
    if boleh_kelola_dpjp:
        kandidat_dpjp = (await db.execute(
            dokter_aktif_per_unit()
            .where(PenempatanDokter.unit_layanan_id == terpilih.Kunjungan.unit_layanan_id,
                   User.id != terpilih.Kunjungan.dokter_id)
            .order_by(User.nama_lengkap, User.id)
        )).all()
    boleh_diagnosis = user.role in pemeriksaan.PERAN_DIAGNOSIS
    if koreksi_vital is not None or koreksi_diagnosis is not None:
        if not boleh_koreksi or (koreksi_diagnosis is not None and not boleh_diagnosis):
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
    permintaan_penunjang = []
    amendemen_penunjang = {}
    if terpilih and boleh_baca:
        permintaan_penunjang = (await db.execute(
            select(PermintaanPenunjang, User.nama_lengkap)
            .outerjoin(User, User.id == PermintaanPenunjang.hasil_oleh_id)
            .where(PermintaanPenunjang.kunjungan_id == kunjungan_id)
            .order_by(PermintaanPenunjang.id.desc())
        )).all()
        if permintaan_penunjang:
            riwayat = await db.execute(penunjang.kueri_amendemen().where(
                AmendemenHasilPenunjang.permintaan_id.in_([order.id for order, _ in permintaan_penunjang]),
            ))
            for item, petugas in riwayat:
                amendemen_penunjang.setdefault(item.permintaan_id, []).append((item, petugas))
        for permintaan, _ in permintaan_penunjang:
            if permintaan.hasil_at is not None:
                await log(db, user, "view_result", "permintaan_penunjang", permintaan.id, pasien_id, ip)
    daftar_resep = []
    if terpilih and boleh_baca:
        catatan_telaah = (select(TelaahResep.catatan).where(TelaahResep.resep_id == Resep.id)
                          .order_by(TelaahResep.id.desc()).limit(1).scalar_subquery())
        jumlah_retur = (
            select(func.sum(ReturObat.jumlah)).join(MutasiStokObat, MutasiStokObat.id == ReturObat.mutasi_id)
            .where(MutasiStokObat.resep_id == Resep.id).scalar_subquery()
        )
        daftar_resep = (await db.execute(
            select(Resep, User.nama_lengkap, catatan_telaah, jumlah_retur).join(User, User.id == Resep.penulis_id)
            .where(Resep.kunjungan_id == kunjungan_id).order_by(Resep.id.desc())
        )).all()
    warna_triase, sop_triase = await layanan_triase.konfigurasi(db) if kunjungan_igd else ((), {})
    riwayat_triase = []
    if kunjungan_igd and boleh_baca:
        riwayat_triase = (await db.execute(
            select(Triase, User.nama_lengkap).join(User, User.id == Triase.petugas_id)
            .where(Triase.kunjungan_id == kunjungan_id).order_by(Triase.id.desc())
        )).all()
        await log(db, user, "view", "triase", riwayat_triase[0].Triase.id if riwayat_triase else None,
                  pasien_id, ip)
    perjalanan = []
    cppt_awal = None
    if terpilih:
        mulai_periksa, cppt_awal, triase_awal = (await db.execute(
            select(mulai_periksa_tercatat(), cppt_pertama(), triase_pertama()).select_from(Kunjungan)
            .where(Kunjungan.id == kunjungan_id)
        )).one()
        perjalanan = kronologi(terpilih.Kunjungan, mulai_periksa, cppt_awal, triase_awal if kunjungan_igd and boleh_baca else None)
    vital_terakhir = next((catatan for catatan, _ in tanda_vital if catatan.digantikan_at is None), None)
    layanan_aktif = await layanan_lokasi(db, terpilih.Kunjungan.lokasi_id) if boleh_tulis else {}
    edit_vital = catatan_untuk_koreksi(tanda_vital, koreksi_vital)
    edit_diagnosis = catatan_untuk_koreksi(diagnosis, koreksi_diagnosis)
    await log(db, user, "view", "kunjungan" if terpilih else "pasien",
              kunjungan_id if terpilih else pasien_id, pasien_id, ip)
    await db.commit()

    awal_triase = riwayat_triase[-1].Triase if riwayat_triase else None
    jejak_waktu_igd = layanan_triase.jejak_waktu(
        terpilih.Kunjungan,
        awal_triase.mulai_at if awal_triase else None,
        awal_triase.dicatat_at if awal_triase else None,
        riwayat_triase[0].Triase.prioritas if riwayat_triase else None,
    ) if kunjungan_igd and boleh_baca else None
    return templates.TemplateResponse(request=request, name="pasien.html", headers={"Cache-Control": "no-store"}, context={
        "active_menu": "poli",
        "pasien": pasien,
        "riwayat": riwayat,
        "riwayat_inap": riwayat_inap,
        "rekam_tertaut": rekam_tertaut,
        "rekam_rujukan": rekam_rujukan,
        "aktif": aktif,
        "terpilih": terpilih,
        "catatan": catatan,
        "perjalanan": perjalanan,
        "riwayat_triase": riwayat_triase, "jejak_waktu_igd": jejak_waktu_igd, "warna_triase": warna_triase, "sop_triase": sop_triase,
        "iitt": layanan_triase if warna_triase == layanan_triase.WARNA_IITT else None,
        "petugas_triase": user, "layanan_triase": layanan_triase, "alur_iitt": layanan_triase.ALUR_IITT, "temuan_iitt": layanan_triase.TEMUAN_IITT,
        "disposisi_igd": layanan_triase.DISPOSISI,
        "boleh_catat_dokter_igd": user.role in PERAN_DOKTER,
        "permintaan_penunjang": permintaan_penunjang,
        "amendemen_penunjang": amendemen_penunjang,
        "daftar_resep": daftar_resep,
        "boleh_tulis_resep": user.role in farmasi.PERAN_RESEP and layanan_aktif.get("farmasi", False),
        "boleh_batal_resep": user.role in farmasi.PERAN_RESEP,
        "layanan_aktif": layanan_aktif,
        "id_permintaan_resep": uuid4(),
        "id_permintaan_tray_resep": uuid4(),
        "id_permintaan_penunjang_soap": uuid4(),
        "boleh_minta_penunjang": user.role in penunjang.PERAN_PEMINTA
        and any(layanan_aktif.get(jenis) for jenis in ("laboratorium", "radiologi")),
        "boleh_batal_penunjang": user.role in penunjang.PERAN_PEMINTA,
        "ada_cppt": cppt_awal is not None,
        "tanda_vital": tanda_vital,
        "vital_terakhir": vital_terakhir,
        "teks_vital_terakhir": pemeriksaan.teks_tanda_vital(vital_terakhir) if vital_terakhir else "",
        "diagnosis": diagnosis,
        "boleh_diagnosis": boleh_diagnosis,
        "edit_vital": edit_vital,
        "edit_diagnosis": edit_diagnosis,
        "boleh_daftar": boleh_daftar,
        "boleh_admisi": boleh_admisi,
        "boleh_kelola_dpjp": boleh_kelola_dpjp,
        "kandidat_dpjp": kandidat_dpjp,
        "boleh_baca": boleh_baca,
        "boleh_tulis": boleh_tulis,
        "boleh_tulis_vital": boleh_tulis_vital,
        "boleh_tulis_triase": boleh_tulis_triase,
        "kunjungan_igd": kunjungan_igd,
        "kunjungan_inap": kunjungan_inap,
        "boleh_koreksi": boleh_koreksi,
        "kunjungan_selesai": kunjungan_selesai,
    })


async def pasien_identitas_sementara(db: AsyncSession, pasien_id: int) -> Pasien:
    pasien = await db.get(Pasien, pasien_id)
    if pasien is None:
        raise HTTPException(404, "Pasien tidak ditemukan.")
    if pasien.dasar_identitas != "tidak_dikenal":
        raise HTTPException(409, "Rekam pasien ini tidak berstatus identitas sementara.")
    return pasien


async def kunci_identitas_sementara(db: AsyncSession, pasien_id: int) -> None:
    sumber = await db.scalar(update(Pasien)
        .where(Pasien.id == pasien_id, Pasien.dasar_identitas == "tidak_dikenal")
        .values(dasar_identitas=Pasien.dasar_identitas)
        .returning(Pasien.id))
    if sumber is None:
        raise HTTPException(409, "Rekam pasien ini tidak lagi berstatus identitas sementara.")


def tautan_aktif(pasien_id: int):
    return select(TautanIdentitas.sementara_id).where(
        TautanIdentitas.sementara_id == pasien_id, TautanIdentitas.aktif.is_(True),
    ).exists()


def formulir_pemutakhiran(
    request: Request, pasien: Pasien, data: dict[str, str], *,
    galat: str | None = None, status: int = 200, duplikat_id: int | None = None,
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request, name="pemutakhiran_identitas.html", status_code=status,
        context={"active_menu": "poli", "pasien": pasien, "input_pasien": data,
                 "pemutakhiran": True, "galat": galat, "duplikat_id": duplikat_id},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/pasien/{pasien_id}/identitas", response_class=HTMLResponse)
async def ubah_identitas_sementara(
    request: Request, pasien_id: int,
    user: User = Depends(rawat_jalan.LOKET), db: AsyncSession = Depends(get_db),
):
    pasien = await pasien_identitas_sementara(db, pasien_id)
    if await db.scalar(select(tautan_aktif(pasien_id))):
        raise HTTPException(409, "Identitas sudah ditautkan ke rekam rujukan.")
    await log(db, user, "view", "pasien", pasien_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return formulir_pemutakhiran(request, pasien, identitas_pasien.nilai_pemutakhiran(pasien))


@router.post("/pasien/{pasien_id}/identitas", dependencies=[Depends(verify_csrf)])
async def simpan_identitas_sementara(
    request: Request, pasien_id: int,
    user: User = Depends(rawat_jalan.LOKET), db: AsyncSession = Depends(get_db),
):
    pasien = await pasien_identitas_sementara(db, pasien_id)
    data = identitas_pasien.baca_form(await request.form())
    try:
        identitas = identitas_pasien.validasi(data, boleh_sementara=False)
    except ValueError as error:
        return formulir_pemutakhiran(request, pasien, data, galat=str(error), status=422)

    try:
        await kunci_identitas_sementara(db, pasien_id)
        diperbarui = await db.scalar(
            update(Pasien)
            .where(Pasien.id == pasien_id, Pasien.dasar_identitas == "tidak_dikenal", ~tautan_aktif(pasien_id))
            .values(**identitas)
            .returning(Pasien.id)
        )
        if diperbarui is None:
            raise HTTPException(409, "Identitas pasien sudah diperbarui atau ditautkan. Buka kembali rekam pasien.")
        await log(db, user, "resolve_identity", "pasien", pasien_id, pasien_id,
                  request.client.host if request.client else None)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        duplikat_id = await db.scalar(
            select(Pasien.id).where(Pasien.nik == identitas["nik"], Pasien.id != pasien_id)
        ) if identitas["nik"] else None
        if duplikat_id is None:
            raise
        await db.refresh(user)
        pasien = await pasien_identitas_sementara(db, pasien_id)
        return formulir_pemutakhiran(
            request, pasien, data, status=409, duplikat_id=duplikat_id,
            galat="NIK ini sudah terdaftar pada rekam pasien lain. Periksa kedua rekam sebelum melanjutkan.",
        )
    return RedirectResponse(f"/pasien/{pasien_id}", status_code=303)


async def kandidat_pembanding(db: AsyncSession, sementara: Pasien, kandidat_id: int) -> Pasien:
    kandidat = await db.get(Pasien, kandidat_id)
    if kandidat is None or kandidat.id == sementara.id or kandidat.nik is None:
        raise HTTPException(404, "Rekam pembanding dengan NIK tidak ditemukan.")
    return kandidat


async def tinjauan_pasangan(db: AsyncSession, sementara_id: int, kandidat_id: int):
    return await db.scalar(select(TinjauanDuplikat).where(
        TinjauanDuplikat.sementara_id == sementara_id, TinjauanDuplikat.kandidat_id == kandidat_id,
    ))


@router.get("/pasien/{pasien_id}/identitas/bandingkan", response_class=HTMLResponse)
async def bandingkan_identitas(
    request: Request, pasien_id: int, dengan: int,
    user: User = Depends(rawat_jalan.LOKET), db: AsyncSession = Depends(get_db),
):
    sementara = await pasien_identitas_sementara(db, pasien_id)
    kandidat = await kandidat_pembanding(db, sementara, dengan)
    tinjauan = await tinjauan_pasangan(db, pasien_id, dengan)

    kedua_rekam = (sementara, kandidat)
    riwayat = {}
    ip = request.client.host if request.client else None
    for pasien in kedua_rekam:
        riwayat[pasien.id] = (await db.execute(
            select(Kunjungan, Lokasi.nama)
            .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
            .where(Kunjungan.pasien_id == pasien.id, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
            .order_by(Kunjungan.masuk_at.desc(), Kunjungan.id.desc())
            .limit(5)
        )).all()
        await log(db, user, "review_identity", "pasien", pasien.id, pasien.id, ip)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="bandingkan_identitas.html",
        context={"active_menu": "poli", "sementara": sementara, "kedua_rekam": kedua_rekam, "riwayat": riwayat, "tinjauan": tinjauan},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/pasien/{pasien_id}/identitas/tinjauan", dependencies=[Depends(verify_csrf)])
async def ajukan_tinjauan_duplikat(
    request: Request, pasien_id: int, kandidat_id: Annotated[int, Form(gt=0)],
    user: User = Depends(rawat_jalan.LOKET), db: AsyncSession = Depends(get_db),
):
    sementara = await pasien_identitas_sementara(db, pasien_id)
    await kandidat_pembanding(db, sementara, kandidat_id)
    tujuan = f"/pasien/{pasien_id}/identitas/bandingkan?dengan={kandidat_id}"
    if await tinjauan_pasangan(db, pasien_id, kandidat_id) is not None:
        return RedirectResponse(tujuan, status_code=303)
    tinjauan = TinjauanDuplikat(sementara_id=pasien_id, kandidat_id=kandidat_id, diajukan_oleh_id=user.id)
    db.add(tinjauan)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if await tinjauan_pasangan(db, pasien_id, kandidat_id) is None:
            raise
    else:
        await log(db, user, "request_review", "tinjauan_duplikat", tinjauan.id, pasien_id,
                  request.client.host if request.client else None)
        await db.commit()
    return RedirectResponse(tujuan, status_code=303)


@router.get("/tinjauan-identitas", response_class=HTMLResponse)
async def daftar_tinjauan_identitas(
    request: Request, user: User = Depends(admin_identitas), db: AsyncSession = Depends(get_db),
):
    sementara, kandidat = aliased(Pasien), aliased(Pasien)
    rows = (await db.execute(
        select(TinjauanDuplikat, sementara, kandidat)
        .join(sementara, sementara.id == TinjauanDuplikat.sementara_id)
        .join(kandidat, kandidat.id == TinjauanDuplikat.kandidat_id)
        .order_by((TinjauanDuplikat.status == "menunggu").desc(), TinjauanDuplikat.diajukan_at.desc(),
                  TinjauanDuplikat.id.desc())
    )).all()
    return templates.TemplateResponse(
        request=request, name="tinjauan_identitas.html",
        context={"active_menu": "tinjauan_identitas", "rows": rows},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/tinjauan-identitas/{tinjauan_id}/pratinjau", response_class=HTMLResponse)
async def pratinjau_konsolidasi(
    request: Request, tinjauan_id: int,
    user: User = Depends(admin_identitas), db: AsyncSession = Depends(get_db),
):
    tinjauan = await db.get(TinjauanDuplikat, tinjauan_id)
    if tinjauan is None:
        raise HTTPException(404, "Tinjauan identitas tidak ditemukan.")
    if tinjauan.status != "orang_sama":
        raise HTTPException(409, "Pratinjau tersedia setelah keputusan Orang yang sama dicatat.")

    sementara = await db.get(Pasien, tinjauan.sementara_id)
    kandidat = await db.get(Pasien, tinjauan.kandidat_id)
    tautan = await db.get(TautanIdentitas, tinjauan.sementara_id)
    rangkuman, penempatan_bersama, keputusan_lain = await konsolidasi_pasien.rangkuman_dampak(db, tinjauan)
    await log(db, user, "preview_merge", "tinjauan_duplikat", tinjauan.id, tinjauan.sementara_id,
              request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="pratinjau_konsolidasi.html",
        context={"active_menu": "tinjauan_identitas", "sementara": sementara, "kandidat": kandidat,
                 "rangkuman": rangkuman, "penempatan_bersama": penempatan_bersama, "keputusan_lain": keputusan_lain,
                 "tinjauan": tinjauan, "tautan": tautan},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/tinjauan-identitas/{tinjauan_id}/tautan", dependencies=[Depends(verify_csrf)])
async def ubah_tautan_identitas(
    request: Request, tinjauan_id: int, aktif: Annotated[bool, Form()],
    user: User = Depends(admin_identitas), db: AsyncSession = Depends(get_db),
):
    tinjauan = await db.get(TinjauanDuplikat, tinjauan_id)
    if tinjauan is None:
        raise HTTPException(404, "Tinjauan identitas tidak ditemukan.")
    if tinjauan.status != "orang_sama":
        raise HTTPException(409, "Tautan memerlukan keputusan Orang yang sama.")

    sementara_id = tinjauan.sementara_id
    # Serialize linking with identity resolution and other changes to the same link.
    await kunci_identitas_sementara(db, sementara_id)
    if aktif and not await db.scalar(select(Pasien.nik).where(Pasien.id == tinjauan.kandidat_id)):
        raise HTTPException(409, "Rekam rujukan harus memiliki NIK.")

    tautan = await db.get(TautanIdentitas, sementara_id)
    tujuan = f"/tinjauan-identitas/{tinjauan_id}/pratinjau"
    if tautan and tautan.aktif and tautan.tinjauan_id != tinjauan_id:
        raise HTTPException(409, "Rekam ini sudah ditautkan melalui tinjauan lain.")
    if aktif and (tautan is None or not tautan.aktif):
        if tautan is None:
            db.add(TautanIdentitas(sementara_id=sementara_id, tinjauan_id=tinjauan_id, aktif=True))
        else:
            tautan.tinjauan_id, tautan.aktif = tinjauan_id, True
    elif not aktif and tautan and tautan.aktif:
        tautan.aktif = False
    else:
        return RedirectResponse(tujuan, status_code=303)

    await log(db, user, "link_identity" if aktif else "unlink_identity", "tinjauan_duplikat",
              tinjauan_id, sementara_id, request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(tujuan, status_code=303)


@router.post("/tinjauan-identitas/{tinjauan_id}", dependencies=[Depends(verify_csrf)])
async def putuskan_tinjauan_identitas(
    request: Request, tinjauan_id: int,
    keputusan: Annotated[Literal["orang_sama", "orang_berbeda"], Form()],
    alasan: Annotated[str, Form(max_length=250)],
    user: User = Depends(admin_identitas), db: AsyncSession = Depends(get_db),
):
    if not alasan.strip():
        raise HTTPException(422, "Isi alasan peninjauan.")
    pasien_id = await db.scalar(update(TinjauanDuplikat)
        .where(TinjauanDuplikat.id == tinjauan_id, TinjauanDuplikat.status == "menunggu")
        .values(status=keputusan, alasan=alasan.strip(), ditinjau_oleh_id=user.id, ditinjau_at=func.now())
        .returning(TinjauanDuplikat.sementara_id))
    if pasien_id is None:
        raise HTTPException(409, "Tinjauan sudah diputuskan atau tidak ditemukan.")
    await log(db, user, "decide_review", "tinjauan_duplikat", tinjauan_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/tinjauan-identitas", status_code=303)


def catatan_untuk_koreksi(rows, asal_id: int | None):
    if asal_id is None:
        return None
    for catatan, _ in rows:
        if catatan.id == asal_id and catatan.digantikan_at is None:
            return catatan
    raise HTTPException(404, "Catatan aktif tidak ditemukan pada kunjungan ini.")


@router.post("/api/cari-wilayah", dependencies=[Depends(verify_csrf)])
async def cari_wilayah(
    q: Annotated[str, Form(max_length=80)],
    kecamatan: Annotated[str, Form(max_length=80)] = "",
    user: User = Depends(rawat_jalan.LOKET),
    db: AsyncSession = Depends(get_db),
):
    return JSONResponse(await wilayah.cari(db, q, kecamatan), headers={"Cache-Control": "no-store"})


@router.get("/api/cari-pasien", response_class=HTMLResponse)
async def api_cari_pasien(
    request: Request,
    q: Annotated[str, Query(max_length=160)] = "",
    tampilan: Literal["pilih"] | None = None,
    user: User = Depends(rawat_jalan.ANTREAN),
    db: AsyncSession = Depends(get_db),
):
    pilih = tampilan == "pilih"
    if pilih and user.role not in (Role.REGISTRAR, Role.ADMIN):
        raise HTTPException(403, "Anda tidak dapat memilih pasien untuk pendaftaran.")
    keyword = q.strip()
    # Keep spaced Indonesian phone numbers together before splitting ordinary keywords.
    pola_telepon = r"(?<![\w-])(?:\+62|62|0(?=[1-9]))[(). -]*[0-9]{2,5}(?:[(). -]+[0-9]{2,5}){1,4}(?![0-9])"
    teks = re.sub(pola_telepon, lambda cocok: re.sub(r"[^0-9+]", "", cocok[0]), keyword)
    istilah = list(dict.fromkeys(
        cocok[0].strip('"').strip() for cocok in re.finditer(r'"[^"]+"|[^\s"]+', teks)
    ))
    istilah = [kata for kata in istilah if kata]
    hasil = []
    if istilah:
        telepon = Pasien.telepon
        for pemisah in " +-.()/":
            telepon = func.replace(telepon, pemisah, "")
        telepon_nasional = case(
            (telepon.startswith("62"), literal("0") + func.substr(telepon, 3)),
            else_=telepon,
        )
        kriteria = []
        for kata in istilah:
            kolom = [
                Pasien.no_rm.icontains(kata, autoescape=True),
                Pasien.nama_lengkap.icontains(kata, autoescape=True),
                Pasien.nik.icontains(kata, autoescape=True),
            ]
            if re.fullmatch(r"[+0-9 .()/\-]+", kata):
                digit = re.sub(r"[^0-9]", "", kata)
                if len(digit) >= 3:
                    kolom.append(telepon.contains(digit))
                    if digit.startswith("62") and len(digit) > 4:
                        digit = "0" + digit[2:]
                    kolom.append(telepon_nasional.contains(digit))
            kriteria.append(or_(*kolom))
        hasil = (await db.scalars(
            select(Pasien)
            .where(*kriteria, cakupan.pasien_diizinkan(Pasien.id, user))
            .order_by((Pasien.no_rm == keyword.upper()).desc(),
                      (func.lower(Pasien.nama_lengkap) == keyword.lower()).desc(), Pasien.id.desc())
            .limit(8)
        )).all()

    return templates.TemplateResponse(
        request=request,
        name="partials/hasil_cari_pasien.html",
        context={"q": keyword, "hasil": hasil, "pilih": pilih},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/katalog-icd", dependencies=[Depends(verify_csrf)])
async def cari_icd(
    q: Annotated[str, Form(max_length=80)],
    user: User = Depends(otorisasi_diagnosis),
    db: AsyncSession = Depends(get_db),
):
    istilah = q.strip()
    hasil = []
    if len(istilah) >= 2:
        hasil = (await db.execute(
            select(KatalogICD.versi, KatalogICD.kode, KatalogICD.nama)
            .where(or_(KatalogICD.kode.istartswith(istilah, autoescape=True),
                       KatalogICD.nama.icontains(istilah, autoescape=True)))
            .order_by((KatalogICD.kode == istilah.upper()).desc(),
                      KatalogICD.kode.istartswith(istilah, autoescape=True).desc(),
                      KatalogICD.versi, KatalogICD.kode)
            .limit(8)
        )).mappings().all()
    return JSONResponse([dict(item) for item in hasil], headers={"Cache-Control": "no-store"})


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

    await kunci_kunjungan_untuk_catatan(db, user, pasien_id, kunjungan_id, status_baru="diperiksa", igd_perlu_pemeriksaan=True)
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


async def kunci_kunjungan_untuk_catatan(
    db: AsyncSession, user: User, pasien_id: int, kunjungan_id: int, *,
    status_baru: str | None = None, koreksi: bool = False, igd_perlu_pemeriksaan: bool = False,
) -> str:
    """Serialize clinical writes with cancellation or completion of this visit."""
    jenis = ("rawat_jalan", "igd", "rawat_inap")
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id, jenis=jenis):
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    status_diizinkan = (*rawat_jalan.STATUS_AKTIF, "selesai") if koreksi else rawat_jalan.STATUS_AKTIF
    syarat = (Kunjungan.jenis == "rawat_jalan") & Kunjungan.status.in_(status_diizinkan)
    status_igd = (("diperiksa", "selesai") if koreksi else ("diperiksa",)) if igd_perlu_pemeriksaan else status_diizinkan
    syarat |= (Kunjungan.jenis == "igd") & Kunjungan.status.in_(status_igd)
    status_inap = ("diperiksa", "selesai") if koreksi else ("diperiksa",)
    syarat |= (Kunjungan.jenis == "rawat_inap") & Kunjungan.status.in_(status_inap) & admisi_tercatat(aktif=not koreksi)
    matched = await db.scalar(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, Kunjungan.pasien_id == pasien_id,
               syarat,
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .values(status=status_baru if status_baru is not None else Kunjungan.status)
        .returning(Kunjungan.status)
    )
    if matched is None:
        pesan = "Pilih kunjungan aktif atau selesai milik pasien ini." if koreksi else "Pilih kunjungan aktif milik pasien ini."
        raise HTTPException(409, pesan)
    return matched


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
    *, status_kunjungan: str,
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
        aksi = "amend" if status_kunjungan == "selesai" else "correct"
        await log(db, user, aksi, nama_tabel, catatan.mengoreksi_id, pasien_id, ip)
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
    status = await kunci_kunjungan_untuk_catatan(
        db, user, pasien_id, kunjungan_id, koreksi=koreksi_id is not None,
    )
    catatan = TandaVital(
        kunjungan_id=kunjungan_id, dicatat_oleh_id=user.id, sistolik=sistolik,
        diastolik=diastolik, nadi=nadi, respirasi=respirasi, suhu=suhu,
        saturasi=saturasi, berat=berat,
    )
    await siapkan_koreksi(db, catatan, koreksi_id, alasan_koreksi)
    await simpan_pemeriksaan(db, request, user, pasien_id, catatan, status_kunjungan=status)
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
    status = await kunci_kunjungan_untuk_catatan(
        db, user, pasien_id, kunjungan_id, koreksi=koreksi_id is not None, igd_perlu_pemeriksaan=True,
    )
    if versi_icd != "10" and await db.scalar(
        select(Kunjungan.jenis).where(Kunjungan.id == kunjungan_id)
    ) == "igd":
        raise HTTPException(422, "Gunakan ICD-10 untuk diagnosis IGD.")
    catatan = Diagnosis(kunjungan_id=kunjungan_id, dicatat_oleh_id=user.id, versi_icd=versi_icd,
                       kode_icd=kode_icd.upper(), keterangan=keterangan.strip(), utama=utama)
    await siapkan_koreksi(db, catatan, koreksi_id, alasan_koreksi)
    await simpan_pemeriksaan(db, request, user, pasien_id, catatan, status_kunjungan=status)
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#diagnosis", status_code=303)
