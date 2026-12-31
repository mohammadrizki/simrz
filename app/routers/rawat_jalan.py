import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import StringConstraints
from sqlalchemy import DateTime, and_, case, extract, func, literal, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db, settings
from app.models import AdmisiRawatInap, KatalogICD, Kunjungan, Lokasi, Organisasi, Pasien, Penjamin, PenempatanDokter, PerpindahanRawatInap, PermintaanPenunjang, Resep, Role, TempatTidur, Triase, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.routers import rawat_inap
from app.services import cakupan_petugas as cakupan, worklist_laboratorium
from app.services.kunjungan import (
    MULAI_PERIKSA, STATUS_AKTIF, cppt_pertama, format_durasi, menit_berlalu,
    mulai_periksa_tercatat, sebagai_utc, triase_pertama, ubah_tahap_kunjungan,
)
from app.services.fasilitas import dokter_aktif_per_unit
from app.services import triase as layanan_triase
from app.services.katalog_icd import saran_keluhan
from app.services.profil_fasilitas import LAYANAN_OPSIONAL, layanan_efektif
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/rawat-jalan")
PERAN_KLINIS = (*PERAN_DOKTER, Role.NURSE, Role.ADMIN)
KLINIS = require_user(*PERAN_KLINIS)
LOKET = require_user(Role.REGISTRAR, Role.ADMIN)
ANTREAN = require_user(Role.REGISTRAR, *PERAN_KLINIS)
TahapAntrean = Literal["terdaftar", "diperiksa"]
PrioritasTriase = Literal["merah", "oranye", "kuning", "hijau", "biru", "putih", "hitam"]
FilterTriase = Literal["belum", "merah", "oranye", "kuning", "hijau", "biru", "putih", "hitam"]
FilterOperasionalIGD = Literal["belum_triase", "menunggu_dokter", "mendekati_target", "lewat_target"]
AMBANG_MENDEKATI_TARGET_IGD_MENIT = 5
UKURAN_HALAMAN_ANTREAN = 50
LABEL_TRIASE_ANTREAN = {
    "belum": "Belum triase", "merah": "Merah", "oranye": "Oranye", "kuning": "Kuning",
    "hijau": "Hijau", "biru": "Biru", "putih": "Putih", "hitam": "Hitam",
}
POSISI_UTAMA = {"igd": "IGD", "rawat_jalan": "Rawat Jalan", "rawat_inap": "Rawat Inap"}
POSISI_PENUNJANG = LAYANAN_OPSIONAL
PosisiAntrean = Annotated[str | None, Query(pattern=r"^(?:igd|rawat_jalan|rawat_inap|laboratorium|radiologi|farmasi|unit:[1-9][0-9]{0,9})?$")]

JenisPekerjaanAntrean = Annotated[str, StringConstraints(
    pattern=r"^(?:(?:laboratorium|radiologi|farmasi)(?:,(?:laboratorium|radiologi|farmasi)){0,2})?$",
)]
PekerjaanAntrean = Annotated[list[JenisPekerjaanAntrean] | None, Query(max_length=3)]
UnitAntrean = Annotated[str | None, Query(pattern=r"^(?:[1-9][0-9]{0,9})?$")]

def detik_sejak(db: AsyncSession, sekarang: datetime, mulai):
    if db.get_bind().dialect.name == "sqlite":
        return (func.julianday(sekarang) - func.julianday(mulai)) * 86400
    waktu = literal(sekarang, type_=DateTime(timezone=True))
    return extract("epoch", waktu - mulai)


def lewat_target_rawat_jalan(db: AsyncSession, sekarang: datetime):
    if settings.target_diperiksa_menit is None and settings.target_menunggu_menit is None:
        return literal(0)
    diperiksa = Kunjungan.status == "diperiksa"
    mulai = case(
        (diperiksa, func.coalesce(mulai_periksa_tercatat(), cppt_pertama())),
        else_=Kunjungan.masuk_at,
    )
    target = case(
        (diperiksa, settings.target_diperiksa_menit),
        else_=settings.target_menunggu_menit,
    )
    lewat = func.floor(detik_sejak(db, sekarang, mulai) / 60) - target
    return case((lewat > 0, lewat), else_=0)


async def pastikan_dpjp_aktif(db: AsyncSession, unit_id: int, dokter_id: int) -> None:
    penempatan = await db.scalar(
        dokter_aktif_per_unit().where(
            PenempatanDokter.unit_layanan_id == unit_id,
            PenempatanDokter.dokter_id == dokter_id,
        ).with_for_update()
    )
    if penempatan is None:
        raise HTTPException(422, "DPJP harus aktif di unit rawat jalan yang dipilih.")


TampilanPelayanan = Literal["kunjungan", "laboratorium"]
akses_workspace = require_user(Role.LABORATORIUM, Role.REGISTRAR, *PERAN_KLINIS)


async def akses_tampilan(tampilan: TampilanPelayanan = "kunjungan", user: User = Depends(akses_workspace)):
    if tampilan == "laboratorium":
        if user.role not in (Role.ADMIN, Role.LABORATORIUM):
            raise HTTPException(403, "Worklist Laboratorium di luar peran Anda.")
    elif user.role == Role.LABORATORIUM:
        raise HTTPException(403, "Pilih Worklist Laboratorium.")
    return user


