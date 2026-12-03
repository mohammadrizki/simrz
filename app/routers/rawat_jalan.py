import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import case, func, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db, settings
from app.models import AdmisiRawatInap, Kunjungan, Lokasi, Pasien, Penjamin, PenempatanDokter, PerpindahanRawatInap, PermintaanPenunjang, Resep, Role, TempatTidur, Triase, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.services import cakupan_petugas as cakupan
from app.services.kunjungan import (
    MULAI_PERIKSA, STATUS_AKTIF, cppt_pertama, format_durasi, menit_berlalu,
    mulai_periksa_tercatat, sebagai_utc, triase_pertama, ubah_tahap_kunjungan,
)
from app.services.fasilitas import dokter_aktif_per_unit
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/rawat-jalan")
PERAN_KLINIS = (*PERAN_DOKTER, Role.NURSE, Role.ADMIN)
KLINIS = require_user(*PERAN_KLINIS)
LOKET = require_user(Role.REGISTRAR, Role.ADMIN)
ANTREAN = require_user(Role.REGISTRAR, *PERAN_KLINIS)
TahapAntrean = Literal["terdaftar", "diperiksa"]
PrioritasTriase = Literal["merah", "kuning", "hijau"]
FilterTriase = Literal["belum", "merah", "kuning", "hijau"]
LABEL_TRIASE_ANTREAN = {
    "belum": "Belum triase", "merah": "Merah", "kuning": "Kuning", "hijau": "Hijau",
}
POSISI_UTAMA = {"igd": "IGD", "rawat_jalan": "Rawat Jalan", "rawat_inap": "Rawat Inap"}
POSISI_PENUNJANG = {"laboratorium": "Laboratorium", "radiologi": "Radiologi", "farmasi": "Farmasi"}
STATUS_PENUNJANG_AKTIF = {
    "laboratorium": ("menunggu", "diproses"),
    "radiologi": ("menunggu", "diproses"),
    "farmasi": ("menunggu", "ditahan", "disiapkan"),
}
URUTAN_POSISI = {"igd": 0, "rawat_inap": 1, "rawat_jalan": 2}
PosisiAntrean = Annotated[str | None, Query(pattern=r"^(?:igd|rawat_jalan|rawat_inap|laboratorium|radiologi|farmasi|unit:[1-9][0-9]{0,9})?$")]

PekerjaanAntrean = Annotated[str | None, Query(pattern=r"^(?:laboratorium|radiologi|farmasi)?$")]
UnitAntrean = Annotated[str | None, Query(pattern=r"^(?:[1-9][0-9]{0,9})?$")]

URUTAN_PRIORITAS = {"emergensi": 3, "merah": 2, "kuning": 1, "hijau": 0}


def prioritas_antrean(baris):
    if not baris["aktif"]:
        return (0, 0)
    return (
        URUTAN_PRIORITAS["emergensi"] if baris["kunjungan"].emergensi
        else URUTAN_PRIORITAS.get(baris["prioritas"], 0),
        baris["lewat_menit"],
    )


async def pastikan_dpjp_aktif(db: AsyncSession, unit_id: int, dokter_id: int) -> None:
    penempatan = await db.scalar(
        dokter_aktif_per_unit().where(
            PenempatanDokter.unit_layanan_id == unit_id,
            PenempatanDokter.dokter_id == dokter_id,
        ).with_for_update()
    )
    if penempatan is None:
        raise HTTPException(422, "DPJP harus aktif di unit rawat jalan yang dipilih.")


