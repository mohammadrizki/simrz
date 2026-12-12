import re
from datetime import date
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import BatchStokObat, KatalogObat, Kunjungan, Lokasi, MutasiStokObat, Pasien, Resep, Role, StokObat, TelaahResep, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.services import cakupan_petugas as cakupan
from app.services.kunjungan import kunjungan_untuk_order
from app.services.profil_fasilitas import layanan_lokasi
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/farmasi")
PERAN_RESEP = (*PERAN_DOKTER, Role.ADMIN)
penulis = require_user(*PERAN_RESEP)
petugas_farmasi = require_user(Role.ADMIN, Role.PHARMACIST)


@router.get("", response_class=HTMLResponse)
async def antrean(
    request: Request, user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(
        select(Resep, Pasien, Kunjungan, User.nama_lengkap)
        .join(Kunjungan, Kunjungan.id == Resep.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .join(User, User.id == Resep.penulis_id)
        .where(Resep.status.in_(("menunggu", "disiapkan")),
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .order_by(Resep.dibuat_at, Resep.id)
    )).all()
    return templates.TemplateResponse(request=request, name="farmasi.html",
        context={"active_menu": "farmasi", "antrean": rows}, headers={"Cache-Control": "no-store"})


@router.post("/katalog-obat", dependencies=[Depends(verify_csrf)])
async def cari_obat(
    q: Annotated[str, Form(max_length=500)],
    user: User = Depends(penulis), db: AsyncSession = Depends(get_db),
):
    istilah = q.strip()
    hasil = []
    if len(istilah) >= 2:
        hasil = (await db.execute(
            select(KatalogObat.kode, KatalogObat.nama)
            .where(or_(KatalogObat.kode.istartswith(istilah, autoescape=True),
                       KatalogObat.nama.icontains(istilah, autoescape=True)))
            .order_by((KatalogObat.kode == istilah.upper()).desc(), KatalogObat.nama, KatalogObat.kode)
            .limit(8)
        )).mappings().all()
    return JSONResponse([dict(row) for row in hasil], headers={"Cache-Control": "no-store"})


_ALIAS_SEDIAAN = {
    "tab": "tablet", "kaps": "kapsul", "caps": "kapsul", "kap": "kapsul",
    "syr": "sirup", "syrup": "sirup", "inj": "injeksi", "amp": "ampul",
}


_SEDIAAN = frozenset(("tablet", "kaplet", "kapsul", "sirup", "injeksi", "ampul", "suspensi", "tetes", "salep", "krim"))


def kata_obat(teks: str) -> tuple[str, ...]:
    kata = re.findall(r"\d+(?:[.,]\d+)?|[^\W\d_]+", teks.casefold())
    return tuple(_ALIAS_SEDIAAN.get(item, item.replace(",", ".")) for item in kata)


@router.post("/kunjungan/{kunjungan_id}/stok-obat", dependencies=[Depends(verify_csrf)])
async def cari_stok_resep(
    kunjungan_id: int, q: Annotated[str, Form(max_length=500)],
    user: User = Depends(penulis), db: AsyncSession = Depends(get_db),
):
    lokasi_id = await db.scalar(select(Kunjungan.lokasi_id).where(
        Kunjungan.id == kunjungan_id, kunjungan_untuk_order(),
        Kunjungan.status == "diperiksa", cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
    ))
    if lokasi_id is None:
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    istilah = kata_obat(q)
    hasil = []
    if istilah and len(istilah[0]) >= 2 and (await layanan_lokasi(db, lokasi_id))["farmasi"]:
        rows = (await db.execute(
            select(KatalogObat.kode, KatalogObat.nama, func.lower(StokObat.satuan).label("satuan"))
            .join(StokObat, StokObat.kode_obat == KatalogObat.kode)
            .join(UnitLayanan, UnitLayanan.id == StokObat.unit_id)
            .where(UnitLayanan.lokasi_id == lokasi_id, KatalogObat.nama.icontains(istilah[0], autoescape=True))
            .distinct().order_by(KatalogObat.nama, KatalogObat.kode, "satuan")
        )).all()
        for kode, nama, satuan in rows:
            kata_nama = kata_obat(nama)
            kata = set(kata_nama + kata_obat(satuan))
            tepat = (
                sorted(item for item in istilah if item not in _SEDIAAN)
                == sorted(item for item in kata_nama if item not in _SEDIAAN)
                and all(item in kata for item in istilah if item in _SEDIAAN)
            )
            if tepat or all(item in kata or (item.isalpha() and any(k.startswith(item) for k in kata))
                            for item in istilah):
                hasil.append({"kode": kode, "nama": nama, "satuan": satuan, "tepat": tepat})
    hasil.sort(key=lambda item: not item["tepat"])
    return JSONResponse(hasil[:8], headers={"Cache-Control": "no-store"})


def respons_resep(request: Request, resep: Resep, tujuan: str, *, diulang: bool = False):
    if request.headers.get("accept") == "application/json":
        return JSONResponse(
            {"id": resep.id, "obat": resep.obat, "status": resep.status, "id_permintaan_berikut": str(uuid4())},
            status_code=200 if diulang else 201, headers={"Cache-Control": "no-store"},
        )
    return RedirectResponse(tujuan, status_code=303)


@router.post("/kunjungan/{kunjungan_id}/resep", dependencies=[Depends(verify_csrf)])
async def kirim_resep(
    request: Request, kunjungan_id: int, id_permintaan: Annotated[UUID, Form()],
    obat: Annotated[str, Form(min_length=1, max_length=500)],
    aturan_pakai: Annotated[str, Form(min_length=1, max_length=250)],
    jumlah: Annotated[int, Form(gt=0, le=2147483647)],
    satuan: Annotated[str, Form(min_length=1, max_length=40)],
    user: User = Depends(penulis), db: AsyncSession = Depends(get_db),
):
    if not all(nilai.strip() for nilai in (obat, aturan_pakai, satuan)):
        raise HTTPException(422, "Isi obat, aturan pakai, dan satuan.")
    item = ItemResep(obat=obat, aturan_pakai=aturan_pakai, jumlah=jumlah, satuan=satuan)
    resep, tujuan, diulang = await simpan_resep(request, db, user, kunjungan_id, [(id_permintaan, item)])
    return respons_resep(request, resep[0], tujuan, diulang=diulang)


class ItemResep(BaseModel):
    obat: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    aturan_pakai: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
    jumlah: Annotated[int, Field(gt=0, le=2147483647)]
    satuan: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class KirimanResep(BaseModel):
    id_permintaan: UUID
    item: Annotated[list[ItemResep], Field(min_length=1, max_length=50)]


@router.post("/kunjungan/{kunjungan_id}/resep/batch", dependencies=[Depends(verify_csrf)])
async def kirim_daftar_resep(
    request: Request, kunjungan_id: int, kiriman: KirimanResep,
    user: User = Depends(penulis), db: AsyncSession = Depends(get_db),
):
    item = [
        (kiriman.id_permintaan if i == 0 else uuid5(kiriman.id_permintaan, f"resep:{i}"), obat)
        for i, obat in enumerate(kiriman.item)
    ]
    resep, _, diulang = await simpan_resep(request, db, user, kunjungan_id, item, batch=True)
    return JSONResponse(
        {"jumlah_item": len(resep), "id_permintaan_berikut": str(uuid4())},
        status_code=200 if diulang else 201, headers={"Cache-Control": "no-store"},
    )


async def simpan_resep(
    request: Request, db: AsyncSession, user: User, kunjungan_id: int,
    item: list[tuple[UUID, ItemResep]], *, batch: bool = False,
):
    visit = (await db.execute(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, kunjungan_untuk_order(),
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .values(status=Kunjungan.status).returning(Kunjungan.pasien_id, Kunjungan.status, Kunjungan.lokasi_id)
    )).one_or_none()
    if visit is None:
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    tujuan = f"/pasien/{visit.pasien_id}?kunjungan_id={kunjungan_id}#resep"
    ids = [id_item for id_item, _ in item]
    sebelumnya = {r.id_permintaan: r for r in await db.scalars(select(Resep).where(Resep.id_permintaan.in_(ids)))}
    if sebelumnya:
        if batch and await db.scalar(select(Resep.id).where(
            Resep.id_permintaan == uuid5(ids[0], f"resep:{len(ids)}"),
        )):
            raise HTTPException(409, "Daftar resep berbeda dari pengiriman sebelumnya.")
        for id_item, obat in item:
            r = sebelumnya.get(id_item)
            if (r is None or r.kunjungan_id != kunjungan_id or r.penulis_id != user.id
                    or any(getattr(r, nama) != nilai for nama, nilai in obat.model_dump().items())):
                raise HTTPException(409, "Nomor pengiriman sudah digunakan.")
        return [sebelumnya[id_item] for id_item in ids], tujuan, True
    if visit.status != "diperiksa":
        raise HTTPException(409, "Resep hanya dapat dikirim saat kunjungan diperiksa.")
    if not (await layanan_lokasi(db, visit.lokasi_id, pesanan_baru=True))["farmasi"]:
        raise HTTPException(409, "Farmasi nonaktif untuk resep baru di lokasi kunjungan.")
    resep = [Resep(id_permintaan=id_item, kunjungan_id=kunjungan_id, penulis_id=user.id, **obat.model_dump())
             for id_item, obat in item]
    db.add_all(resep)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(Resep.id).where(Resep.id_permintaan.in_(ids)).limit(1)):
            raise HTTPException(409, "Nomor pengiriman sudah digunakan.") from None
        raise
    for r in resep:
        await log(db, user, "create", "resep", r.id, visit.pasien_id, request.client.host if request.client else None)
    await db.commit()
    return resep, tujuan, False


def resep_dalam_cakupan(user: User):
    return Resep.kunjungan_id.in_(select(Kunjungan.id).where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user)))