async def respons_worklist_laboratorium(request, db, user, lokasi_id, unit_id, halaman, *, tat=None, tahap_lab=None, id_spesimen="", cari_lab="", fragmen=False):
    tahap_lab = None if tahap_lab == "semua" else tahap_lab
    id_spesimen = id_spesimen.strip()
    cari_lab = " ".join(cari_lab.split())
    lokasi_id = None if lokasi_id == 0 else lokasi_id
    unit_id = int(unit_id) if unit_id else None
    unit = (await db.execute(
        worklist_laboratorium.kueri_unit(user).order_by(Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )).all()
    lokasi = {baris.lokasi_id: baris.lokasi for baris in unit}
    if lokasi_id is not None and lokasi_id not in lokasi:
        raise HTTPException(404, "Lokasi laboratorium tidak tersedia.")
    unit = [baris for baris in unit if lokasi_id is None or baris.lokasi_id == lokasi_id]
    if unit_id is not None and all(baris.id != unit_id for baris in unit):
        raise HTTPException(404, "Unit laboratorium tidak tersedia.")
    rows, jumlah, halaman, total = await worklist_laboratorium.data_worklist(
        db, user, lokasi_id, unit_id, halaman, tat=tat, tahap_lab=tahap_lab, id_spesimen=id_spesimen, cari_lab=cari_lab,
    )
    return templates.TemplateResponse(
        request=request,
        name="partials/tabel_worklist_laboratorium.html" if fragmen else "worklist_laboratorium.html",
        context={"active_menu": "worklist_laboratorium", "rows": rows, "jumlah": jumlah,
                 "halaman": halaman, "total_halaman": total, "tat": tat, "unit": unit, "lokasi": lokasi,
                 "tahap_lab": tahap_lab, "id_spesimen": id_spesimen, "cari_lab": cari_lab, "label_tahap_lab": worklist_laboratorium.LABEL_TAHAP_LAB,
                 "unit_id": unit_id, "lokasi_id": lokasi_id, "boleh_buka_kunjungan": user.role == Role.ADMIN},
        headers={"Cache-Control": "no-store"},
    )


@router.get("", response_class=HTMLResponse)
async def antrean(
    request: Request,
    no_rm: str = "",
    lokasi_id: int | None = None,
    tahap: TahapAntrean | None = None, posisi: PosisiAntrean = None,
    pekerjaan: PekerjaanAntrean = None, unit_id: UnitAntrean = None, triase: FilterTriase | None = None,
    operasional_igd: FilterOperasionalIGD | None = None,
    riwayat_inap: bool = False, sebelum_inap: Annotated[int | None, Query(gt=0)] = None,
    halaman: Annotated[int, Query(ge=1)] = 1,
    tampilan: TampilanPelayanan = "kunjungan", tat: Literal["lewat"] | None = None,
    tahap_lab: worklist_laboratorium.TahapLab | Literal["semua"] | None = None,
    id_spesimen: Annotated[str, Query(max_length=80)] = "",
    cari_lab: Annotated[str, Query(max_length=150)] = "",
    user: User = Depends(akses_tampilan),
    db: AsyncSession = Depends(get_db),
):
    if tampilan == "laboratorium":
        return await respons_worklist_laboratorium(
            request, db, user, lokasi_id, unit_id, halaman, tat=tat, tahap_lab=tahap_lab, id_spesimen=id_spesimen, cari_lab=cari_lab,
        )
    id_igd_cepat = uuid4()
    lokasi_query = select(Lokasi).order_by(Lokasi.nama, Lokasi.id)
    if cakupan.dibatasi(user):
        lokasi_query = lokasi_query.where(select(UnitLayanan.id).where(
            UnitLayanan.lokasi_id == Lokasi.id, cakupan.unit_diizinkan(UnitLayanan.id, user),
        ).exists())
    lokasi = (await db.scalars(lokasi_query)).all()
    if lokasi_id is not None and all(item.id != lokasi_id for item in lokasi):
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    ringkasan = await tabel_antrean_data(db, user, lokasi_id, tahap, posisi, pekerjaan, unit_id, triase, operasional_igd, riwayat_inap, sebelum_inap, halaman)
    boleh_daftar = user.role in (Role.REGISTRAR, Role.ADMIN)
    unit = []
    penjamin = []
    dokter = []
    pasien_terpilih = None
    tempat_inap = []
    if boleh_daftar:
        if no_rm.strip():
            pasien_terpilih = await db.scalar(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))
        daftar_unit = (select(UnitLayanan, Lokasi).join(Lokasi)
                      .where(UnitLayanan.jenis.in_(("rawat_jalan", "igd")), cakupan.unit_diizinkan(UnitLayanan.id, user))
                      .order_by(Lokasi.nama, UnitLayanan.nama))
        if lokasi_id is not None:
            daftar_unit = daftar_unit.where(UnitLayanan.lokasi_id == lokasi_id)
        unit = (await db.execute(daftar_unit)).all()
        dokter = (await db.execute(
            dokter_aktif_per_unit().where(
                PenempatanDokter.unit_layanan_id.in_([item.id for item, _ in unit if item.jenis == "rawat_jalan"])
            ).order_by(User.nama_lengkap, User.id)
        )).all()
        tempat_inap = await rawat_inap.bed_tersedia_di_lokasi(db, user, lokasi_id)
        penjamin = (await db.scalars(select(Penjamin).order_by(Penjamin.nama))).all()
    return templates.TemplateResponse(request=request, name="rawat_jalan.html", context={
        "active_menu": "rawat_jalan",
        **ringkasan,
        "pasien_terpilih": pasien_terpilih,
        "unit_igd_cepat": [(unit, nama) for unit, nama in ringkasan["filter_unit"] if unit.jenis == "igd"],
        "id_igd_cepat": id_igd_cepat,
        "boleh_igd_cepat": user.role in PERAN_KLINIS,
        "lokasi": lokasi,
        "unit": unit,
        "jenis_unit_pendaftaran": {item.jenis for item, _ in unit},
        "penjamin": penjamin, "tempat_inap": tempat_inap, "id_admisi": uuid4(),
        "dokter": dokter,
    }, headers={"Cache-Control": "no-store"})


def alamat_kunjungan(kunjungan: Kunjungan) -> str:
    if kunjungan.jenis == "rawat_inap":
        return f"/rawat-inap/admisi/{kunjungan.id}"
    return f"/pasien/{kunjungan.pasien_id}?kunjungan_id={kunjungan.id}"


def filter_operasional_igd(db, sekarang, prioritas, level_ats, masuk_at, dokter_melihat_at, target_igd):
    target_warna = {warna: menit for warna, menit in target_igd.items() if menit is not None}
    target = case(
        (level_ats != 0, case(layanan_triase.ATS_MENIT, value=level_ats)),
        else_=case(target_warna, value=prioritas) if target_warna else None,
    )
    belum_dilihat = dokter_melihat_at.is_(None) & prioritas.is_not(None) & (prioritas != "hitam")
    sisa = target * 60 - detik_sejak(db, sekarang, masuk_at)
    return {
        "belum_triase": prioritas.is_(None),
        "menunggu_dokter": belum_dilihat,
        "mendekati_target": belum_dilihat & sisa.between(0, AMBANG_MENDEKATI_TARGET_IGD_MENIT * 60),
        "lewat_target": belum_dilihat & (sisa < 0),
    }