@router.get("", response_class=HTMLResponse)
async def antrean(
    request: Request,
    no_rm: str = "",
    lokasi_id: int | None = None,
    tahap: TahapAntrean | None = None, posisi: PosisiAntrean = None,
    pekerjaan: PekerjaanAntrean = None, unit_id: UnitAntrean = None, triase: FilterTriase | None = None,
    user: User = Depends(ANTREAN),
    db: AsyncSession = Depends(get_db),
):
    lokasi_query = select(Lokasi).order_by(Lokasi.nama, Lokasi.id)
    if cakupan.dibatasi(user):
        lokasi_query = lokasi_query.where(select(UnitLayanan.id).where(
            UnitLayanan.lokasi_id == Lokasi.id, cakupan.unit_diizinkan(UnitLayanan.id, user),
        ).exists())
    lokasi = (await db.scalars(lokasi_query)).all()
    if lokasi_id is not None and all(item.id != lokasi_id for item in lokasi):
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    ringkasan = await tabel_antrean_data(db, user, lokasi_id, tahap, posisi, pekerjaan, unit_id, triase)
    boleh_daftar = user.role in (Role.REGISTRAR, Role.ADMIN)
    unit = []
    penjamin = []
    dokter = []
    pasien_terpilih = None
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
        penjamin = (await db.scalars(select(Penjamin).order_by(Penjamin.nama))).all()
    return templates.TemplateResponse(request=request, name="rawat_jalan.html", context={
        "active_menu": "igd" if ringkasan["posisi"] == "igd" else "rawat_jalan",
        **ringkasan,
        "pasien_terpilih": pasien_terpilih,
        "lokasi": lokasi,
        "unit": unit,
        "jenis_unit_pendaftaran": {item.jenis for item, _ in unit},
        "penjamin": penjamin,
        "dokter": dokter,
    }, headers={"Cache-Control": "no-store"})


def alamat_kunjungan(kunjungan: Kunjungan) -> str:
    if kunjungan.jenis == "rawat_inap":
        return f"/rawat-inap/admisi/{kunjungan.id}"
    return f"/pasien/{kunjungan.pasien_id}?kunjungan_id={kunjungan.id}"


def posisi_cocok(baris, posisi: str | None, unit_id: int | None) -> bool:
    visit = baris["kunjungan"]
    return (
        (posisi is None and unit_id is None)
        or (baris["aktif"] and (posisi is None or visit.jenis == posisi)
            and (unit_id is None or visit.unit_layanan_id == unit_id))
    )


