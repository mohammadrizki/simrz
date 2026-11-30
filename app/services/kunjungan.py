from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, CatatanSOAP, Kunjungan, User
from app.services.cakupan_petugas import unit_diizinkan

STATUS_AKTIF = ("terdaftar", "diperiksa")
MULAI_PERIKSA = "start_exam"

_TAHAP_ASAL = {
    "diperiksa": "terdaftar",
    "selesai": "diperiksa",
    "batal": "terdaftar",
}


async def ubah_tahap_rawat_jalan(db: AsyncSession, user: User, kunjungan_id: int, tahap: str) -> int | None:
    perubahan = update(Kunjungan).where(
        Kunjungan.id == kunjungan_id, Kunjungan.jenis == "rawat_jalan",
        Kunjungan.status == _TAHAP_ASAL[tahap], unit_diizinkan(Kunjungan.unit_layanan_id, user),
    )
    if tahap == "selesai":
        memiliki_cppt = (
            select(CatatanSOAP.id).where(CatatanSOAP.kunjungan_id == Kunjungan.id)
            .correlate(Kunjungan).exists()
        )
        perubahan = perubahan.where(memiliki_cppt)
    if tahap in ("selesai", "batal"):
        perubahan = perubahan.values(keluar_at=func.now())
    return await db.scalar(perubahan.values(status=tahap).returning(Kunjungan.pasien_id))


def mulai_periksa_tercatat():
    return (
        select(func.min(AuditLog.at))
        .where(AuditLog.pasien_id == Kunjungan.pasien_id, AuditLog.entitas == "kunjungan",
               AuditLog.entitas_id == Kunjungan.id, AuditLog.aksi == MULAI_PERIKSA)
        .correlate(Kunjungan)
        .scalar_subquery()
    )


def cppt_pertama():
    return (
        select(func.min(CatatanSOAP.created_at))
        .where(CatatanSOAP.kunjungan_id == Kunjungan.id)
        .correlate(Kunjungan)
        .scalar_subquery()
    )


def kronologi(kunjungan: Kunjungan, mulai_periksa: datetime | None, cppt_awal: datetime | None):
    tahap = [("Terdaftar", kunjungan.masuk_at, "Kunjungan didaftarkan")]
    if mulai_periksa is not None:
        tahap.append(("Diperiksa", mulai_periksa, "Pemeriksaan dimulai"))
    if cppt_awal is not None:
        tahap.append(("CPPT tersimpan" if mulai_periksa else "Diperiksa", cppt_awal, "CPPT pertama dicatat"))
    if kunjungan.status in ("selesai", "batal"):
        tahap.append((
            kunjungan.status.capitalize(), kunjungan.keluar_at,
            "Kunjungan diselesaikan" if kunjungan.status == "selesai" else "Kunjungan dibatalkan",
        ))
    return tahap


def sebagai_utc(waktu: datetime) -> datetime:
    return waktu.replace(tzinfo=UTC) if waktu.tzinfo is None else waktu.astimezone(UTC)


def menit_berlalu(waktu: datetime | None, sekarang: datetime) -> int | None:
    if waktu is None:
        return None
    return max(0, int((sekarang - sebagai_utc(waktu)).total_seconds() // 60))


def format_durasi(menit: int | None) -> str:
    if menit is None:
        return "Waktu belum tercatat"
    jam, sisa = divmod(menit, 60)
    hari, jam = divmod(jam, 24)
    if hari:
        return f"{hari} hari {jam} jam"
    if jam:
        return f"{jam} jam {sisa} mnt"
    return f"{menit} mnt"