async def tabel_antrean_data(
    db: AsyncSession, user: User, lokasi_id: int | None, tahap: TahapAntrean | None,
    posisi: str | None, pekerjaan: str | list[str] | None, unit: str | None, triase: FilterTriase | None,
    operasional_igd: FilterOperasionalIGD | None, riwayat_inap: bool, sebelum_inap: int | None,
    halaman: int = 1,
):
    posisi = posisi or None
    filter_pekerjaan = tuple(dict.fromkeys(
        jenis for nilai in ([pekerjaan] if isinstance(pekerjaan, str) else pekerjaan or [])
        for jenis in nilai.split(",") if jenis
    ))
    unit_id = int(unit) if unit else None
    if posisi in POSISI_PENUNJANG:
        filter_pekerjaan, posisi = filter_pekerjaan or (posisi,), None
    elif posisi and posisi.startswith("unit:"):
        unit_id, posisi = unit_id or int(posisi.split(":")[1]), None
    triase = triase if posisi == "igd" else None
    operasional_igd = operasional_igd if posisi == "igd" else None
    riwayat_inap = riwayat_inap and posisi == "rawat_inap" and not filter_pekerjaan and not tahap
    berikut_inap = None
    warna_igd, sop_igd = await layanan_triase.konfigurasi(db)
    target_igd = sop_igd.get("sla", {})
    unit_query = (
        select(UnitLayanan, Lokasi.nama).join(Lokasi)
        .where(cakupan.unit_diizinkan(UnitLayanan.id, user))
        .order_by(UnitLayanan.jenis, Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )
    if lokasi_id is not None:
        unit_query = unit_query.where(UnitLayanan.lokasi_id == lokasi_id)
    filter_unit = (await db.execute(unit_query)).all()
    lokasi_layanan = select(Lokasi, Organisasi.profil).join(Organisasi).execution_options(populate_existing=True)
    if unit_id is not None:
        unit_terpilih = next((item for item, _ in filter_unit if item.id == unit_id), None)
        if unit_terpilih is None:
            raise HTTPException(404, "Unit antrean tidak ditemukan.")
        lokasi_layanan = lokasi_layanan.where(Lokasi.id == unit_terpilih.lokasi_id)
    elif lokasi_id is not None:
        lokasi_layanan = lokasi_layanan.where(Lokasi.id == lokasi_id)
    elif cakupan.dibatasi(user):
        lokasi_layanan = lokasi_layanan.where(Lokasi.id.in_({item.lokasi_id for item, _ in filter_unit}))
    pilihan_layanan = set()
    lokasi_pekerjaan = []
    for lokasi, profil in await db.execute(lokasi_layanan):
        aktif = {jenis for jenis, aktif in layanan_efektif(profil, lokasi).items() if aktif}
        pilihan_layanan.update(aktif)
        if filter_pekerjaan and aktif.issuperset(filter_pekerjaan):
            lokasi_pekerjaan.append(lokasi.id)
    order_aktif = select(PermintaanPenunjang.id).where(
        PermintaanPenunjang.kunjungan_id == Kunjungan.id,
        PermintaanPenunjang.status.in_(("menunggu", "diproses")),
    )
    resep_aktif = select(Resep.id).where(
        Resep.kunjungan_id == Kunjungan.id, Resep.status.in_(("menunggu", "disiapkan")),
    ).exists()
    status_terpantau = (
        (Kunjungan.jenis == "rawat_inap") & AdmisiRawatInap.selesai_at.is_not(None)
        if riwayat_inap else
        or_(Kunjungan.status.in_(STATUS_AKTIF), (Kunjungan.status == "selesai") & or_(order_aktif.exists(), resep_aktif))
    )
    triase_terakhir = (
        select(Triase.prioritas).where(Triase.kunjungan_id == Kunjungan.id)
        .order_by(Triase.id.desc()).limit(1).scalar_subquery()
    )
    asesmen_terakhir = (
        select(Triase.asesmen).where(Triase.kunjungan_id == Kunjungan.id)
        .order_by(Triase.id.desc()).limit(1).scalar_subquery()
    )
    query = (
        select(Kunjungan, Pasien, Lokasi, User.nama_lengkap.label("nama_dpjp"),
               mulai_periksa_tercatat().label("mulai_periksa"), cppt_pertama().label("cppt_awal"),
               triase_terakhir.label("prioritas"),
               asesmen_terakhir.label("asesmen_triase"),
               select(Triase.dicatat_at).where(Triase.kunjungan_id == Kunjungan.id)
               .order_by(Triase.id.desc()).limit(1).scalar_subquery().label("triase_terakhir_at"),
               triase_pertama().label("triase_awal"),
               select(Triase.mulai_at).where(Triase.kunjungan_id == Kunjungan.id)
               .order_by(Triase.id).limit(1).scalar_subquery().label("mulai_triase_awal"),
               TempatTidur.kode.label("bed"),
               select(PerpindahanRawatInap.dipindah_at)
               .where(PerpindahanRawatInap.kunjungan_id == Kunjungan.id)
               .order_by(PerpindahanRawatInap.id.desc()).limit(1).scalar_subquery().label("mulai_posisi_inap"))
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .outerjoin(User, User.id == Kunjungan.dokter_id)
        .outerjoin(AdmisiRawatInap, AdmisiRawatInap.kunjungan_id == Kunjungan.id)
        .outerjoin(TempatTidur, TempatTidur.id == AdmisiRawatInap.tempat_tidur_id)
        .where(Kunjungan.jenis.in_(tuple(POSISI_UTAMA)),
               status_terpantau,
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .order_by(Kunjungan.masuk_at, Kunjungan.id)
    )
    if lokasi_id is not None:
        query = query.where(Kunjungan.lokasi_id == lokasi_id)
    sekarang = datetime.now(UTC)
    jumlah_triase = dict.fromkeys(LABEL_TRIASE_ANTREAN, 0)
    ringkasan_igd = dict.fromkeys(("belum_triase", "menunggu_dokter", "mendekati_target", "lewat_target"), 0)
    cocok_pekerjaan = [
        resep_aktif if jenis == "farmasi"
        else order_aktif.where(PermintaanPenunjang.jenis == jenis).exists()
        for jenis in filter_pekerjaan
    ]
    if filter_pekerjaan:
        cocok_pekerjaan.append(Kunjungan.lokasi_id.in_(lokasi_pekerjaan))
    if not riwayat_inap:
        kandidat = (
            query.with_only_columns(Kunjungan.id, Kunjungan.pasien_id)
            .order_by(None)
            .where(*cocok_pekerjaan)
        )
        aktif = Kunjungan.status.in_(STATUS_AKTIF)
        if posisi is not None or unit_id is not None:
            kandidat = kandidat.where(aktif)
        if posisi is not None:
            kandidat = kandidat.where(Kunjungan.jenis == posisi)
        if unit_id is not None:
            kandidat = kandidat.where(Kunjungan.unit_layanan_id == unit_id)
        hitungan_status = {}
        jumlah_sql = 0
        if posisi != "igd" or tahap:
            hitungan = (await db.execute(
                kandidat.with_only_columns(Kunjungan.jenis, Kunjungan.status, func.count())
                .group_by(Kunjungan.jenis, Kunjungan.status)
            )).all()
            hitungan_status = {status: jumlah for jenis, status, jumlah in hitungan if jenis == "rawat_jalan"}
            jumlah_sql = sum(jumlah for _, _, jumlah in hitungan)
        if tahap:
            kandidat = kandidat.where(Kunjungan.jenis == "rawat_jalan", Kunjungan.status == tahap)
        if posisi == "igd":
            # Materialize the latest triage values once per encounter in each statement.
            data_igd = kandidat.add_columns(
                Kunjungan.masuk_at, Kunjungan.emergensi, Kunjungan.dokter_melihat_at,
                triase_terakhir.label("prioritas"), asesmen_terakhir["ats"].as_integer().label("level_ats"),
            ).cte("kandidat_igd").prefix_with("MATERIALIZED", dialect="postgresql")
            warna = func.coalesce(data_igd.c.prioritas, "belum")
            tindakan_igd = filter_operasional_igd(
                db, sekarang, data_igd.c.prioritas, data_igd.c.level_ats,
                data_igd.c.masuk_at, data_igd.c.dokter_melihat_at, target_igd,
            )
            filter_igd = and_(
                warna == triase if triase else true(),
                tindakan_igd[operasional_igd] if operasional_igd else true(),
            )
            hitungan_igd = (await db.execute(
                select(
                    warna, func.count(), func.count().filter(filter_igd),
                    *(func.count().filter(kondisi) for kondisi in tindakan_igd.values()),
                ).group_by(warna)
            )).all()
            jumlah_terfilter = 0
            for kategori, jumlah, cocok, *hitungan_tindakan in hitungan_igd:
                jumlah_triase[kategori] = jumlah
                jumlah_terfilter += cocok
                for status, total in zip(tindakan_igd, hitungan_tindakan):
                    ringkasan_igd[status] += total
            if not tahap:
                jumlah_sql = sum(jumlah_triase.values())
            prioritas = case(
                (data_igd.c.prioritas.is_not(None), case(layanan_triase.PRIORITAS, value=data_igd.c.prioritas, else_=-1)),
                (data_igd.c.emergensi, layanan_triase.PRIORITAS["merah"]),
                else_=0,
            )
            lewat_igd = case((tindakan_igd["lewat_target"], 1), else_=0)
            kandidat = (
                select(data_igd.c.id, data_igd.c.pasien_id).where(filter_igd)
                .order_by(prioritas.desc(), lewat_igd.desc(), data_igd.c.masuk_at, data_igd.c.id)
            )
        else:
            jumlah_terfilter = hitungan_status.get(tahap, 0) if tahap else jumlah_sql
            prioritas_igd = case(layanan_triase.PRIORITAS, value=triase_terakhir, else_=0)
            prioritas = case(
                (aktif & (Kunjungan.jenis == "igd") & triase_terakhir.is_not(None), prioritas_igd),
                (aktif & Kunjungan.emergensi, 20),
                else_=0,
            )
            lewat_igd = literal(0)
            if posisi is None and tahap is None:
                tindakan_igd = filter_operasional_igd(
                    db, sekarang, triase_terakhir, asesmen_terakhir["ats"].as_integer(),
                    Kunjungan.masuk_at, Kunjungan.dokter_melihat_at, target_igd,
                )
                lewat_igd = case(
                    (aktif & (Kunjungan.jenis == "igd"),
                     case((tindakan_igd["lewat_target"], 1), else_=0)),
                    else_=0,
                )
                merah_lewat = case(((triase_terakhir == "merah") & (lewat_igd == 1), 1), else_=0)
                kandidat = kandidat.order_by(merah_lewat.desc())
            lewat_target = case(
                (aktif & (Kunjungan.jenis == "rawat_jalan"), lewat_target_rawat_jalan(db, sekarang)),
                else_=0,
            )
            kandidat = kandidat.order_by(
                prioritas.desc(), lewat_igd.desc(), lewat_target.desc(), Kunjungan.masuk_at, Kunjungan.id,
            )
        total_halaman_sql = max(1, ceil(jumlah_terfilter / UKURAN_HALAMAN_ANTREAN))
        halaman = min(halaman, total_halaman_sql)
        kunjungan_halaman = (await db.execute(
            kandidat.offset((halaman - 1) * UKURAN_HALAMAN_ANTREAN)
            .limit(UKURAN_HALAMAN_ANTREAN)
        )).all()
        urutan_sql = {id_kunjungan: urutan for urutan, (id_kunjungan, _) in enumerate(kunjungan_halaman)}
        query = query.where(Kunjungan.pasien_id.in_({id_pasien for _, id_pasien in kunjungan_halaman}))
    if riwayat_inap:
        if unit_id is not None:
            query = query.where(Kunjungan.unit_layanan_id == unit_id)
        if sebelum_inap is not None:
            query = query.where(Kunjungan.id < sebelum_inap)
        query = query.order_by(None).order_by(Kunjungan.id.desc()).limit(51)
    rows = (await db.execute(query)).all()
    if riwayat_inap and len(rows) > 50:
        rows = rows[:50]
        berikut_inap = rows[-1].Kunjungan.id
    orders = PermintaanPenunjang
    progres_penunjang = {}
    if rows:
        kunjungan_ids = [row.Kunjungan.id for row in rows] if riwayat_inap else list(urutan_sql)
        lab_dan_radiologi = (
            select(orders.kunjungan_id, orders.jenis, orders.status, func.count())
            .where(orders.kunjungan_id.in_(kunjungan_ids), orders.status != "dibatalkan")
            .group_by(orders.kunjungan_id, orders.jenis, orders.status)
        )
        status_resep = case(
            ((Resep.status == "menunggu") & (Resep.keputusan_telaah == "ditahan"), "ditahan"),
            else_=Resep.status,
        )
        resep = (
            select(Resep.kunjungan_id, literal("farmasi"), status_resep, func.count())
            .where(Resep.kunjungan_id.in_(kunjungan_ids), Resep.status != "dibatalkan")
            .group_by(Resep.kunjungan_id, status_resep)
        )
        hasil_penunjang = await db.execute(lab_dan_radiologi.union_all(resep).order_by("jenis", "status"))
        for kunjungan_id, jenis, status, jumlah in hasil_penunjang:
            progres_penunjang.setdefault(kunjungan_id, []).append((jenis, status, jumlah))
    per_pasien = defaultdict(list)
    for kunjungan, pasien, lokasi, dpjp, mulai_periksa, cppt_awal, prioritas, asesmen_triase, triase_terakhir_at, triase_awal, mulai_triase_awal, bed, mulai_posisi_inap in rows:
        rawat_jalan = kunjungan.jenis == "rawat_jalan"
        aktif = kunjungan.status in STATUS_AKTIF
        sedang_diperiksa = kunjungan.status == "diperiksa"
        if kunjungan.jenis == "igd":
            mulai_tahap = (mulai_periksa if sedang_diperiksa else triase_awal) or kunjungan.masuk_at
        elif rawat_jalan and sedang_diperiksa:
            mulai_tahap = mulai_periksa or cppt_awal
        else:
            mulai_tahap = mulai_posisi_inap or kunjungan.masuk_at
        umur_tahap = menit_berlalu(mulai_tahap, sekarang) if aktif else None
        target_menit = settings.target_diperiksa_menit if sedang_diperiksa else settings.target_menunggu_menit
        lewat_menit = max(0, umur_tahap - target_menit) if rawat_jalan and umur_tahap is not None and target_menit else 0
        akhir_durasi = sebagai_utc(kunjungan.keluar_at) if not aktif and kunjungan.keluar_at else sekarang
        if not aktif:
            stasiun = "Admisi selesai" if riwayat_inap else "Penunjang berlangsung"
        elif kunjungan.jenis == "rawat_inap":
            stasiun = "Dirawat"
        elif sedang_diperiksa:
            stasiun = "Diperiksa"
        else:
            stasiun = "Menunggu triase" if kunjungan.jenis == "igd" and not prioritas else "Menunggu pemeriksaan"
        asesmen_triase = asesmen_triase or {}
        level_ats = asesmen_triase.get("ats")
        if kunjungan.jenis == "igd" and aktif and not sedang_diperiksa:
            if prioritas == "hitam":
                stasiun = "DOA"
            elif asesmen_triase.get("resusitasi") or level_ats == 1 or asesmen_triase.get("esi") == 1:
                stasiun = "Perlu resusitasi segera"
        target_triase = None
        if kunjungan.jenis == "igd" and aktif and not kunjungan.dokter_melihat_at and prioritas != "hitam":
            target_triase = layanan_triase.ATS_MENIT.get(level_ats) if level_ats else target_igd.get(prioritas)
        detik_sisa_triase = None
        if target_triase is not None:
            tenggat = sebagai_utc(kunjungan.masuk_at) + timedelta(minutes=target_triase)
            detik_sisa_triase = (tenggat - sekarang).total_seconds()
        lewat_target_igd = detik_sisa_triase is not None and detik_sisa_triase < 0
        mendekati_target_igd = (
            detik_sisa_triase is not None and 0 <= detik_sisa_triase <= AMBANG_MENDEKATI_TARGET_IGD_MENIT * 60
        )
        per_pasien[pasien.id].append({
            "kunjungan": kunjungan, "pasien": pasien, "lokasi": lokasi, "dpjp": dpjp,
            "alamat": alamat_kunjungan(kunjungan), "rawat_jalan": rawat_jalan, "aktif": aktif,
            "jenis": {"VR": "Virtual", "HH": "Kunjungan Rumah"}.get(kunjungan.kode_encounter, POSISI_UTAMA[kunjungan.jenis]), "stasiun": stasiun, "bed": bed,
            "arah_iitt": layanan_triase.ARAH_IITT.get(prioritas) if warna_igd == layanan_triase.WARNA_IITT else None,
            "emergensi": kunjungan.emergensi, "prioritas": prioritas if kunjungan.jenis == "igd" else None,
            "level_triase": f"ATS {level_ats}" if level_ats else (
                f"ESI {asesmen_triase['esi']}" if asesmen_triase.get("esi") else None
            ),
            "progres_penunjang": progres_penunjang.get(kunjungan.id, []),
            "diperiksa": sedang_diperiksa, "ada_cppt": cppt_awal is not None,
            "durasi_tahap": format_durasi(umur_tahap),
            "durasi_total": format_durasi(menit_berlalu(kunjungan.masuk_at, akhir_durasi)),
            "sisa_triase": ceil(detik_sisa_triase / 60) if detik_sisa_triase is not None else None,
            "lewat_target_igd": lewat_target_igd,
            "mendekati_target_igd": mendekati_target_igd,
            "ringkasan_triase_klinis": layanan_triase.ringkasan_asesmen(
                asesmen_triase, triase_terakhir_at,
            ) if user.role in PERAN_KLINIS and kunjungan.jenis == "igd" and triase_terakhir_at else None,
            "jejak_waktu_igd": layanan_triase.jejak_waktu(
                kunjungan, mulai_triase_awal, triase_awal, prioritas,
            ) if kunjungan.jenis == "igd" else None,
            "waktu_dokter_igd": layanan_triase.format_waktu_respons(
                kunjungan.masuk_at, kunjungan.dokter_melihat_at
            ) if kunjungan.jenis == "igd" and prioritas != "hitam" else None,
            "lewat_menit": lewat_menit, "lewat_target": format_durasi(lewat_menit) if lewat_menit else None,
        })
    hasil = []
    for kunjungan_pasien in per_pasien.values():
        for baris in kunjungan_pasien:
            if not riwayat_inap and baris["kunjungan"].id not in urutan_sql:
                continue
            hasil.append({
                **baris,
                "kunjungan_lain": [lain for lain in kunjungan_pasien if lain is not baris],
            })
    if riwayat_inap:
        hasil.sort(key=lambda row: row["kunjungan"].id, reverse=True)
        jumlah_sql = len(hasil)
        total_halaman_sql = 1
        hitungan_status = {}
    else:
        hasil.sort(key=lambda row: urutan_sql[row["kunjungan"].id])
    label_triase = {warna: label for warna, label in LABEL_TRIASE_ANTREAN.items()
                    if warna in warna_igd or warna == "belum" or jumlah_triase[warna] or warna == triase}
    return {
        "riwayat_inap": riwayat_inap, "sebelum_inap": sebelum_inap if riwayat_inap else None,
        "berikut_inap": berikut_inap, "antrean": hasil, "jumlah_kunjungan": jumlah_sql, "ringkasan_igd": ringkasan_igd,
        "halaman": halaman if not riwayat_inap else 1, "total_halaman": total_halaman_sql,
        "jumlah_terdaftar": hitungan_status.get("terdaftar", 0), "jumlah_diperiksa": hitungan_status.get("diperiksa", 0),
        "lokasi_id": lokasi_id, "tahap": tahap, "posisi": posisi,
        "pekerjaan": ",".join(filter_pekerjaan), "filter_pekerjaan": filter_pekerjaan, "unit_id": unit_id,
        "triase": triase, "operasional_igd": operasional_igd, "jumlah_triase": jumlah_triase, "label_triase_antrean": label_triase,
        "posisi_utama": POSISI_UTAMA,
        "posisi_penunjang": {jenis: label for jenis, label in POSISI_PENUNJANG.items() if jenis in pilihan_layanan},
        "filter_unit": filter_unit, "pekerjaan_tidak_tersedia": bool(filter_pekerjaan and not lokasi_pekerjaan),
        "boleh_daftar": user.role in (Role.REGISTRAR, Role.ADMIN), "boleh_periksa": user.role in PERAN_KLINIS,
        "boleh_catat_dokter_igd": user.role in PERAN_DOKTER,
    }


@router.get("/tabel", response_class=HTMLResponse)
async def tabel_antrean(
    request: Request, lokasi_id: int | None = None, tahap: TahapAntrean | None = None, posisi: PosisiAntrean = None,
    pekerjaan: PekerjaanAntrean = None, unit_id: UnitAntrean = None, triase: FilterTriase | None = None,
    operasional_igd: FilterOperasionalIGD | None = None,
    riwayat_inap: bool = False, sebelum_inap: Annotated[int | None, Query(gt=0)] = None,
    halaman: Annotated[int, Query(ge=1)] = 1,
    tampilan: TampilanPelayanan = "kunjungan", tat: Literal["lewat"] | None = None,
    tahap_lab: worklist_laboratorium.TahapLab | Literal["semua"] | None = None,
    id_spesimen: Annotated[str, Query(max_length=80)] = "",
    cari_lab: Annotated[str, Query(max_length=150)] = "",
    user: User = Depends(akses_tampilan), db: AsyncSession = Depends(get_db),
):
    if tampilan == "laboratorium":
        return await respons_worklist_laboratorium(
            request, db, user, lokasi_id, unit_id, halaman, tat=tat, tahap_lab=tahap_lab, id_spesimen=id_spesimen, cari_lab=cari_lab, fragmen=True,
        )
    if lokasi_id is not None:
        if await db.get(Lokasi, lokasi_id) is None or (
            cakupan.dibatasi(user) and not await db.scalar(
                select(UnitLayanan.id).where(UnitLayanan.lokasi_id == lokasi_id,
                                              cakupan.unit_diizinkan(UnitLayanan.id, user)).limit(1)
            )
        ):
            raise HTTPException(404, "Lokasi tidak ditemukan.")
    context = await tabel_antrean_data(db, user, lokasi_id, tahap, posisi, pekerjaan, unit_id, triase, operasional_igd, riwayat_inap, sebelum_inap, halaman)
    return templates.TemplateResponse(
        request=request, name="partials/tabel_antrean.html", context=context,
        headers={"Cache-Control": "no-store"},
    )


def respons_pendaftaran(request: Request, kunjungan: Kunjungan, *, diulang: bool = False):
    if request.headers.get("accept") == "application/json":
        return JSONResponse({
            "kunjungan_id": kunjungan.id,
            "url": alamat_kunjungan(kunjungan),
        }, status_code=200 if diulang else 201, headers={"Cache-Control": "no-store"})
    return RedirectResponse("/rawat-jalan", status_code=303)


async def pendaftaran_tersimpan(
    db: AsyncSession, nomor: str, pasien_id: int, unit_id: int, penjamin_id: int, jenis: str, kelas: str,
) -> Kunjungan | None:
    kunjungan = await db.scalar(select(Kunjungan).where(Kunjungan.no_kunjungan == nomor))
    if kunjungan is not None and (
        kunjungan.jenis != jenis or kunjungan.kode_encounter != kelas or kunjungan.pasien_id != pasien_id
        or kunjungan.unit_layanan_id != unit_id or kunjungan.penjamin_id != penjamin_id
    ):
        raise HTTPException(409, "Permintaan tersebut sudah dipakai untuk kunjungan lain.")
    return kunjungan


@router.post("/igd-cepat", dependencies=[Depends(verify_csrf)])
async def daftar_igd_cepat(
    request: Request, unit_layanan_id: Annotated[int, Form(gt=0)], id_permintaan: Annotated[UUID, Form()],
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    if not await cakupan.kunci_akses_pendaftaran(db, user, unit_layanan_id):
        raise HTTPException(404, "Unit IGD tidak tersedia.")
    unit = await db.get(UnitLayanan, unit_layanan_id)
    if unit is None or unit.jenis != "igd":
        raise HTTPException(404, "Unit IGD tidak tersedia.")
    nomor = str(id_permintaan)
    no_rm = f"IGD-{id_permintaan.hex[:16].upper()}"
    sebelumnya = await db.scalar(select(Kunjungan).where(Kunjungan.no_kunjungan == nomor))
    if sebelumnya:
        pasien = await db.get(Pasien, sebelumnya.pasien_id)
        if sebelumnya.unit_layanan_id != unit.id or sebelumnya.jenis != "igd" or pasien.no_rm != no_rm:
            raise HTTPException(409, "Permintaan ini telah digunakan.")
        return RedirectResponse(f"{alamat_kunjungan(sebelumnya)}#triase", status_code=303)
    pasien = Pasien(no_rm=no_rm, nama_lengkap=f"Pasien tidak dikenal ({no_rm})", dasar_identitas="tidak_dikenal")
    try:
        db.add(pasien)
        await db.flush()
        visit = Kunjungan(no_kunjungan=nomor, pasien_id=pasien.id, jenis="igd", kelas_encounter="EMER", lokasi_id=unit.lokasi_id,
                          unit_layanan_id=unit.id, poli=unit.nama, emergensi=True)
        db.add(visit)
        await db.flush()
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(409, "Pendaftaran bentrok. Buka kembali Antrean IGD sebelum mencoba ulang.") from error
    ip = request.client.host if request.client else None
    await log(db, user, "create", "pasien", pasien.id, pasien.id, ip)
    await log(db, user, "fast_track_igd", "kunjungan", visit.id, pasien.id, ip)
    await db.commit()
    return RedirectResponse(f"{alamat_kunjungan(visit)}#triase", status_code=303)


@router.post("", dependencies=[Depends(verify_csrf)])
async def daftar(
    request: Request,
    no_rm: str = Form(min_length=1, max_length=20),
    unit_layanan_id: int = Form(gt=0),
    penjamin_id: int = Form(gt=0),
    dokter_id: int | None = Form(None, gt=0),
    id_permintaan: UUID | None = Form(None),
    jenis: Literal["rawat_jalan", "igd", "virtual", "home_health"] = Form("rawat_jalan"),
    user: User = Depends(LOKET),
    db: AsyncSession = Depends(get_db),
):
    kelas = {"rawat_jalan": "AMB", "igd": "EMER", "virtual": "VR", "home_health": "HH"}[jenis]
    jalur = "igd" if kelas == "EMER" else "rawat_jalan"
    if not await cakupan.kunci_akses_pendaftaran(db, user, unit_layanan_id):
        raise HTTPException(404, "Unit tidak tersedia.")
    pasien = await db.scalar(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))
    if not pasien:
        raise HTTPException(404, "Nomor rekam medis tidak ditemukan.")
    pasien_id = pasien.id
    nomor = str(id_permintaan) if id_permintaan else None
    if nomor:
        tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id, jalur, kelas)
        if tersimpan:
            return respons_pendaftaran(request, tersimpan, diulang=True)
    unit = await db.get(UnitLayanan, unit_layanan_id)
    penjamin = await db.get(Penjamin, penjamin_id)
    if unit is None or unit.jenis != jalur or penjamin is None:
        raise HTTPException(422, "Pilih unit sesuai layanan tujuan dan penjamin yang terdaftar.")
    if dokter_id is not None:
        if jalur != "rawat_jalan":
            raise HTTPException(422, "DPJP pada formulir ini hanya untuk Rawat jalan.")
        await pastikan_dpjp_aktif(db, unit.id, dokter_id)
    kunjungan = Kunjungan(
        no_kunjungan=nomor, pasien_id=pasien_id, lokasi_id=unit.lokasi_id, unit_layanan_id=unit.id,
        penjamin_id=penjamin.id, dokter_id=dokter_id, poli=unit.nama, penjamin=penjamin.nama, jenis=jalur, kelas_encounter=kelas,
    )
    db.add(kunjungan)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if nomor:
            tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id, jalur, kelas)
            if tersimpan:
                return respons_pendaftaran(request, tersimpan, diulang=True)
        raise
    await log(db, user, "create", "kunjungan", kunjungan.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return respons_pendaftaran(request, kunjungan)


@router.post("/{kunjungan_id}/dpjp", dependencies=[Depends(verify_csrf)])
async def tetapkan_dpjp(
    request: Request, kunjungan_id: int,
    dokter_id: int = Form(gt=0),
    dokter_sebelumnya_id: int | None = Form(None, gt=0),
    user: User = Depends(LOKET), db: AsyncSession = Depends(get_db),
):
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id):
        raise HTTPException(404, "Kunjungan rawat jalan tidak ditemukan.")
    kunjungan = await db.get(Kunjungan, kunjungan_id)
    if kunjungan is None or kunjungan.jenis != "rawat_jalan":
        raise HTTPException(404, "Kunjungan rawat jalan tidak ditemukan.")
    if kunjungan.status not in STATUS_AKTIF or kunjungan.unit_layanan_id is None:
        raise HTTPException(409, "DPJP hanya dapat diubah pada kunjungan aktif yang memiliki unit.")
    tujuan = f"/pasien/{kunjungan.pasien_id}?kunjungan_id={kunjungan.id}"
    if kunjungan.dokter_id == dokter_id:
        return RedirectResponse(tujuan, status_code=303)
    if kunjungan.dokter_id != dokter_sebelumnya_id:
        raise HTTPException(409, "DPJP telah berubah. Muat ulang halaman untuk melihat DPJP saat ini.")

    await pastikan_dpjp_aktif(db, kunjungan.unit_layanan_id, dokter_id)
    pasien_id = await db.scalar(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, Kunjungan.status.in_(STATUS_AKTIF),
               Kunjungan.unit_layanan_id == kunjungan.unit_layanan_id,
               Kunjungan.dokter_id == dokter_sebelumnya_id,
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .values(dokter_id=dokter_id)
        .returning(Kunjungan.pasien_id)
    )
    if pasien_id is None:
        raise HTTPException(409, "Kunjungan telah berubah. Muat ulang halaman sebelum menetapkan DPJP.")
    await log(db, user, "assign_dpjp" if dokter_sebelumnya_id is None else "change_dpjp",
              "kunjungan", kunjungan_id, pasien_id, request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(tujuan, status_code=303)


async def transisi_kunjungan(
    db: AsyncSession,
    request: Request,
    user: User,
    kunjungan_id: int,
    status_akhir: str,
    kembali: Literal["pasien"] | None,
    disposisi: str | None = None,
) -> Response:
    jenis = ("rawat_jalan", "igd") if status_akhir in ("diperiksa", "selesai") else ("rawat_jalan",)
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id, jenis=jenis):
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    visit = await db.get(Kunjungan, kunjungan_id)
    pasien_id = await ubah_tahap_kunjungan(db, user, kunjungan_id, status_akhir)
    if pasien_id is not None and visit.jenis == "igd":
        if status_akhir == "diperiksa" and user.role in PERAN_DOKTER:
            visit.dokter_melihat_at = datetime.now(UTC)
        if status_akhir == "selesai":
            if disposisi is None:
                raise HTTPException(422, "Pilih disposisi untuk menyelesaikan kunjungan IGD.")
            visit.disposisi_igd = disposisi
    if pasien_id is None:
        if status_akhir == "selesai":
            raise HTTPException(409, "Kunjungan harus sedang diperiksa dan memiliki CPPT tersimpan sebelum diselesaikan.")
        if status_akhir == "diperiksa":
            raise HTTPException(409, "Pemeriksaan hanya dapat dimulai dari tahap menunggu. Untuk IGD, catat triase terlebih dahulu.")
        raise HTTPException(409, "Kunjungan tidak tersedia untuk perubahan status ini.")
    aksi = MULAI_PERIKSA if status_akhir == "diperiksa" else status_akhir
    await log(db, user, aksi, "kunjungan", kunjungan_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return respons_aksi_antrean(request, pasien_id, kunjungan_id, status_akhir, kembali)


def respons_aksi_antrean(
    request: Request, pasien_id: int, kunjungan_id: int, status: str, kembali: Literal["pasien"] | None,
    *, bagian: str = "",
) -> Response:
    detail = f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}{bagian}"
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "tabel-antrean":
        peristiwa = {"antrean:tahap-disimpan": {
            "kunjungan_id": kunjungan_id, "status": status, "url": detail,
        }}
        return Response(status_code=204, headers={"HX-Trigger": json.dumps(peristiwa), "Cache-Control": "no-store"})
    tujuan = detail if kembali == "pasien" else "/rawat-jalan"
    return RedirectResponse(tujuan, status_code=303)