async def tabel_antrean_data(
    db: AsyncSession, user: User, lokasi_id: int | None, tahap: TahapAntrean | None,
    posisi: str | None, pekerjaan: str | None, unit: str | None, triase: FilterTriase | None,
):
    posisi = posisi or None
    pekerjaan = pekerjaan or None
    unit_id = int(unit) if unit else None
    if posisi in POSISI_PENUNJANG:
        pekerjaan, posisi = pekerjaan or posisi, None
    elif posisi and posisi.startswith("unit:"):
        unit_id, posisi = unit_id or int(posisi.split(":")[1]), None
    triase = triase if posisi == "igd" else None
    unit_query = (
        select(UnitLayanan, Lokasi.nama).join(Lokasi)
        .where(cakupan.unit_diizinkan(UnitLayanan.id, user))
        .order_by(UnitLayanan.jenis, Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )
    if lokasi_id is not None:
        unit_query = unit_query.where(UnitLayanan.lokasi_id == lokasi_id)
    filter_unit = (await db.execute(unit_query)).all()
    if unit_id is not None and not any(unit_id == u.id for u, _ in filter_unit):
        raise HTTPException(404, "Unit antrean tidak ditemukan.")
    order_aktif = select(PermintaanPenunjang.id).where(
        PermintaanPenunjang.kunjungan_id == Kunjungan.id,
        PermintaanPenunjang.status.in_(("menunggu", "diproses")),
    ).exists()
    resep_aktif = select(Resep.id).where(
        Resep.kunjungan_id == Kunjungan.id, Resep.status.in_(("menunggu", "disiapkan")),
    ).exists()
    query = (
        select(Kunjungan, Pasien, Lokasi, User.nama_lengkap.label("nama_dpjp"),
               mulai_periksa_tercatat().label("mulai_periksa"), cppt_pertama().label("cppt_awal"),
               select(Triase.prioritas).where(Triase.kunjungan_id == Kunjungan.id)
               .order_by(Triase.id.desc()).limit(1).scalar_subquery().label("prioritas"),
               triase_pertama().label("triase_awal"), TempatTidur.kode.label("bed"),
               select(PerpindahanRawatInap.dipindah_at)
               .where(PerpindahanRawatInap.kunjungan_id == Kunjungan.id)
               .order_by(PerpindahanRawatInap.id.desc()).limit(1).scalar_subquery().label("mulai_posisi_inap"))
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .outerjoin(User, User.id == Kunjungan.dokter_id)
        .outerjoin(AdmisiRawatInap, AdmisiRawatInap.kunjungan_id == Kunjungan.id)
        .outerjoin(TempatTidur, TempatTidur.id == AdmisiRawatInap.tempat_tidur_id)
        .where(Kunjungan.jenis.in_(tuple(POSISI_UTAMA)),
               or_(Kunjungan.status.in_(STATUS_AKTIF), (Kunjungan.status == "selesai") & or_(order_aktif, resep_aktif)),
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .order_by(Kunjungan.masuk_at, Kunjungan.id)
    )
    if lokasi_id is not None:
        query = query.where(Kunjungan.lokasi_id == lokasi_id)
    rows = (await db.execute(query)).all()
    orders = PermintaanPenunjang
    progres_penunjang = {}
    if rows:
        kunjungan_ids = [row.Kunjungan.id for row in rows]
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
    sekarang = datetime.now(UTC)
    per_pasien = defaultdict(list)
    for kunjungan, pasien, lokasi, dpjp, mulai_periksa, cppt_awal, prioritas, triase_awal, bed, mulai_posisi_inap in rows:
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
            stasiun = "Penunjang berlangsung"
        elif kunjungan.jenis == "rawat_inap":
            stasiun = "Dirawat"
        elif sedang_diperiksa:
            stasiun = "Diperiksa"
        else:
            stasiun = "Menunggu triase" if kunjungan.jenis == "igd" and not prioritas else "Menunggu pemeriksaan"
        per_pasien[pasien.id].append({
            "kunjungan": kunjungan, "pasien": pasien, "lokasi": lokasi, "dpjp": dpjp,
            "alamat": alamat_kunjungan(kunjungan), "rawat_jalan": rawat_jalan, "aktif": aktif,
            "jenis": POSISI_UTAMA[kunjungan.jenis], "stasiun": stasiun, "bed": bed,
            "emergensi": kunjungan.emergensi, "prioritas": prioritas if kunjungan.jenis == "igd" else None,
            "progres_penunjang": progres_penunjang.get(kunjungan.id, []),
            "diperiksa": sedang_diperiksa, "ada_cppt": cppt_awal is not None,
            "durasi_tahap": format_durasi(umur_tahap),
            "durasi_total": format_durasi(menit_berlalu(kunjungan.masuk_at, akhir_durasi)),
            "lewat_menit": lewat_menit, "lewat_target": format_durasi(lewat_menit) if lewat_menit else None,
        })
    hasil = []
    jumlah_tahap = {"terdaftar": 0, "diperiksa": 0}
    jumlah_pasien = 0
    jumlah_triase = dict.fromkeys(LABEL_TRIASE_ANTREAN, 0)
    for kunjungan_pasien in per_pasien.values():
        if pekerjaan and not any(
            jenis == pekerjaan and status in STATUS_PENUNJANG_AKTIF[pekerjaan]
            for baris in kunjungan_pasien for jenis, status, _ in baris["progres_penunjang"]
        ):
            continue
        cocok = [baris for baris in kunjungan_pasien if posisi_cocok(baris, posisi, unit_id)]
        if not cocok:
            continue
        jumlah_pasien += 1
        for status in jumlah_tahap:
            jumlah_tahap[status] += any(baris["rawat_jalan"] and baris["kunjungan"].status == status for baris in cocok)
        if tahap is not None:
            cocok = [baris for baris in cocok if baris["rawat_jalan"] and baris["kunjungan"].status == tahap]
            if not cocok:
                continue
        if posisi == "igd":
            for kategori in {baris["prioritas"] or "belum" for baris in cocok}:
                jumlah_triase[kategori] += 1
            if triase is not None:
                cocok = [baris for baris in cocok if (baris["prioritas"] or "belum") == triase]
                if not cocok:
                    continue
        kandidat = cocok
        utama = min(kandidat, key=lambda baris: (
            not baris["aktif"], URUTAN_POSISI[baris["kunjungan"].jenis],
            tuple(-nilai for nilai in prioritas_antrean(baris)),
        ))
        # A patient remains a single row, including when multiple services are running.
        rangkuman = defaultdict(int)
        for baris in kunjungan_pasien:
            for jenis, status, total in baris["progres_penunjang"]:
                rangkuman[jenis, status] += total
        hasil.append({
            **utama,
            "kunjungan_lain": [baris for baris in kunjungan_pasien if baris is not utama],
            "prioritas_urut": max(prioritas_antrean(baris) for baris in kandidat),
            "emergensi": any(baris["aktif"] and baris["emergensi"] for baris in kandidat),
            "progres_penunjang": [(jenis, status, total) for (jenis, status), total in sorted(rangkuman.items())],
        })
    hasil.sort(key=lambda row: row["kunjungan"].masuk_at)
    hasil.sort(key=lambda row: row["prioritas_urut"], reverse=True)
    return {
        "antrean": hasil, "jumlah_pasien": jumlah_pasien,
        "jumlah_terdaftar": jumlah_tahap["terdaftar"], "jumlah_diperiksa": jumlah_tahap["diperiksa"],
        "lokasi_id": lokasi_id, "tahap": tahap, "posisi": posisi, "pekerjaan": pekerjaan, "unit_id": unit_id,
        "triase": triase, "jumlah_triase": jumlah_triase, "label_triase_antrean": LABEL_TRIASE_ANTREAN,
        "posisi_utama": POSISI_UTAMA, "posisi_penunjang": POSISI_PENUNJANG, "filter_unit": filter_unit,
        "boleh_daftar": user.role in (Role.REGISTRAR, Role.ADMIN), "boleh_periksa": user.role in PERAN_KLINIS,
    }


@router.get("/tabel", response_class=HTMLResponse)
async def tabel_antrean(
    request: Request, lokasi_id: int | None = None, tahap: TahapAntrean | None = None, posisi: PosisiAntrean = None,
    pekerjaan: PekerjaanAntrean = None, unit_id: UnitAntrean = None, triase: FilterTriase | None = None,
    user: User = Depends(ANTREAN), db: AsyncSession = Depends(get_db),
):
    if lokasi_id is not None:
        if await db.get(Lokasi, lokasi_id) is None or (
            cakupan.dibatasi(user) and not await db.scalar(
                select(UnitLayanan.id).where(UnitLayanan.lokasi_id == lokasi_id,
                                              cakupan.unit_diizinkan(UnitLayanan.id, user)).limit(1)
            )
        ):
            raise HTTPException(404, "Lokasi tidak ditemukan.")
    context = await tabel_antrean_data(db, user, lokasi_id, tahap, posisi, pekerjaan, unit_id, triase)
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
    db: AsyncSession, nomor: str, pasien_id: int, unit_id: int, penjamin_id: int, jenis: str,
) -> Kunjungan | None:
    kunjungan = await db.scalar(select(Kunjungan).where(Kunjungan.no_kunjungan == nomor))
    if kunjungan is not None and (
        kunjungan.jenis != jenis or kunjungan.pasien_id != pasien_id
        or kunjungan.unit_layanan_id != unit_id or kunjungan.penjamin_id != penjamin_id
    ):
        raise HTTPException(409, "Permintaan tersebut sudah dipakai untuk kunjungan lain.")
    return kunjungan


@router.post("", dependencies=[Depends(verify_csrf)])
async def daftar(
    request: Request,
    no_rm: str = Form(min_length=1, max_length=20),
    unit_layanan_id: int = Form(gt=0),
    penjamin_id: int = Form(gt=0),
    dokter_id: int | None = Form(None, gt=0),
    id_permintaan: UUID | None = Form(None),
    jenis: Literal["rawat_jalan", "igd"] = Form("rawat_jalan"),
    user: User = Depends(LOKET),
    db: AsyncSession = Depends(get_db),
):
    if not await cakupan.kunci_akses_pendaftaran(db, user, unit_layanan_id):
        raise HTTPException(404, "Unit tidak tersedia.")
    pasien = await db.scalar(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))
    if not pasien:
        raise HTTPException(404, "Nomor rekam medis tidak ditemukan.")
    pasien_id = pasien.id
    nomor = str(id_permintaan) if id_permintaan else None
    if nomor:
        tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id, jenis)
        if tersimpan:
            return respons_pendaftaran(request, tersimpan, diulang=True)
    unit = await db.get(UnitLayanan, unit_layanan_id)
    penjamin = await db.get(Penjamin, penjamin_id)
    if unit is None or unit.jenis != jenis or penjamin is None:
        raise HTTPException(422, "Pilih unit sesuai layanan tujuan dan penjamin yang terdaftar.")
    if dokter_id is not None:
        if jenis != "rawat_jalan":
            raise HTTPException(422, "DPJP pada formulir ini hanya untuk Rawat jalan.")
        await pastikan_dpjp_aktif(db, unit.id, dokter_id)
    kunjungan = Kunjungan(
        no_kunjungan=nomor, pasien_id=pasien_id, lokasi_id=unit.lokasi_id, unit_layanan_id=unit.id,
        penjamin_id=penjamin.id, dokter_id=dokter_id, poli=unit.nama, penjamin=penjamin.nama, jenis=jenis,
    )
    db.add(kunjungan)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if nomor:
            tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id, jenis)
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
) -> Response:
    jenis = ("rawat_jalan", "igd") if status_akhir in ("diperiksa", "selesai") else ("rawat_jalan",)
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id, jenis=jenis):
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    pasien_id = await ubah_tahap_kunjungan(db, user, kunjungan_id, status_akhir)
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
) -> Response:
    detail = f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}"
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
    return templates.TemplateResponse(
        request=request, name="partials/triase_antrean.html", headers={"Cache-Control": "no-store"},
        context={"kunjungan_triase": kunjungan, "pasien": pasien, "triase_terakhir": penilaian},
    )


