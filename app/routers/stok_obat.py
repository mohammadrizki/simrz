from datetime import date
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import verify_csrf
from app.database import get_db
from app.models import BatchStokObat, KatalogObat, Kunjungan, Lokasi, MutasiStokObat, Resep, ReturObat, StokObat, UnitLayanan, User
from app.routers.farmasi import petugas_farmasi
from app.services import cakupan_petugas as cakupan
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/farmasi/stok")
BATAS_SALDO = 2147483647


@router.get("", response_class=HTMLResponse)
async def daftar_stok(
    request: Request,
    halaman: Annotated[int, Query(ge=1)] = 1,
    per_halaman: Literal["10", "25", "50", "100", "custom", "all"] = "25",
    jumlah_kustom: Annotated[int, Query(ge=1)] = 25,
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    units = (await db.execute(
        select(UnitLayanan, Lokasi.nama).join(Lokasi)
        .where(cakupan.unit_diizinkan(UnitLayanan.id, user)).order_by(Lokasi.nama, UnitLayanan.nama, UnitLayanan.id)
    )).all()
    lingkup = cakupan.unit_diizinkan(StokObat.unit_id, user)
    total = await db.scalar(select(func.count()).select_from(StokObat).where(lingkup))
    ukuran = (total or 1) if per_halaman == "all" else (
        jumlah_kustom if per_halaman == "custom" else int(per_halaman)
    )
    total_halaman = max(1, (total + ukuran - 1) // ukuran)
    halaman = min(halaman, total_halaman)
    offset = (halaman - 1) * ukuran
    daftar = (
        select(StokObat, KatalogObat.nama, UnitLayanan.nama, Lokasi.nama)
        .join(KatalogObat, KatalogObat.kode == StokObat.kode_obat)
        .join(UnitLayanan, UnitLayanan.id == StokObat.unit_id)
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .where(lingkup)
        .order_by(Lokasi.nama, UnitLayanan.nama, KatalogObat.nama, StokObat.id)
    )
    if per_halaman != "all":
        daftar = daftar.offset(offset).limit(min(ukuran, total or 1))
    stok = (await db.execute(daftar)).all()
    batch_per_stok = {}
    if stok:
        stok_terlihat = daftar.with_only_columns(StokObat.id)
        if per_halaman == "all":
            stok_terlihat = stok_terlihat.order_by(None)
        batches = (await db.scalars(
            select(BatchStokObat).where(BatchStokObat.stok_id.in_(stok_terlihat))
            .order_by(BatchStokObat.kedaluwarsa, BatchStokObat.id)
        )).all()
        for batch in batches:
            batch_per_stok.setdefault(batch.stok_id, []).append(batch)
    return templates.TemplateResponse(
        request=request, name="stok_obat.html",
        context={"active_menu": "farmasi", "units": units, "stok": stok, "id_permintaan": uuid4(),
                 "batch_per_stok": batch_per_stok, "hari_ini": date.today(),
                 "total": total, "halaman": halaman, "total_halaman": total_halaman,
                 "awal": offset + 1 if stok else 0, "akhir": offset + len(stok),
                 "per_halaman": per_halaman, "jumlah_kustom": jumlah_kustom},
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
    request: Request, stok_id: int, sebelum: Annotated[int | None, Query(gt=0)] = None,
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    stok = await db.scalar(select(StokObat).where(StokObat.id == stok_id, cakupan.unit_diizinkan(StokObat.unit_id, user)))
    if stok is None:
        raise HTTPException(404, "Stok obat tidak ditemukan.")
    resep_diizinkan = (
        select(Resep.id).join(Kunjungan, Kunjungan.id == Resep.kunjungan_id)
        .where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )
    query = (
        select(MutasiStokObat, User.nama_lengkap, BatchStokObat.nomor_batch,
               MutasiStokObat.resep_id.in_(resep_diizinkan))
        .join(User, User.id == MutasiStokObat.petugas_id)
        .outerjoin(BatchStokObat, BatchStokObat.id == MutasiStokObat.batch_id)
        .where(MutasiStokObat.stok_id == stok_id).order_by(MutasiStokObat.id.desc()).limit(101)
    )
    if sebelum is not None:
        query = query.where(MutasiStokObat.id < sebelum)
    rows = (await db.execute(query)).all()
    return templates.TemplateResponse(
        request=request, name="mutasi_stok_obat.html",
        context={"active_menu": "farmasi", "stok": stok, "rows": rows[:100], "sebelum": sebelum,
                 "berikut": rows[99].MutasiStokObat.id if len(rows) > 100 else None},
        headers={"Cache-Control": "no-store"},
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


def kueri_penyerahan(stok_id: int, mutasi_id: int, user: User):
    return (
        select(MutasiStokObat, BatchStokObat.nomor_batch, Kunjungan.pasien_id)
        .join(BatchStokObat, BatchStokObat.id == MutasiStokObat.batch_id)
        .join(Resep, Resep.id == MutasiStokObat.resep_id)
        .join(Kunjungan, Kunjungan.id == Resep.kunjungan_id)
        .where(
            MutasiStokObat.id == mutasi_id, MutasiStokObat.stok_id == stok_id,
            MutasiStokObat.perubahan < 0, Resep.status == "diserahkan",
            cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
        )
    )


@router.get("/{stok_id}/mutasi/{mutasi_id}/retur", response_class=HTMLResponse)
async def formulir_retur(
    request: Request, stok_id: int, mutasi_id: int,
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    stok = await db.scalar(select(StokObat).where(StokObat.id == stok_id, cakupan.unit_diizinkan(StokObat.unit_id, user)))
    if stok is None:
        raise HTTPException(404, "Stok obat tidak ditemukan.")
    penyerahan = (await db.execute(kueri_penyerahan(stok_id, mutasi_id, user))).one_or_none()
    if penyerahan is None:
        raise HTTPException(404, "Penyerahan obat tidak ditemukan.")
    riwayat = (await db.execute(
        select(ReturObat, User.nama_lengkap).join(User, User.id == ReturObat.petugas_id)
        .where(ReturObat.mutasi_id == mutasi_id).order_by(ReturObat.id.desc())
    )).all()
    mutasi, nomor_batch, _ = penyerahan
    return templates.TemplateResponse(
        request=request, name="retur_obat.html",
        context={"active_menu": "farmasi", "stok": stok, "mutasi": mutasi, "nomor_batch": nomor_batch,
                 "riwayat": riwayat, "sisa": -mutasi.perubahan - sum(retur.jumlah for retur, _ in riwayat),
                 "id_permintaan": uuid4()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{stok_id}/mutasi/{mutasi_id}/retur", dependencies=[Depends(verify_csrf)])
async def simpan_retur(
    request: Request, stok_id: int, mutasi_id: int, jumlah: Annotated[int, Form(gt=0, le=BATAS_SALDO)],
    alasan: Annotated[str, Form(max_length=200)], id_permintaan: Annotated[UUID, Form()],
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    alasan = alasan.strip()
    if not alasan:
        raise HTTPException(422, "Isi alasan penerimaan retur.")
    # Serialize returns against the same stock row before summing prior returns.
    kunci = await db.scalar(update(StokObat).where(
        StokObat.id == stok_id, cakupan.unit_diizinkan(StokObat.unit_id, user),
    ).values(saldo=StokObat.saldo).returning(StokObat.id))
    if kunci is None:
        raise HTTPException(404, "Stok obat tidak ditemukan.")
    penyerahan = (await db.execute(kueri_penyerahan(stok_id, mutasi_id, user))).one_or_none()
    if penyerahan is None:
        raise HTTPException(404, "Penyerahan obat tidak ditemukan.")
    tujuan = f"/farmasi/stok/{stok_id}/mutasi/{mutasi_id}/retur"
    sebelumnya = await db.scalar(select(ReturObat).where(ReturObat.id_permintaan == id_permintaan))
    if sebelumnya is not None:
        if (sebelumnya.mutasi_id, sebelumnya.petugas_id, sebelumnya.jumlah, sebelumnya.alasan) != (
                mutasi_id, user.id, jumlah, alasan):
            raise HTTPException(409, "Nomor retur sudah digunakan.")
        return RedirectResponse(tujuan, status_code=303)
    mutasi, _, pasien_id = penyerahan
    sudah_diretur = await db.scalar(select(func.coalesce(func.sum(ReturObat.jumlah), 0))
                                    .where(ReturObat.mutasi_id == mutasi_id))
    if sudah_diretur + jumlah > -mutasi.perubahan:
        raise HTTPException(409, "Jumlah retur melebihi sisa penyerahan batch ini.")
    retur = ReturObat(mutasi_id=mutasi_id, petugas_id=user.id, jumlah=jumlah,
                     alasan=alasan, id_permintaan=id_permintaan)
    db.add(retur)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(ReturObat.id).where(ReturObat.id_permintaan == id_permintaan)):
            raise HTTPException(409, "Nomor retur sudah digunakan.") from None
        raise
    await log(db, user, "create", "retur_obat", retur.id, pasien_id, request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(tujuan, status_code=303)