@router.get("/{kunjungan_id}/triase", response_class=HTMLResponse)
async def formulir_triase_antrean(
    request: Request, kunjungan_id: int,
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    terakhir = select(Triase.id).where(Triase.kunjungan_id == Kunjungan.id).order_by(Triase.id.desc()).limit(1)
    row = (await db.execute(
        select(Kunjungan, Pasien, Triase).join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .outerjoin(Triase, Triase.id == terakhir.correlate(Kunjungan).scalar_subquery())
        .where(Kunjungan.id == kunjungan_id, Kunjungan.jenis == "igd",
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Kunjungan IGD tidak ditemukan.")
    kunjungan, pasien, penilaian = row
    if kunjungan.status not in STATUS_AKTIF:
        raise HTTPException(409, "Triase hanya dapat dicatat untuk kunjungan aktif.")
    warna_triase, sop_triase = await layanan_triase.konfigurasi(db)
    return templates.TemplateResponse(
        request=request, name="partials/triase_antrean.html", headers={"Cache-Control": "no-store"},
        context={"kunjungan_triase": kunjungan, "pasien": pasien, "triase_terakhir": penilaian, "warna_triase": warna_triase, "sop_triase": sop_triase,
                 "petugas_triase": user, "layanan_triase": layanan_triase, "iitt": layanan_triase if warna_triase == layanan_triase.WARNA_IITT else None},
    )


@router.post("/{kunjungan_id}/triase/saran-icd", dependencies=[Depends(verify_csrf)])
async def saran_icd_triase(
    kunjungan_id: int, q: Annotated[str, Form(max_length=500)],
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    if not await db.scalar(select(Kunjungan.id).where(
        Kunjungan.id == kunjungan_id, Kunjungan.jenis == "igd", Kunjungan.status.in_(STATUS_AKTIF),
        cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
    )):
        raise HTTPException(404, "Kunjungan IGD aktif tidak ditemukan.")
    hasil = await saran_keluhan(db, q)
    return JSONResponse([dict(item) for item in hasil], headers={"Cache-Control": "no-store"})


@router.post("/{kunjungan_id}/triase", dependencies=[Depends(verify_csrf)])
async def catat_triase(
    request: Request, kunjungan_id: int,
    prioritas: PrioritasTriase | None = Form(None),
    level: int | None = Form(None, ge=1, le=5),
    protokol_form: Literal["iitt", "esi", "ats"] | None = Form(None),
    cara_datang: Literal["sendiri", "keluarga", "ambulans", "kepolisian_bencana"] | None = Form(None),
    kasus: Literal["trauma", "non_trauma", "obstetri", "psikiatri"] | None = Form(None),
    kondisi_tiba: Literal["hidup", "doa"] | None = Form(None),
    gcs_e: int | None = Form(None, ge=1, le=4),
    gcs_v: int | None = Form(None, ge=1, le=5),
    gcs_m: int | None = Form(None, ge=1, le=6),
    catatan: str = Form("", max_length=250),
    triase_sebelumnya: int = Form(..., ge=0),
    mulai_at: datetime | None = Form(None),
    keluhan: str = Form("", max_length=500),
    kode_gejala: str = Form("", max_length=15),
    sumbatan_jalan_napas: bool = Form(False),
    perdarahan: bool = Form(False),
    nyeri_dada: bool = Form(False),
    sistolik: int | None = Form(None, ge=0, le=999),
    diastolik: int | None = Form(None, ge=0, le=999),
    nadi: int | None = Form(None, ge=0, le=999),
    respirasi: int | None = Form(None, ge=0, le=999),
    suhu: float | None = Form(None, ge=0, le=99),
    saturasi: int | None = Form(None, ge=0, le=100),
    nyeri: int | None = Form(None, ge=0, le=10),
    avpu: Literal["A", "V", "P", "U"] | None = Form(None),
    gcs: int | None = Form(None, ge=3, le=15),
    alasan_override: str = Form("", max_length=250),
    abcde_a: str = Form("", max_length=250),
    abcde_b: str = Form("", max_length=250),
    abcde_c: str = Form("", max_length=250),
    abcde_d: str = Form("", max_length=250),
    abcde_e: str = Form("", max_length=250),
    iitt_alur: Literal["dewasa", "anak"] | None = Form(None),
    iitt_temuan: Literal["merah", "kuning", "risiko", "tidak_ada"] | None = Form(None),
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    lingkup = (Kunjungan.id == kunjungan_id, Kunjungan.jenis == "igd",
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    # Serialize reassessment with other triage entries and visit completion.
    pasien_id = await db.scalar(
        update(Kunjungan)
        .where(*lingkup, Kunjungan.status.in_(STATUS_AKTIF))
        .values(status=Kunjungan.status).returning(Kunjungan.pasien_id)
    )
    if pasien_id is None:
        if await db.scalar(select(Kunjungan.id).where(*lingkup)) is None:
            raise HTTPException(404, "Kunjungan IGD tidak ditemukan.")
        raise HTTPException(409, "Triase hanya dapat dicatat untuk kunjungan IGD aktif.")
    terakhir = await db.scalar(select(Triase).where(Triase.kunjungan_id == kunjungan_id)
                               .order_by(Triase.id.desc()).limit(1))
    if (terakhir.id if terakhir else 0) != triase_sebelumnya:
        raise HTTPException(409, "Triase telah diperbarui. Muat ulang kunjungan sebelum mencatat penilaian.")
    warna, sop = await layanan_triase.konfigurasi(db)
    protokol = "iitt" if warna == layanan_triase.WARNA_IITT else sop.get("protokol", "esi")
    if protokol_form and protokol_form != protokol:
        raise HTTPException(409, "Protokol triase berubah. Buka kembali formulir.")
    form = await request.form()
    terstruktur = {}
    for kelompok, bidang in layanan_triase.SURVEI.items():
        for nama, label, opsi, jamak in bidang:
            nilai = form.getlist(nama)
            if not nilai:
                continue
            if any(item not in opsi for item in nilai) or (not jamak and len(nilai) != 1):
                raise HTTPException(422, f"Pilihan {label} tidak valid.")
            terstruktur.setdefault(kelompok, {})[nama] = list(dict.fromkeys(nilai)) if jamak else nilai[0]
    napas = terstruktur.get("b", {}).get("pola_napas")
    nadi_status = terstruktur.get("c", {}).get("kekuatan_nadi")
    resusitasi = napas == "apnea" or nadi_status == "tidak_teraba"
    data_lama = (terakhir.asesmen or {}) if terakhir else {}
    cara_datang = cara_datang or data_lama.get("cara_datang")
    kasus = kasus or data_lama.get("kasus")
    kondisi_tiba = kondisi_tiba or data_lama.get("kondisi_tiba")
    if kondisi_tiba == "doa":
        prioritas, level = "hitam", None
    elif resusitasi:
        prioritas, level = "merah", None if protokol == "iitt" else 1
    elif protokol == "iitt":
        if prioritas not in warna:
            raise HTTPException(422, "Pilih prioritas pada skala triase fasilitas.")
    elif level is None:
        raise HTTPException(422, "Pilih level ESI atau ATS.")
    else:
        prioritas = layanan_triase.zona_level(sop)[level]
    if prioritas not in ("merah", "hitam") and not all((cara_datang, kasus, kondisi_tiba)):
        raise HTTPException(422, "Lengkapi cara datang, jenis kasus, dan kondisi saat datang.")
    if terakhir and not catatan.strip() and prioritas not in ("merah", "hitam"):
        raise HTTPException(422, "Isi alasan penilaian ulang.")
    komponen_gcs = {"e": gcs_e, "v": gcs_v, "m": gcs_m}
    if all(nilai is not None for nilai in komponen_gcs.values()):
        gcs = sum(komponen_gcs.values())
    elif any(nilai is not None for nilai in komponen_gcs.values()):
        gcs = None
    sumbatan_jalan_napas = sumbatan_jalan_napas or terstruktur.get("a", {}).get("jalan_napas") in ("parsial", "total")
    perdarahan = perdarahan or terstruktur.get("c", {}).get("perdarahan_aktif") == "masif"
    kode_gejala = kode_gejala.strip().upper()
    if kode_gejala and await db.get(KatalogICD, ("10", kode_gejala)) is None:
        raise HTTPException(422, "Kode keluhan tidak ditemukan di katalog ICD-10.")
    asesmen = {nama: nilai for nama, nilai in {
        "keluhan": keluhan.strip(), "kode_gejala": kode_gejala,
        "sumbatan_jalan_napas": sumbatan_jalan_napas, "perdarahan": perdarahan, "nyeri_dada": nyeri_dada,
        "sistolik": sistolik, "diastolik": diastolik, "nadi": nadi, "respirasi": respirasi,
        "suhu": suhu, "saturasi": saturasi, "nyeri": nyeri, "avpu": avpu, "gcs": gcs,
    }.items() if nilai is not None and nilai != ""}
    primary_survey = {kode: temuan.strip() for kode, temuan in zip(
        layanan_triase.ABCDE, (abcde_a, abcde_b, abcde_c, abcde_d, abcde_e), strict=True
    ) if temuan.strip()}
    if primary_survey:
        asesmen["abcde"] = primary_survey
    if resusitasi and prioritas != "hitam":
        asesmen["resusitasi"] = True
    kode_loinc = {nama: kode for nama, kode in layanan_triase.LOINC_TTV.items() if nama in asesmen}
    if kode_loinc:
        asesmen["loinc"] = kode_loinc
    if avpu:
        asesmen["snomed_avpu"] = layanan_triase.SNOMED_AVPU[avpu]
    if terstruktur:
        asesmen["survei"] = terstruktur
    if any(nilai is not None for nilai in komponen_gcs.values()):
        asesmen["gcs_komponen"] = {nama: nilai for nama, nilai in komponen_gcs.items() if nilai is not None}
    for nama, nilai in (
        ("cara_datang", cara_datang), ("kasus", kasus), ("kondisi_tiba", kondisi_tiba),
    ):
        if nilai:
            asesmen[nama] = nilai
    if (peringatan := layanan_triase.peringatan_kritis(asesmen)):
        asesmen["peringatan_kritis"] = peringatan
    saran = None
    if protokol != "iitt":
        if level:
            asesmen[protokol] = level
        if not resusitasi and prioritas != "hitam":
            saran = layanan_triase.saran_merah(asesmen, sop)
    elif not resusitasi and prioritas != "hitam" and (iitt_alur is not None or iitt_temuan is not None):
        if iitt_alur is None or iitt_temuan is None:
            raise HTTPException(422, "Lengkapi kelompok usia dan temuan jika mencatat telaah IITT.")
        asesmen.update(protokol="iitt-rutin", iitt_alur=iitt_alur, iitt_temuan=iitt_temuan)
        saran = layanan_triase.SARAN_IITT.get(iitt_temuan)
        if iitt_temuan == "risiko" and not alasan_override.strip():
            raise HTTPException(422, "Catat peningkatan prioritas atau telaah segera oleh klinisi penanggung jawab.")
    if saran and prioritas != saran and not alasan_override.strip() and prioritas not in ("merah", "hitam"):
        raise HTTPException(422, "Isi alasan jika memilih prioritas yang berbeda dari acuan triase.")
    selesai_at = datetime.now(UTC)
    masuk = await db.scalar(select(Kunjungan.masuk_at).where(Kunjungan.id == kunjungan_id))
    if mulai_at is not None and (mulai_at.tzinfo is None or not sebagai_utc(masuk) <= mulai_at <= selesai_at):
        raise HTTPException(422, "Waktu mulai triase harus berada di antara kedatangan dan waktu simpan.")
    penilaian = Triase(kunjungan_id=kunjungan_id, petugas_id=user.id, prioritas=prioritas,
                       catatan=catatan.strip(), mulai_at=mulai_at, dicatat_at=selesai_at,
                       asesmen=asesmen, saran_prioritas=saran, alasan_override=alasan_override.strip() or None)
    db.add(penilaian)
    await db.flush()
    await log(db, user, "create", "triase", penilaian.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    tujuan = f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#triase"
    if request.headers.get("accept") == "application/json":
        return JSONResponse({"url": tujuan}, headers={"Cache-Control": "no-store"})
    return RedirectResponse(tujuan, status_code=303)


@router.post("/{kunjungan_id}/emergensi", dependencies=[Depends(verify_csrf)])
async def ubah_emergensi(
    request: Request, kunjungan_id: int, aktif: bool = Form(...),
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id):
        raise HTTPException(404, "Kunjungan rawat jalan tidak ditemukan.")
    pasien_id = await db.scalar(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, Kunjungan.jenis == "rawat_jalan",
               Kunjungan.status.in_(STATUS_AKTIF), Kunjungan.emergensi.is_not(aktif),
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .values(emergensi=aktif)
        .returning(Kunjungan.pasien_id)
    )
    if pasien_id is None:
        raise HTTPException(409, "Penanda sudah sesuai atau kunjungan tidak aktif. Periksa kembali antrean.")
    aksi = "emergensi" if aktif else "emergensi_dicabut"
    await log(db, user, aksi, "kunjungan", kunjungan_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return respons_aksi_antrean(request, pasien_id, kunjungan_id, aksi, None)


@router.post("/{kunjungan_id}/mulai-periksa", dependencies=[Depends(verify_csrf)])
async def mulai_periksa(
    request: Request, kunjungan_id: int, user: User = Depends(KLINIS),
    db: AsyncSession = Depends(get_db),
):
    return await transisi_kunjungan(db, request, user, kunjungan_id, "diperiksa", "pasien")


@router.post("/{kunjungan_id}/batal", dependencies=[Depends(verify_csrf)])
async def batal(
    request: Request, kunjungan_id: int, kembali: Literal["pasien"] | None = Form(None), user: User = Depends(LOKET),
    db: AsyncSession = Depends(get_db),
):
    return await transisi_kunjungan(db, request, user, kunjungan_id, "batal", kembali)


@router.post("/{kunjungan_id}/dokter-melihat", dependencies=[Depends(verify_csrf)])
async def dokter_melihat(
    request: Request, kunjungan_id: int, user: User = Depends(require_user(*PERAN_DOKTER)),
    db: AsyncSession = Depends(get_db),
):
    lingkup = (Kunjungan.id == kunjungan_id, Kunjungan.jenis == "igd",
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    prioritas_terakhir = (
        select(Triase.prioritas).where(Triase.kunjungan_id == Kunjungan.id)
        .order_by(Triase.id.desc()).limit(1).correlate(Kunjungan).scalar_subquery()
    )
    pasien_id = await db.scalar(update(Kunjungan).where(
        *lingkup, Kunjungan.status == "diperiksa", Kunjungan.dokter_melihat_at.is_(None),
        prioritas_terakhir != "hitam",
    ).values(dokter_melihat_at=datetime.now(UTC)).returning(Kunjungan.pasien_id))
    if pasien_id is None:
        raise HTTPException(409, "Pemeriksaan dokter sudah tercatat atau kunjungan tidak memenuhi syarat.")
    await log(db, user, "doctor_seen", "kunjungan", kunjungan_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return respons_aksi_antrean(request, pasien_id, kunjungan_id, "dokter_pertama", "pasien", bagian="#triase")


@router.post("/{kunjungan_id}/selesai", dependencies=[Depends(verify_csrf)])
async def selesai(
    request: Request, kunjungan_id: int, kembali: Literal["pasien"] | None = Form(None), user: User = Depends(KLINIS),
    disposisi: Literal["pulang", "rujuk", "doa", "meninggal"] | None = Form(None),
    db: AsyncSession = Depends(get_db),
):
    return await transisi_kunjungan(db, request, user, kunjungan_id, "selesai", kembali, disposisi)