@router.post("/{kunjungan_id}/triase", dependencies=[Depends(verify_csrf)])
async def catat_triase(
    request: Request, kunjungan_id: int,
    prioritas: PrioritasTriase = Form(...),
    catatan: str = Form(..., min_length=1, max_length=250),
    triase_sebelumnya: int = Form(..., ge=0),
    user: User = Depends(KLINIS), db: AsyncSession = Depends(get_db),
):
    if not catatan.strip():
        raise HTTPException(422, "Isi catatan penilaian triase.")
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
    terakhir = await db.scalar(select(Triase.id).where(Triase.kunjungan_id == kunjungan_id)
                               .order_by(Triase.id.desc()).limit(1))
    if (terakhir or 0) != triase_sebelumnya:
        raise HTTPException(409, "Triase telah diperbarui. Muat ulang kunjungan sebelum mencatat penilaian.")
    penilaian = Triase(kunjungan_id=kunjungan_id, petugas_id=user.id, prioritas=prioritas,
                       catatan=catatan.strip())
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


@router.post("/{kunjungan_id}/selesai", dependencies=[Depends(verify_csrf)])
async def selesai(
    request: Request, kunjungan_id: int, kembali: Literal["pasien"] | None = Form(None), user: User = Depends(KLINIS),
    db: AsyncSession = Depends(get_db),
):
    return await transisi_kunjungan(db, request, user, kunjungan_id, "selesai", kembali)
