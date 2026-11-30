from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import verify_csrf
from app.database import get_db
from app.models import BatchStokObat, KatalogObat, Lokasi, MutasiStokObat, StokObat, UnitLayanan, User
from app.routers.farmasi import petugas_farmasi
from app.services import cakupan_petugas as cakupan
from app.templating import templates

router = APIRouter(prefix="/farmasi/stok")
BATAS_SALDO = 2147483647


@router.get("", response_class=HTMLResponse)
async def daftar_stok(
    request: Request, user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    units = (await db.execute(
        select(UnitLayanan, Lokasi.nama).join(Lokasi)
        .where(cakupan.unit_diizinkan(UnitLayanan.id, user)).order_by(Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )).all()
    stok = (await db.execute(
        select(StokObat, KatalogObat.nama, UnitLayanan.nama, Lokasi.nama)
        .join(KatalogObat, KatalogObat.kode == StokObat.kode_obat)
        .join(UnitLayanan, UnitLayanan.id == StokObat.unit_id)
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .where(cakupan.unit_diizinkan(StokObat.unit_id, user))
        .order_by(Lokasi.nama, UnitLayanan.nama, KatalogObat.nama, StokObat.id)
    )).all()
    batch_per_stok = {}
    if stok:
        batches = (await db.scalars(
            select(BatchStokObat).where(BatchStokObat.stok_id.in_([item.id for item, *_ in stok]))
            .order_by(BatchStokObat.kedaluwarsa, BatchStokObat.id)
        )).all()
        for batch in batches:
            batch_per_stok.setdefault(batch.stok_id, []).append(batch)
    return templates.TemplateResponse(
        request=request, name="stok_obat.html",
        context={"active_menu": "farmasi", "units": units, "stok": stok, "id_permintaan": uuid4(),
                 "batch_per_stok": batch_per_stok, "hari_ini": date.today()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("", dependencies=[Depends(verify_csrf)])
async def terima_stok(
    request: Request, unit_id: Annotated[int, Form(gt=0)], kode_obat: Annotated[str, Form(max_length=40)],
    satuan: Annotated[str, Form(max_length=40)], jumlah: Annotated[int, Form(gt=0, le=BATAS_SALDO)],
    catatan: Annotated[str, Form(max_length=200)], id_permintaan: Annotated[UUID, Form()],
    nomor_batch: Annotated[str, Form(max_length=80)], kedaluwarsa: Annotated[date, Form()],
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    kode_obat, satuan, catatan = kode_obat.strip().upper(), satuan.strip(), catatan.strip()
    nomor_batch = nomor_batch.strip().upper()
    if not satuan or not catatan or not nomor_batch:
        raise HTTPException(422, "Isi satuan, nomor batch, dan referensi penerimaan.")
    # Serialize first receipt and later receipts for the same unit.
    unit = await db.scalar(
        update(UnitLayanan).where(UnitLayanan.id == unit_id, cakupan.unit_diizinkan(UnitLayanan.id, user))
        .values(nama=UnitLayanan.nama).returning(UnitLayanan.id)
    )
    if unit is None:
        raise HTTPException(404, "Unit stok tidak tersedia.")
    if await db.get(KatalogObat, kode_obat) is None:
        raise HTTPException(422, "Kode obat harus ada di katalog.")
    stok = await db.scalar(select(StokObat).where(StokObat.unit_id == unit_id, StokObat.kode_obat == kode_obat))
    sebelumnya = await db.scalar(select(MutasiStokObat).where(MutasiStokObat.id_permintaan == id_permintaan))
    if sebelumnya is not None:
        batch_lama = await db.get(BatchStokObat, sebelumnya.batch_id) if sebelumnya.batch_id else None
        if (sebelumnya.saldo_hitung is not None or batch_lama is None or batch_lama.nomor_batch != nomor_batch
                or batch_lama.kedaluwarsa != kedaluwarsa or stok is None or sebelumnya.stok_id != stok.id or sebelumnya.petugas_id != user.id
                or sebelumnya.perubahan != jumlah or sebelumnya.catatan != catatan or stok.satuan.casefold() != satuan.casefold()):
            raise HTTPException(409, "Nomor penerimaan sudah digunakan.")
        return RedirectResponse("/farmasi/stok", status_code=303)
    if kedaluwarsa < date.today():
        raise HTTPException(422, "Tanggal kedaluwarsa sudah lewat.")
    if stok is None:
        stok = StokObat(unit_id=unit_id, kode_obat=kode_obat, satuan=satuan)
        db.add(stok)
        await db.flush()
    if stok.satuan.casefold() != satuan.casefold():
        raise HTTPException(422, "Gunakan satuan yang sama dengan stok obat ini.")
    bertambah = await db.scalar(update(StokObat).where(
        StokObat.id == stok.id, StokObat.saldo <= BATAS_SALDO - jumlah,
    ).values(saldo=StokObat.saldo + jumlah).returning(StokObat.id))
    if bertambah is None:
        raise HTTPException(409, "Saldo melebihi batas pencatatan.")
    batch = await db.scalar(select(BatchStokObat).where(
        BatchStokObat.stok_id == stok.id, BatchStokObat.nomor_batch == nomor_batch,
    ))
    if batch is None:
        batch = BatchStokObat(stok_id=stok.id, nomor_batch=nomor_batch, kedaluwarsa=kedaluwarsa, saldo=jumlah)
        db.add(batch)
        await db.flush()
    else:
        if batch.kedaluwarsa != kedaluwarsa:
            raise HTTPException(409, "Tanggal kedaluwarsa berbeda dari penerimaan batch ini.")
        batch.saldo += jumlah
    db.add(MutasiStokObat(stok_id=stok.id, batch_id=batch.id, petugas_id=user.id, perubahan=jumlah,
                         catatan=catatan, id_permintaan=id_permintaan))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(MutasiStokObat.id).where(MutasiStokObat.id_permintaan == id_permintaan)):
            raise HTTPException(409, "Nomor penerimaan sudah digunakan.") from None
        raise
    return RedirectResponse("/farmasi/stok", status_code=303)


@router.get("/{stok_id}/mutasi", response_class=HTMLResponse)
async def riwayat(
    request: Request, stok_id: int, user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    stok = await db.scalar(select(StokObat).where(StokObat.id == stok_id, cakupan.unit_diizinkan(StokObat.unit_id, user)))
    if stok is None:
        raise HTTPException(404, "Stok obat tidak ditemukan.")
    rows = (await db.execute(
        select(MutasiStokObat, User.nama_lengkap, BatchStokObat.nomor_batch)
        .join(User, User.id == MutasiStokObat.petugas_id)
        .outerjoin(BatchStokObat, BatchStokObat.id == MutasiStokObat.batch_id)
        .where(MutasiStokObat.stok_id == stok_id).order_by(MutasiStokObat.id.desc()).limit(100)
    )).all()
    return templates.TemplateResponse(
        request=request, name="mutasi_stok_obat.html",
        context={"active_menu": "farmasi", "stok": stok, "rows": rows}, headers={"Cache-Control": "no-store"},
    )


def mutasi_terakhir(stok_id: int, batch_id: int):
    return (
        select(MutasiStokObat.id)
        .where(MutasiStokObat.stok_id == stok_id, MutasiStokObat.batch_id == batch_id)
        .order_by(MutasiStokObat.id.desc()).limit(1)
    )


@router.get("/{stok_id}/batch/{batch_id}/opname", response_class=HTMLResponse)
async def formulir_opname(
    request: Request, stok_id: int, batch_id: int,
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(
        select(StokObat, BatchStokObat, KatalogObat.nama, UnitLayanan.nama,
               mutasi_terakhir(stok_id, batch_id).scalar_subquery().label("mutasi_terakhir"))
        .join(BatchStokObat, BatchStokObat.stok_id == StokObat.id)
        .join(KatalogObat, KatalogObat.kode == StokObat.kode_obat)
        .join(UnitLayanan, UnitLayanan.id == StokObat.unit_id)
        .where(StokObat.id == stok_id, BatchStokObat.id == batch_id, cakupan.unit_diizinkan(StokObat.unit_id, user))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Batch obat tidak ditemukan.")
    stok, batch, nama, unit, terakhir = row
    return templates.TemplateResponse(
        request=request, name="opname_obat.html",
        context={"active_menu": "farmasi", "stok": stok, "batch": batch, "nama": nama, "unit": unit,
                 "mutasi_terakhir": terakhir or 0, "id_permintaan": uuid4()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{stok_id}/batch/{batch_id}/opname", dependencies=[Depends(verify_csrf)])
async def simpan_opname(
    stok_id: int, batch_id: int, saldo_hitung: Annotated[int, Form(ge=0, le=BATAS_SALDO)],
    catatan: Annotated[str, Form(max_length=200)], id_permintaan: Annotated[UUID, Form()],
    mutasi_awal: Annotated[int, Form(ge=0)],
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    catatan = catatan.strip()
    if not catatan:
        raise HTTPException(422, "Isi alasan atau referensi stok opname.")
    # All stock writers lock this parent before reading or changing batch balances.
    saldo_total = await db.scalar(
        update(StokObat).where(StokObat.id == stok_id, cakupan.unit_diizinkan(StokObat.unit_id, user))
        .values(saldo=StokObat.saldo).returning(StokObat.saldo)
    )
    if saldo_total is None:
        raise HTTPException(404, "Stok obat tidak ditemukan.")
    batch = await db.scalar(select(BatchStokObat).where(BatchStokObat.id == batch_id, BatchStokObat.stok_id == stok_id))
    if batch is None:
        raise HTTPException(404, "Batch obat tidak ditemukan.")
    tujuan = f"/farmasi/stok/{stok_id}/mutasi"
    sebelumnya = await db.scalar(select(MutasiStokObat).where(MutasiStokObat.id_permintaan == id_permintaan))
    if sebelumnya is not None:
        if (sebelumnya.stok_id, sebelumnya.batch_id, sebelumnya.petugas_id, sebelumnya.saldo_hitung,
                sebelumnya.catatan) != (stok_id, batch_id, user.id, saldo_hitung, catatan):
            raise HTTPException(409, "Nomor stok opname sudah digunakan.")
        return RedirectResponse(tujuan, status_code=303)
    if (await db.scalar(mutasi_terakhir(stok_id, batch_id)) or 0) != mutasi_awal:
        raise HTTPException(409, "Stok batch telah berubah. Buka formulir terbaru dan konfirmasi ulang hasil hitung.")
    selisih = saldo_hitung - batch.saldo
    if not 0 <= saldo_total + selisih <= BATAS_SALDO:
        raise HTTPException(409, "Saldo total di luar batas pencatatan.")
    await db.execute(update(StokObat).where(StokObat.id == stok_id).values(saldo=saldo_total + selisih))
    batch.saldo = saldo_hitung
    db.add(MutasiStokObat(stok_id=stok_id, batch_id=batch_id, petugas_id=user.id, perubahan=selisih,
                         saldo_hitung=saldo_hitung, catatan=catatan, id_permintaan=id_permintaan))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(MutasiStokObat.id).where(MutasiStokObat.id_permintaan == id_permintaan)):
            raise HTTPException(409, "Nomor stok opname sudah digunakan.") from None
        raise
    return RedirectResponse(tujuan, status_code=303)