@router.get("/resep/{resep_id}/telaah", response_class=HTMLResponse)
async def telaah(
    request: Request, resep_id: int, user: User = Depends(petugas_farmasi),
    db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(
        select(Resep, Pasien).join(Kunjungan, Kunjungan.id == Resep.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .where(Resep.id == resep_id, resep_dalam_cakupan(user))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Resep tidak ditemukan.")
    riwayat = (await db.execute(
        select(TelaahResep, User.nama_lengkap).join(User, User.id == TelaahResep.petugas_id)
        .where(TelaahResep.resep_id == resep_id).order_by(TelaahResep.id.desc())
    )).all()
    return templates.TemplateResponse(
        request=request, name="telaah_resep.html",
        context={"active_menu": "farmasi", "resep": row.Resep, "pasien": row.Pasien, "riwayat": riwayat},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/resep/{resep_id}/telaah", dependencies=[Depends(verify_csrf)])
async def simpan_telaah(
    request: Request, resep_id: int, keputusan: Annotated[Literal["disetujui", "ditahan"], Form()],
    sebelumnya: Annotated[int, Form(ge=0)],
    catatan: Annotated[str, Form(max_length=500)] = "",
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    catatan = catatan.strip()
    if keputusan == "ditahan" and not catatan:
        raise HTTPException(422, "Isi alasan resep ditahan.")
    cakupan_resep = resep_dalam_cakupan(user)
    kunjungan_id = await db.scalar(
        update(Resep).where(Resep.id == resep_id, cakupan_resep, Resep.status == "menunggu")
        .values(keputusan_telaah=keputusan).returning(Resep.kunjungan_id)
    )
    if kunjungan_id is None:
        if not await db.scalar(select(Resep.id).where(Resep.id == resep_id, cakupan_resep)):
            raise HTTPException(404, "Resep tidak ditemukan.")
        raise HTTPException(409, "Telaah hanya dapat dicatat saat resep menunggu.")
    terkini = await db.scalar(select(TelaahResep.id).where(TelaahResep.resep_id == resep_id)
                              .order_by(TelaahResep.id.desc()).limit(1))
    if (terkini or 0) != sebelumnya:
        raise HTTPException(409, "Telaah telah diperbarui. Muat ulang halaman.")
    hasil = TelaahResep(resep_id=resep_id, petugas_id=user.id, keputusan=keputusan, catatan=catatan or None)
    db.add(hasil)
    await db.flush()
    pasien_id = await db.scalar(select(Kunjungan.pasien_id).where(Kunjungan.id == kunjungan_id))
    await log(db, user, keputusan, "telaah_resep", hasil.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/farmasi", status_code=303)


def stok_untuk_resep(obat: str, satuan: str, user: User):
    return (
        cakupan.unit_diizinkan(StokObat.unit_id, user),
        func.lower(StokObat.satuan) == satuan.lower(),
        StokObat.kode_obat.in_(select(KatalogObat.kode).where(func.lower(KatalogObat.nama) == obat.lower())),
    )


def pembagian_batch(batches, jumlah: int):
    hasil = []
    for batch in batches:
        ambil = min(batch.saldo, jumlah)
        hasil.append((batch, ambil))
        jumlah -= ambil
        if jumlah == 0:
            return hasil
    return []


def kode_pembagian(pembagian):
    return sha256(",".join(f"{batch.id}:{jumlah}" for batch, jumlah in pembagian).encode()).hexdigest()


def batch_tersedia(hari: date):
    return (BatchStokObat.saldo > 0, BatchStokObat.kedaluwarsa >= hari)


@router.get("/resep/{resep_id}/penyerahan", response_class=HTMLResponse)
async def formulir_penyerahan(
    request: Request, resep_id: int, user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(
        select(Resep, Pasien).join(Kunjungan, Kunjungan.id == Resep.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id).where(Resep.id == resep_id, resep_dalam_cakupan(user))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Resep tidak ditemukan.")
    if row.Resep.status != "disiapkan":
        raise HTTPException(409, "Resep harus disiapkan sebelum diserahkan.")
    rows = (await db.execute(
        select(StokObat, BatchStokObat, UnitLayanan.nama, Lokasi.nama)
        .join(BatchStokObat, BatchStokObat.stok_id == StokObat.id)
        .join(UnitLayanan, UnitLayanan.id == StokObat.unit_id)
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .where(*stok_untuk_resep(row.Resep.obat, row.Resep.satuan, user),
               *batch_tersedia(date.today()))
        .order_by(Lokasi.nama, UnitLayanan.nama, StokObat.id, BatchStokObat.kedaluwarsa, BatchStokObat.id)
    )).all()
    per_stok = {}
    for stok, batch, unit, lokasi in rows:
        per_stok.setdefault(stok.id, (stok, unit, lokasi, []))[3].append(batch)
    pilihan = []
    for stok, unit, lokasi, batches in per_stok.values():
        rencana = pembagian_batch(batches, row.Resep.jumlah)
        if rencana:
            pilihan.append((stok, unit, lokasi, rencana, kode_pembagian(rencana)))
    return templates.TemplateResponse(
        request=request, name="penyerahan_resep.html",
        context={"active_menu": "farmasi", "resep": row.Resep, "pasien": row.Pasien, "pilihan": pilihan},
        headers={"Cache-Control": "no-store"},
    )


async def transisi(
    request: Request, db: AsyncSession, user: User, resep_id: int, asal: str, tujuan: str,
    *, batch_id: int | None = None, stok_id: int | None = None, kode_rencana: str | None = None,
):
    cakupan_resep = resep_dalam_cakupan(user)
    syarat_telaah = Resep.keputusan_telaah == "disetujui" if tujuan == "disiapkan" else true()
    resep = (await db.execute(
        update(Resep).where(Resep.id == resep_id, Resep.status == asal, cakupan_resep, syarat_telaah)
        .values(status=tujuan).returning(Resep.kunjungan_id, Resep.obat, Resep.satuan, Resep.jumlah)
    )).one_or_none()
    if resep is None:
        tersedia = await db.scalar(select(Resep.status).where(Resep.id == resep_id, cakupan_resep))
        if tersedia is None:
            raise HTTPException(404, "Resep tidak ditemukan.")
        if tersedia == "menunggu" and tujuan == "disiapkan":
            raise HTTPException(409, "Setujui telaah resep sebelum menyiapkan obat.")
        raise HTTPException(409, "Status resep telah berubah. Muat ulang halaman.")
    if tujuan == "diserahkan":
        if stok_id is not None and batch_id is None and kode_rencana:
            sumber = StokObat.id == stok_id
        elif batch_id is not None and stok_id is None and kode_rencana is None:
            sumber = StokObat.id == select(BatchStokObat.stok_id).where(BatchStokObat.id == batch_id).scalar_subquery()
        else:
            raise HTTPException(422, "Pilih stok dan konfirmasi pembagian batch.")
        stok_id = await db.scalar(
            update(StokObat).where(
                sumber, *stok_untuk_resep(resep.obat, resep.satuan, user), StokObat.saldo >= resep.jumlah,
            ).values(saldo=StokObat.saldo - resep.jumlah).returning(StokObat.id)
        )
        if stok_id is None:
            raise HTTPException(409, "Stok tidak tersedia, tidak cocok dengan resep, atau jumlahnya kurang.")
        # Receipts and handovers serialize on the same stock row before changing any batch.
        hari = date.today()
        query = select(BatchStokObat).where(BatchStokObat.stok_id == stok_id, *batch_tersedia(hari))
        if batch_id is not None:
            query = query.where(BatchStokObat.id == batch_id)
        batches = (await db.scalars(query.order_by(BatchStokObat.kedaluwarsa, BatchStokObat.id))).all()
        rencana = pembagian_batch(batches, resep.jumlah)
        if not rencana:
            raise HTTPException(409, "Stok batch yang masih berlaku tidak cukup.")
        if kode_rencana is not None and kode_rencana != kode_pembagian(rencana):
            raise HTTPException(409, "Pembagian batch berubah. Buka kembali formulir penyerahan untuk meninjau.")
        for batch, jumlah in rencana:
            batch.saldo -= jumlah
            db.add(MutasiStokObat(stok_id=stok_id, batch_id=batch.id, petugas_id=user.id,
                                 resep_id=resep_id, perubahan=-jumlah))
    pasien_id = await db.scalar(select(Kunjungan.pasien_id).where(Kunjungan.id == resep.kunjungan_id))
    await log(db, user, tujuan, "resep", resep_id, pasien_id, request.client.host if request.client else None)
    await db.commit()
    return pasien_id, resep.kunjungan_id


@router.post("/resep/{resep_id}/status", dependencies=[Depends(verify_csrf)])
async def ubah_status(
    request: Request, resep_id: int, status: Annotated[Literal["disiapkan", "diserahkan"], Form()],
    batch_id: Annotated[int | None, Form(gt=0)] = None,
    stok_id: Annotated[int | None, Form(gt=0)] = None,
    kode_rencana: Annotated[str | None, Form(pattern=r"^[a-f0-9]{64}$")] = None,
    user: User = Depends(petugas_farmasi), db: AsyncSession = Depends(get_db),
):
    asal = "menunggu" if status == "disiapkan" else "disiapkan"
    await transisi(
        request, db, user, resep_id, asal, status,
        batch_id=batch_id, stok_id=stok_id, kode_rencana=kode_rencana,
    )
    return RedirectResponse("/farmasi", status_code=303)


@router.post("/resep/{resep_id}/batal", dependencies=[Depends(verify_csrf)])
async def batalkan(
    request: Request, resep_id: int, user: User = Depends(penulis), db: AsyncSession = Depends(get_db),
):
    pasien_id, kunjungan_id = await transisi(request, db, user, resep_id, "menunggu", "dibatalkan")
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#resep", status_code=303)
