import json
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import Kunjungan, Lokasi, Pasien, Penjamin, PenempatanDokter, Role, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.services.kunjungan import (
    MULAI_PERIKSA, STATUS_AKTIF, cppt_pertama, durasi_tahap,
    mulai_periksa_tercatat, ubah_tahap_rawat_jalan,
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
    tahap: TahapAntrean | None = None,
    user: User = Depends(ANTREAN),
    db: AsyncSession = Depends(get_db),
):
    lokasi = (await db.scalars(select(Lokasi).order_by(Lokasi.nama, Lokasi.id))).all()
    if lokasi_id is not None and all(item.id != lokasi_id for item in lokasi):
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    ringkasan = await tabel_antrean_data(db, user, lokasi_id, tahap)
    boleh_daftar = user.role in (Role.REGISTRAR, Role.ADMIN)
    unit = []
    penjamin = []
    dokter = []
    pasien_terpilih = None
    if boleh_daftar:
        if no_rm.strip():
            pasien_terpilih = await db.scalar(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))
        daftar_unit = select(UnitLayanan, Lokasi).join(Lokasi).order_by(Lokasi.nama, UnitLayanan.nama)
        if lokasi_id is not None:
            daftar_unit = daftar_unit.where(UnitLayanan.lokasi_id == lokasi_id)
        unit = (await db.execute(daftar_unit)).all()
        dokter = (await db.execute(
            dokter_aktif_per_unit().where(
                PenempatanDokter.unit_layanan_id.in_([item.id for item, _ in unit])
            ).order_by(User.nama_lengkap, User.id)
        )).all()
        penjamin = (await db.scalars(select(Penjamin).order_by(Penjamin.nama))).all()
    return templates.TemplateResponse(request=request, name="rawat_jalan.html", context={
        "active_menu": "rawat_jalan",
        **ringkasan,
        "pasien_terpilih": pasien_terpilih,
        "lokasi": lokasi,
        "unit": unit,
        "penjamin": penjamin,
        "dokter": dokter,
    }, headers={"Cache-Control": "no-store"})


async def tabel_antrean_data(
    db: AsyncSession, user: User, lokasi_id: int | None, tahap: TahapAntrean | None,
):
    query = (
        select(Kunjungan, Pasien, Lokasi, User.nama_lengkap.label("nama_dpjp"),
               mulai_periksa_tercatat().label("mulai_periksa"), cppt_pertama().label("cppt_awal"))
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .outerjoin(User, User.id == Kunjungan.dokter_id)
        .where(Kunjungan.jenis == "rawat_jalan", Kunjungan.status.in_(STATUS_AKTIF))
        .order_by(Kunjungan.masuk_at, Kunjungan.id)
    )
    if lokasi_id is not None:
        query = query.where(Kunjungan.lokasi_id == lokasi_id)
    rows = (await db.execute(query)).all()
    sekarang = datetime.now(UTC)
    jumlah_terdaftar = sum(row.Kunjungan.status == "terdaftar" for row in rows)
    hasil = []
    for kunjungan, pasien, lokasi, dpjp, mulai_periksa, cppt_awal in rows:
        if tahap is not None and kunjungan.status != tahap:
            continue
        sedang_diperiksa = kunjungan.status == "diperiksa"
        mulai_tahap = (mulai_periksa or cppt_awal) if sedang_diperiksa else kunjungan.masuk_at
        hasil.append({
            "kunjungan": kunjungan,
            "pasien": pasien,
            "lokasi": lokasi,
            "dpjp": dpjp,
            "diperiksa": sedang_diperiksa,
            "ada_cppt": cppt_awal is not None,
            "durasi_tahap": durasi_tahap(mulai_tahap, sekarang),
            "durasi_total": durasi_tahap(kunjungan.masuk_at, sekarang),
        })
    return {
        "antrean": hasil,
        "jumlah_terdaftar": jumlah_terdaftar,
        "jumlah_diperiksa": len(rows) - jumlah_terdaftar,
        "lokasi_id": lokasi_id,
        "tahap": tahap,
        "boleh_daftar": user.role in (Role.REGISTRAR, Role.ADMIN),
        "boleh_periksa": user.role in PERAN_KLINIS,
    }


