from datetime import UTC, datetime
from math import ceil

from sqlalchemy import DateTime, extract, func, literal, or_, select

from app.models import AdmisiRawatInap, Kunjungan, Lokasi, Organisasi, Pasien, PermintaanPenunjang, TempatTidur, UnitLayanan
from app.services import cakupan_petugas as cakupan
from app.services.profil_fasilitas import LAYANAN_BAWAAN

UKURAN_HALAMAN = 50


def kueri_unit(user):
    profil_aktif = tuple(profil for profil, layanan in LAYANAN_BAWAAN.items() if "laboratorium" in layanan)
    return (
        select(UnitLayanan.id, UnitLayanan.nama, Lokasi.id.label("lokasi_id"), Lokasi.nama.label("lokasi"))
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .join(Organisasi, Organisasi.id == Lokasi.organisasi_id)
        .where(cakupan.unit_diizinkan(UnitLayanan.id, user),
               func.coalesce(Lokasi.aktif_laboratorium, Organisasi.profil.in_(profil_aktif)))
    )


async def data_worklist(db, user, lokasi_id, unit_id, halaman, *, tat=None):
    unit = kueri_unit(user).subquery()
    pesanan = PermintaanPenunjang
    sekarang = literal(datetime.now(UTC), type_=DateTime(timezone=True))
    akhir = func.coalesce(pesanan.hasil_at, sekarang)
    if db.get_bind().dialect.name == "sqlite":
        detik = (func.julianday(akhir) - func.julianday(pesanan.spesimen_diterima_at)) * 86400
    else:
        detik = extract("epoch", akhir - pesanan.spesimen_diterima_at)
    lewat = detik > pesanan.tat_target_menit * 60
    kueri = (
        select(pesanan.id, pesanan.pemeriksaan, pesanan.status, pesanan.dibuat_at,
               Kunjungan.id.label("kunjungan_id"), Kunjungan.no_kunjungan, Kunjungan.pasien_id,
               Pasien.nama_lengkap, Pasien.no_rm, unit.c.nama.label("unit"), unit.c.lokasi,
               TempatTidur.kode.label("tempat_tidur"), pesanan.spesimen_status,
               pesanan.kritis_terbuka, pesanan.tat_target_menit,
               detik.label("tat_detik"), lewat.label("tat_lewat"))
        .join(Kunjungan, Kunjungan.id == pesanan.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .join(unit, (unit.c.id == Kunjungan.unit_layanan_id) & (unit.c.lokasi_id == Kunjungan.lokasi_id))
        .outerjoin(AdmisiRawatInap, AdmisiRawatInap.kunjungan_id == Kunjungan.id)
        .outerjoin(TempatTidur, TempatTidur.id == AdmisiRawatInap.tempat_tidur_id)
        .where(pesanan.jenis == "laboratorium",
               or_(pesanan.status.in_(("menunggu", "diproses")), pesanan.kritis_terbuka.is_(True)))
    )
    if lokasi_id is not None:
        kueri = kueri.where(unit.c.lokasi_id == lokasi_id)
    if unit_id is not None:
        kueri = kueri.where(unit.c.id == unit_id)
    if tat == "lewat":
        kueri = kueri.where(lewat)
    jumlah = await db.scalar(select(func.count()).select_from(kueri.order_by(None).subquery()))
    total_halaman = max(1, ceil(jumlah / UKURAN_HALAMAN))
    halaman = min(halaman, total_halaman)
    rows = (await db.execute(
        kueri.order_by(pesanan.dibuat_at, pesanan.id)
        .offset((halaman - 1) * UKURAN_HALAMAN).limit(UKURAN_HALAMAN)
    )).all()
    return rows, jumlah, halaman, total_halaman
