from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AdmisiRawatInap, AuditLog, CatatanSOAP, Kunjungan, Triase, User
from app.services.cakupan_petugas import unit_diizinkan

STATUS_AKTIF = ("terdaftar", "diperiksa")
MULAI_PERIKSA = "start_exam"

_TAHAP_ASAL = {
    "diperiksa": "terdaftar",
    "selesai": "diperiksa",
    "batal": "terdaftar",
}


def admisi_tercatat(*, aktif: bool = False):
    admisi = select(AdmisiRawatInap.kunjungan_id).where(
        AdmisiRawatInap.kunjungan_id == Kunjungan.id,
        AdmisiRawatInap.pasien_id == Kunjungan.pasien_id,
    )
    if aktif:
        admisi = admisi.where(AdmisiRawatInap.selesai_at.is_(None))
    return admisi.correlate(Kunjungan).exists()


def kunjungan_untuk_order():
    return or_(
        Kunjungan.jenis.in_(("rawat_jalan", "igd")),
        (Kunjungan.jenis == "rawat_inap") & admisi_tercatat(),
    )


async def ubah_tahap_kunjungan(db: AsyncSession, user: User, kunjungan_id: int, tahap: str) -> int | None:
    jenis_diizinkan = Kunjungan.jenis == "rawat_jalan"
    if tahap == "diperiksa":
        triase_tersimpan = select(Triase.id).where(Triase.kunjungan_id == Kunjungan.id).correlate(Kunjungan).exists()
        jenis_diizinkan = or_(jenis_diizinkan, (Kunjungan.jenis == "igd") & triase_tersimpan)
    elif tahap == "selesai":
        jenis_diizinkan = Kunjungan.jenis.in_(("rawat_jalan", "igd"))
    perubahan = update(Kunjungan).where(
        Kunjungan.id == kunjungan_id, jenis_diizinkan,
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


def triase_pertama():
    return (
        select(func.min(Triase.dicatat_at))
        .where(Triase.kunjungan_id == Kunjungan.id)
        .correlate(Kunjungan)
        .scalar_subquery()
    )


def kronologi(
    kunjungan: Kunjungan, mulai_periksa: datetime | None, cppt_awal: datetime | None,
    triase_awal: datetime | None,
):
    inap = kunjungan.jenis == "rawat_inap"
    tahap = [("Admisi", kunjungan.masuk_at, "Pasien masuk rawat inap")] if inap else [
        ("Terdaftar", kunjungan.masuk_at, "Kunjungan didaftarkan"),
    ]
    if triase_awal is not None:
        tahap.append(("Triase", triase_awal, "Triase pertama dicatat"))
    if mulai_periksa is not None:
        tahap.append(("Diperiksa", mulai_periksa, "Pemeriksaan dimulai"))
    if cppt_awal is not None:
        tahap.append(("CPPT tersimpan" if mulai_periksa or inap else "Diperiksa", cppt_awal, "CPPT pertama dicatat"))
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