@router.get("/tabel", response_class=HTMLResponse)
async def tabel_antrean(
    request: Request, lokasi_id: int | None = None, tahap: TahapAntrean | None = None,
    user: User = Depends(ANTREAN), db: AsyncSession = Depends(get_db),
):
    if lokasi_id is not None and await db.get(Lokasi, lokasi_id) is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    context = await tabel_antrean_data(db, user, lokasi_id, tahap)
    return templates.TemplateResponse(
        request=request, name="partials/tabel_antrean.html", context=context,
        headers={"Cache-Control": "no-store"},
    )


def respons_pendaftaran(request: Request, kunjungan: Kunjungan, *, diulang: bool = False):
    if request.headers.get("accept") == "application/json":
        return JSONResponse({
            "kunjungan_id": kunjungan.id,
            "url": f"/pasien/{kunjungan.pasien_id}?kunjungan_id={kunjungan.id}",
        }, status_code=200 if diulang else 201, headers={"Cache-Control": "no-store"})
    return RedirectResponse("/rawat-jalan", status_code=303)


async def pendaftaran_tersimpan(
    db: AsyncSession, nomor: str, pasien_id: int, unit_id: int, penjamin_id: int,
) -> Kunjungan | None:
    kunjungan = await db.scalar(select(Kunjungan).where(Kunjungan.no_kunjungan == nomor))
    if kunjungan is not None and (
        kunjungan.jenis != "rawat_jalan" or kunjungan.pasien_id != pasien_id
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
    user: User = Depends(LOKET),
    db: AsyncSession = Depends(get_db),
):
    pasien = await db.scalar(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))
    if not pasien:
        raise HTTPException(404, "Nomor rekam medis tidak ditemukan.")
    pasien_id = pasien.id
    nomor = str(id_permintaan) if id_permintaan else None
    if nomor:
        tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id)
        if tersimpan:
            return respons_pendaftaran(request, tersimpan, diulang=True)
    unit = await db.get(UnitLayanan, unit_layanan_id)
    penjamin = await db.get(Penjamin, penjamin_id)
    if unit is None or penjamin is None:
        raise HTTPException(422, "Pilih unit layanan dan penjamin yang terdaftar.")
    if dokter_id is not None:
        await pastikan_dpjp_aktif(db, unit.id, dokter_id)
    kunjungan = Kunjungan(
        no_kunjungan=nomor, pasien_id=pasien_id, lokasi_id=unit.lokasi_id, unit_layanan_id=unit.id,
        penjamin_id=penjamin.id, dokter_id=dokter_id, poli=unit.nama, penjamin=penjamin.nama,
    )
    db.add(kunjungan)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if nomor:
            tersimpan = await pendaftaran_tersimpan(db, nomor, pasien_id, unit_layanan_id, penjamin_id)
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
               Kunjungan.dokter_id == dokter_sebelumnya_id)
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
    pasien_id = await ubah_tahap_rawat_jalan(db, kunjungan_id, status_akhir)
    if pasien_id is None:
        if status_akhir == "selesai":
            raise HTTPException(409, "Kunjungan harus sedang diperiksa dan memiliki CPPT tersimpan sebelum diselesaikan.")
        raise HTTPException(409, "Kunjungan tidak tersedia untuk perubahan status ini.")
    aksi = MULAI_PERIKSA if status_akhir == "diperiksa" else status_akhir
    await log(db, user, aksi, "kunjungan", kunjungan_id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    detail = f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}"
    if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target") == "tabel-antrean":
        peristiwa = {"antrean:tahap-disimpan": {
            "kunjungan_id": kunjungan_id, "status": status_akhir, "url": detail,
        }}
        return Response(status_code=204, headers={"HX-Trigger": json.dumps(peristiwa), "Cache-Control": "no-store"})
    tujuan = detail if kembali == "pasien" else "/rawat-jalan"
    return RedirectResponse(tujuan, status_code=303)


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
