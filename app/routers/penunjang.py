from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import AmendemenHasilPenunjang, KatalogPemeriksaan, Kunjungan, Lokasi, Pasien, PermintaanPenunjang, Role, User
from app.models.auth import PERAN_DOKTER, PERAN_PENUNJANG
from app.services import cakupan_petugas as cakupan
from app.services.kunjungan import kunjungan_untuk_order, menit_berlalu, sebagai_utc
from app.services.laboratorium import hasil_parameter, panel_pesanan, ringkas_parameter
from app.services.profil_fasilitas import layanan_lokasi
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/penunjang")
Jenis = Literal["laboratorium", "radiologi"]
PERAN_PEMINTA = (*PERAN_DOKTER, Role.ADMIN)
peminta = require_user(*PERAN_PEMINTA)
pelaksana = require_user(Role.ADMIN, *PERAN_PENUNJANG)


def pastikan_pelaksana(user: User, jenis: Jenis) -> None:
    if user.role != Role.ADMIN and user.role.value != jenis:
        raise HTTPException(403, "Layanan penunjang ini di luar peran Anda.")


def permintaan_untuk_pelaksana(jenis: Jenis, user: User):
    return (
        select(PermintaanPenunjang, Pasien, Kunjungan)
        .join(Kunjungan, Kunjungan.id == PermintaanPenunjang.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .where(PermintaanPenunjang.jenis == jenis, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )


@router.get("/{jenis}", response_class=HTMLResponse)
async def antrean(
    request: Request, jenis: Jenis, riwayat: bool = False,
    sebelum: Annotated[int | None, Query(gt=0)] = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    query = permintaan_untuk_pelaksana(jenis, user)
    berikut = None
    if riwayat:
        query = query.where(PermintaanPenunjang.status == "selesai")
        if sebelum is not None:
            query = query.where(PermintaanPenunjang.id < sebelum)
        rows = (await db.execute(query.order_by(PermintaanPenunjang.id.desc()).limit(51))).all()
        if len(rows) > 50:
            berikut = rows[49].PermintaanPenunjang.id
            rows = rows[:50]
    else:
        rows = (await db.execute(query.where(PermintaanPenunjang.status.in_(("menunggu", "diproses")))
                                 .order_by(PermintaanPenunjang.dibuat_at, PermintaanPenunjang.id))).all()
    return templates.TemplateResponse(request=request, name="penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "antrean": rows, "riwayat": riwayat, "berikut": berikut},
        headers={"Cache-Control": "no-store"})


@router.post("/katalog", dependencies=[Depends(verify_csrf)])
async def cari_katalog(
    jenis: Annotated[Jenis, Form()], q: Annotated[str, Form(max_length=150)] = "",
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    istilah = q.strip()
    hasil = []
    if len(istilah) != 1:
        hasil = (await db.execute(
            select(KatalogPemeriksaan.kode, KatalogPemeriksaan.nama)
            .where(KatalogPemeriksaan.jenis == jenis,
                   or_(KatalogPemeriksaan.kode.istartswith(istilah, autoescape=True),
                       KatalogPemeriksaan.nama.icontains(istilah, autoescape=True)))
            .order_by((KatalogPemeriksaan.kode == istilah.upper()).desc(),
                      KatalogPemeriksaan.nama, KatalogPemeriksaan.kode)
            .limit(8)
        )).mappings().all()
    return JSONResponse([dict(row) for row in hasil], headers={"Cache-Control": "no-store"})


@router.post("/kunjungan/{kunjungan_id}", dependencies=[Depends(verify_csrf)])
async def buat_permintaan(
    request: Request, kunjungan_id: int, jenis: Annotated[Jenis, Form()],
    pemeriksaan: Annotated[str, Form(min_length=1, max_length=150)],
    kode_pemeriksaan: Annotated[str | None, Form(max_length=40)] = None,
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    pemeriksaan = pemeriksaan.strip()
    if not pemeriksaan:
        raise HTTPException(422, "Isi nama pemeriksaan.")
    kode_pemeriksaan = (kode_pemeriksaan or "").strip().upper() or None
    kunjungan = await kunci_kunjungan_penunjang(db, user, kunjungan_id)
    if kunjungan.status != "diperiksa":
        raise HTTPException(409, "Mulai pemeriksaan sebelum membuat permintaan penunjang.")
    aktif = await layanan_lokasi(db, kunjungan.lokasi_id, pesanan_baru=True)
    if not aktif[jenis]:
        raise HTTPException(409, "Layanan ini nonaktif untuk permintaan baru di lokasi kunjungan.")
    pasien_id = kunjungan.pasien_id
    if kode_pemeriksaan:
        pilihan = await db.get(KatalogPemeriksaan, (jenis, kode_pemeriksaan))
        if pilihan is None:
            raise HTTPException(422, "Kode pemeriksaan tidak tersedia untuk layanan ini.")
        if pilihan.nama != pemeriksaan:
            raise HTTPException(409, "Nama pada katalog telah berubah. Pilih kembali pemeriksaan.")
    order = PermintaanPenunjang(kunjungan_id=kunjungan_id, peminta_id=user.id, jenis=jenis,
                                pemeriksaan=pemeriksaan, kode_pemeriksaan=kode_pemeriksaan)
    db.add(order)
    await db.flush()
    await log(db, user, "create", "permintaan_penunjang", order.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)


async def kunci_kunjungan_penunjang(db: AsyncSession, user: User, kunjungan_id: int):
    row = (await db.execute(
        update(Kunjungan).where(
            Kunjungan.id == kunjungan_id, kunjungan_untuk_order(),
            cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
        ).values(status=Kunjungan.status).returning(Kunjungan.pasien_id, Kunjungan.status, Kunjungan.lokasi_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    return row


class PemeriksaanSOAP(BaseModel):
    jenis: Jenis
    kode: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=40)]
    nama: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    keterangan: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    informasi_klinis: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class KirimanPenunjangSOAP(BaseModel):
    id_permintaan: UUID
    item: Annotated[list[PemeriksaanSOAP], Field(min_length=1, max_length=50)]


@router.post("/kunjungan/{kunjungan_id}/soap", dependencies=[Depends(verify_csrf)])
async def kirim_penunjang_soap(
    request: Request, kunjungan_id: int, kiriman: KirimanPenunjangSOAP,
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    if len({(item.jenis, item.kode) for item in kiriman.item}) != len(kiriman.item):
        raise HTTPException(422, "Daftar pemeriksaan memuat pilihan ganda.")
    kunjungan = await kunci_kunjungan_penunjang(db, user, kunjungan_id)
    ids = [kiriman.id_permintaan, *(uuid5(kiriman.id_permintaan, f"penunjang:{i}") for i in range(1, len(kiriman.item)))]
    tersimpan = {row.id_permintaan: row for row in await db.scalars(
        select(PermintaanPenunjang).where(PermintaanPenunjang.id_permintaan.in_(ids)),
    )}
    if tersimpan:
        if await db.scalar(select(PermintaanPenunjang.id).where(
            PermintaanPenunjang.id_permintaan == uuid5(ids[0], f"penunjang:{len(ids)}"),
        )):
            raise HTTPException(409, "Daftar berbeda dari pengiriman sebelumnya.")
        for id_item, item in zip(ids, kiriman.item, strict=True):
            row = tersimpan.get(id_item)
            if row is None or (
                row.kunjungan_id, row.peminta_id, row.jenis, row.kode_pemeriksaan, row.pemeriksaan,
                row.keterangan, row.informasi_klinis,
            ) != (kunjungan_id, user.id, item.jenis, item.kode, item.nama, item.keterangan or None,
                  item.informasi_klinis or None):
                raise HTTPException(409, "Daftar berbeda dari pengiriman sebelumnya.")
    else:
        if kunjungan.status != "diperiksa":
            raise HTTPException(409, "Permintaan penunjang hanya dapat dikirim saat kunjungan diperiksa.")
        aktif = await layanan_lokasi(db, kunjungan.lokasi_id, pesanan_baru=True)
        if any(not aktif[item.jenis] for item in kiriman.item):
            raise HTTPException(409, "Sebagian layanan nonaktif untuk permintaan baru di lokasi kunjungan.")
        orders = []
        for id_item, item in zip(ids, kiriman.item, strict=True):
            katalog = await db.get(KatalogPemeriksaan, (item.jenis, item.kode))
            if katalog is None or katalog.nama != item.nama:
                raise HTTPException(409, "Katalog telah berubah. Pilih ulang parameter sebelum mengirim.")
            orders.append(PermintaanPenunjang(
                kunjungan_id=kunjungan_id, peminta_id=user.id, id_permintaan=id_item,
                jenis=item.jenis, kode_pemeriksaan=item.kode, pemeriksaan=item.nama,
                keterangan=item.keterangan or None, informasi_klinis=item.informasi_klinis or None,
            ))
        db.add_all(orders)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            if await db.scalar(select(PermintaanPenunjang.id).where(PermintaanPenunjang.id_permintaan.in_(ids)).limit(1)):
                raise HTTPException(409, "Nomor pengiriman sudah digunakan.") from None
            raise
        for order in orders:
            await log(db, user, "create", "permintaan_penunjang", order.id, kunjungan.pasien_id,
                      request.client.host if request.client else None)
        await db.commit()
    return JSONResponse({"jumlah": len(ids), "id_permintaan_berikut": str(uuid4())},
                        status_code=200 if tersimpan else 201, headers={"Cache-Control": "no-store"})


async def transisi(
    request: Request, db: AsyncSession, user: User, order_id: int,
    asal: str, tujuan: str, jenis: Jenis | None = None, *, hasil: str | None = None,
):
    query = (select(Kunjungan.pasien_id, Kunjungan.id)
             .join(PermintaanPenunjang, PermintaanPenunjang.kunjungan_id == Kunjungan.id)
             .where(PermintaanPenunjang.id == order_id, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user)))
    if jenis is not None:
        query = query.where(PermintaanPenunjang.jenis == jenis)
    kunjungan = (await db.execute(query)).one_or_none()
    if kunjungan is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    nilai = {"status": tujuan}
    if hasil is not None:
        nilai.update(hasil=hasil, hasil_oleh_id=user.id, hasil_at=func.now())
    id_diubah = await db.scalar(
        update(PermintaanPenunjang)
        .where(PermintaanPenunjang.id == order_id, PermintaanPenunjang.status == asal,
               PermintaanPenunjang.kunjungan_id.in_(
                   select(Kunjungan.id).where(Kunjungan.id == kunjungan.id,
                                              cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))))
        .values(**nilai).returning(PermintaanPenunjang.id)
    )
    if id_diubah is None:
        raise HTTPException(409, "Status permintaan telah berubah. Muat ulang halaman.")
    await log(db, user, tujuan, "permintaan_penunjang", order_id, kunjungan.pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return kunjungan


async def data_pesanan_lab(db, user, order_id, *, kunci=False):
    pastikan_pelaksana(user, "laboratorium")
    if kunci:
        kunjungan = select(Kunjungan.id).where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        terkunci = await db.scalar(
            update(PermintaanPenunjang).where(
                PermintaanPenunjang.id == order_id, PermintaanPenunjang.jenis == "laboratorium",
                PermintaanPenunjang.kunjungan_id.in_(kunjungan),
            ).values(status=PermintaanPenunjang.status).returning(PermintaanPenunjang.id)
        )
        if terkunci is None:
            raise HTTPException(404, "Pesanan laboratorium tidak ditemukan.")
    row = (await db.execute(
        permintaan_untuk_pelaksana("laboratorium", user)
        .add_columns(Lokasi).join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Pesanan laboratorium tidak ditemukan.")
    return row


@router.get("/laboratorium/{order_id}/spesimen", response_class=HTMLResponse)
async def spesimen_lab(request: Request, order_id: int, user: User = Depends(pelaksana),
                       db: AsyncSession = Depends(get_db)):
    order, pasien, _, lokasi = await data_pesanan_lab(db, user, order_id)
    akhir_tat = sebagai_utc(order.hasil_at) if order.hasil_at else datetime.now(UTC)
    durasi = menit_berlalu(order.spesimen_diterima_at, akhir_tat)
    return templates.TemplateResponse(
        request=request, name="spesimen_laboratorium.html",
        context={"active_menu": "worklist_laboratorium", "order": order, "pasien": pasien,
                 "durasi_tat": durasi},
        headers={"Cache-Control": "no-store"},
    )


TRANSISI_SPESIMEN = {
    "diambil": (None, "ulang"),
    "diterima": (None, "diambil"),
    "ditolak": (None, "diambil", "diterima"),
    "ulang": ("ditolak",),
}


@router.post("/laboratorium/{order_id}/spesimen", dependencies=[Depends(verify_csrf)])
async def catat_spesimen_lab(
    request: Request, order_id: int,
    aksi: Annotated[Literal["diambil", "diterima", "ditolak", "ulang"], Form()],
    versi: Annotated[int, Form(ge=0)],
    identitas: Annotated[str, Form(max_length=80)] = "",
    jenis_spesimen: Annotated[str, Form(max_length=80)] = "",
    alasan: Annotated[str, Form(max_length=500)] = "",
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    order, pasien, kunjungan, lokasi = await data_pesanan_lab(db, user, order_id, kunci=True)
    riwayat = order.riwayat_spesimen or []
    if order.status != "menunggu" or versi != len(riwayat) or order.spesimen_status not in TRANSISI_SPESIMEN[aksi]:
        raise HTTPException(409, "Keadaan spesimen telah berubah. Muat ulang pesanan.")
    aktif = await layanan_lokasi(db, kunjungan.lokasi_id)
    if not aktif["laboratorium"]:
        raise HTTPException(409, "Layanan laboratorium tidak aktif di lokasi ini.")
    identitas, jenis_spesimen, alasan = identitas.strip(), jenis_spesimen.strip(), alasan.strip()
    if aksi in ("diterima", "ditolak") and order.spesimen_status in ("diambil", "diterima"):
        identitas = riwayat[-1]["identitas"]
        jenis_spesimen = riwayat[-1]["jenis"]
    if aksi != "ulang" and not (identitas and jenis_spesimen):
        raise HTTPException(422, "Isi identitas dan jenis spesimen.")
    if aksi == "ditolak" and not alasan:
        raise HTTPException(422, "Isi alasan penolakan spesimen.")
    if aksi in ("diambil", "diterima") and order.spesimen_status in (None, "ulang") and any(
        entri["identitas"] == identitas for entri in riwayat
    ):
        raise HTTPException(422, "Gunakan identitas baru untuk spesimen pengganti.")
    waktu = datetime.now(UTC)
    order.spesimen_status = aksi
    order.riwayat_spesimen = [*riwayat, {
        "aksi": aksi, "identitas": identitas, "jenis": jenis_spesimen, "alasan": alasan,
        "waktu": waktu.isoformat(), "petugas_id": user.id, "petugas": user.nama_lengkap,
    }]
    if aksi == "diterima":
        order.spesimen_diterima_at = waktu
        order.tat_target_menit = lokasi.tat_laboratorium_menit
    elif aksi == "ditolak":
        order.spesimen_diterima_at = None
        order.tat_target_menit = None
    await log(db, user, f"spesimen_{aksi}", "permintaan_penunjang", order_id, pasien.id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)


@router.post("/laboratorium/{order_id}/notifikasi-kritis", dependencies=[Depends(verify_csrf)])
async def catat_notifikasi_kritis(
    request: Request, order_id: int, aksi: Annotated[Literal["hubungi", "konfirmasi"], Form()],
    penerima: Annotated[str, Form(max_length=150)] = "",
    catatan: Annotated[str, Form(max_length=500)] = "",
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    order, pasien, _, _ = await data_pesanan_lab(db, user, order_id, kunci=True)
    notifikasi = dict(order.notifikasi_kritis or {})
    if not order.kritis_terbuka or (aksi == "konfirmasi") != bool(notifikasi.get("hubungi")):
        raise HTTPException(409, "Tahap tindak lanjut sudah berubah.")
    penerima = penerima.strip()
    if aksi == "hubungi" and not penerima:
        raise HTTPException(422, "Isi nama tenaga klinis yang dihubungi.")
    notifikasi[aksi] = {
        "waktu": datetime.now(UTC).isoformat(), "petugas": user.nama_lengkap, "petugas_id": user.id,
        "penerima": penerima or notifikasi.get("hubungi", {}).get("penerima"), "catatan": catatan.strip(),
    }
    order.notifikasi_kritis = notifikasi
    if aksi == "konfirmasi":
        order.kritis_terbuka = False
    await log(db, user, f"kritis_{aksi}", "permintaan_penunjang", order_id, pasien.id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)


@router.get("/{jenis}/{order_id}/hasil", response_class=HTMLResponse)
async def formulir_hasil(
    request: Request, jenis: Jenis, order_id: int,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    row = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user).where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    if row.PermintaanPenunjang.status != "diproses":
        raise HTTPException(409, "Hasil dapat diisi saat pemeriksaan diproses.")
    panel = []
    if jenis == "laboratorium":
        lokasi = await db.get(Lokasi, row.Kunjungan.lokasi_id)
        panel = panel_pesanan(lokasi, row.PermintaanPenunjang.kode_pemeriksaan)
    return templates.TemplateResponse(
        request=request, name="hasil_penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "order": row.PermintaanPenunjang, "pasien": row.Pasien, "panel_lab": panel},
        headers={"Cache-Control": "no-store"},
    )


def kueri_amendemen():
    return (
        select(AmendemenHasilPenunjang, User.nama_lengkap)
        .join(User, User.id == AmendemenHasilPenunjang.petugas_id)
        .order_by(AmendemenHasilPenunjang.id.desc())
    )


@router.get("/{jenis}/{order_id}/amendemen", response_class=HTMLResponse)
async def formulir_amendemen(
    request: Request, jenis: Jenis, order_id: int,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    row = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user).where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    order, pasien, kunjungan = row
    if order.status != "selesai" or order.hasil is None:
        raise HTTPException(409, "Amendemen memerlukan hasil yang sudah diterbitkan.")
    riwayat = (await db.execute(kueri_amendemen()
                               .where(AmendemenHasilPenunjang.permintaan_id == order_id))).all()
    penerbit = await db.scalar(select(User.nama_lengkap).where(User.id == order.hasil_oleh_id))
    await log(db, user, "view_result", "permintaan_penunjang", order.id, kunjungan.pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="amendemen_hasil_penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "order": order, "pasien": pasien,
                 "penerbit": penerbit, "riwayat": riwayat},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{jenis}/{order_id}/amendemen", dependencies=[Depends(verify_csrf)])
async def terbitkan_amendemen(
    request: Request, jenis: Jenis, order_id: int,
    hasil: Annotated[str, Form(min_length=1, max_length=5000)],
    alasan: Annotated[str, Form(min_length=1, max_length=500)],
    versi_awal: Annotated[int, Form(ge=0)],
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    hasil, alasan = hasil.strip(), alasan.strip()
    if not hasil or not alasan:
        raise HTTPException(422, "Isi hasil lengkap dan alasan amendemen.")
    cakupan_order = PermintaanPenunjang.kunjungan_id.in_(
        select(Kunjungan.id).where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )
    cocok = (PermintaanPenunjang.id == order_id, PermintaanPenunjang.jenis == jenis, cakupan_order)
    # Lock the request before checking the current version and appending a replacement.
    order = (await db.execute(
        update(PermintaanPenunjang).where(*cocok, PermintaanPenunjang.status == "selesai",
                                         PermintaanPenunjang.hasil.is_not(None))
        .values(status=PermintaanPenunjang.status)
        .returning(PermintaanPenunjang.kunjungan_id, PermintaanPenunjang.hasil)
    )).one_or_none()
    if order is None:
        if await db.scalar(select(PermintaanPenunjang.id).where(*cocok)) is None:
            raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
        raise HTTPException(409, "Amendemen memerlukan hasil yang sudah diterbitkan.")
    terakhir = await db.scalar(
        select(AmendemenHasilPenunjang).where(AmendemenHasilPenunjang.permintaan_id == order_id)
        .order_by(AmendemenHasilPenunjang.id.desc()).limit(1)
    )
    if (terakhir.id if terakhir else 0) != versi_awal:
        raise HTTPException(409, "Hasil telah diperbarui. Buka versi terbaru sebelum menerbitkan amendemen.")
    if hasil == (terakhir.hasil if terakhir else order.hasil):
        raise HTTPException(422, "Isi amendemen harus berbeda dari hasil yang berlaku.")
    amendemen = AmendemenHasilPenunjang(permintaan_id=order_id, petugas_id=user.id, hasil=hasil, alasan=alasan)
    db.add(amendemen)
    await db.flush()
    pasien_id = await db.scalar(select(Kunjungan.pasien_id).where(Kunjungan.id == order.kunjungan_id))
    await log(db, user, "amend", "amendemen_hasil_penunjang", amendemen.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/{jenis}/{order_id}/amendemen", status_code=303)


@router.post("/{jenis}/{order_id}/status", dependencies=[Depends(verify_csrf)])
async def ubah_status(
    request: Request, jenis: Jenis, order_id: int, status: Annotated[Literal["diproses", "selesai"], Form()],
    hasil: Annotated[str | None, Form(max_length=5000)] = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    isi = hasil.strip() if hasil else None
    if jenis == "laboratorium":
        order, _, _, lokasi = await data_pesanan_lab(db, user, order_id, kunci=True)
        asal_diperlukan = "diproses" if status == "selesai" else "menunggu"
        if order.status != asal_diperlukan:
            raise HTTPException(409, "Status permintaan telah berubah. Muat ulang halaman.")
        if order.spesimen_status not in (None, "diterima"):
            raise HTTPException(409, "Terima spesimen sebelum memproses atau menerbitkan hasil.")
        if status == "selesai":
            form = await request.form()
            parameter = hasil_parameter(form, panel_pesanan(lokasi, order.kode_pemeriksaan))
            kritis = form.get("hasil_kritis") == "true" or any(item["kritis"] for item in parameter)
            if parameter or kritis:
                isi = "\n\n".join(filter(None, (
                    "Hasil kritis · perlu komunikasi klinis" if kritis else "",
                    ringkas_parameter(parameter), isi,
                )))
                if len(isi) > 5000:
                    raise HTTPException(422, "Ringkas isian hasil hingga maksimal 5000 karakter.")
                order.hasil_terstruktur = parameter
                order.kritis_terbuka = kritis
    if status == "selesai" and not isi:
        raise HTTPException(422, "Isi hasil pemeriksaan sebelum menerbitkan.")
    if status == "diproses" and isi:
        raise HTTPException(422, "Hasil hanya dapat diterbitkan saat pemeriksaan selesai.")
    asal = "menunggu" if status == "diproses" else "diproses"
    await transisi(request, db, user, order_id, asal, status, jenis, hasil=isi or None)
    if jenis == "laboratorium" and order.kritis_terbuka:
        return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)
    if jenis == "laboratorium" and order.spesimen_status:
        return RedirectResponse(f"/penunjang/laboratorium/{order_id}/hasil" if status == "diproses"
                                else "/rawat-jalan?tampilan=laboratorium", status_code=303)
    return RedirectResponse(f"/penunjang/{jenis}", status_code=303)


@router.post("/{order_id}/batal", dependencies=[Depends(verify_csrf)])
async def batalkan(
    request: Request, order_id: int, user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    pasien_id, kunjungan_id = await transisi(request, db, user, order_id, "menunggu", "dibatalkan")
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)
