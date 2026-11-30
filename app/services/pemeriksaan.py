from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Diagnosis, Kunjungan, TandaVital, User
from app.models.auth import PERAN_DOKTER, Role

PERAN_DIAGNOSIS = (*PERAN_DOKTER, Role.ADMIN)


def kueri_tanda_vital():
    return (
        select(TandaVital, User.nama_lengkap)
        .join(User, User.id == TandaVital.dicatat_oleh_id)
        .order_by(TandaVital.dicatat_at.desc(), TandaVital.id.desc())
    )


def kueri_diagnosis():
    return (
        select(Diagnosis, User.nama_lengkap)
        .join(User, User.id == Diagnosis.dicatat_oleh_id)
        .order_by(Diagnosis.digantikan_at.is_not(None), Diagnosis.utama.desc(), Diagnosis.dicatat_at.desc(), Diagnosis.id.desc())
    )


async def tanda_vital_kunjungan(db: AsyncSession, kunjungan_id: int):
    return (await db.execute(kueri_tanda_vital().where(TandaVital.kunjungan_id == kunjungan_id))).all()


async def diagnosis_kunjungan(db: AsyncSession, kunjungan_id: int):
    return (await db.execute(kueri_diagnosis().where(Diagnosis.kunjungan_id == kunjungan_id))).all()


async def riwayat_pemeriksaan_pasien(db: AsyncSession, pasien_id: int, kueri, model):
    return (await db.execute(
        kueri.add_columns(Kunjungan).join(Kunjungan, Kunjungan.id == model.kunjungan_id)
        .where(Kunjungan.pasien_id == pasien_id, model.digantikan_at.is_(None))
        .order_by(None)
        .order_by(Kunjungan.masuk_at.desc(), Kunjungan.id.desc(), model.dicatat_at.desc(), model.id.desc())
    )).all()


async def tandai_digantikan(db: AsyncSession, catatan: TandaVital | Diagnosis, asal_id: int) -> bool:
    model = type(catatan)
    return await db.scalar(
        update(model).where(
            model.id == asal_id, model.kunjungan_id == catatan.kunjungan_id,
            model.digantikan_at.is_(None),
        ).values(digantikan_at=func.now()).returning(model.id)
    ) is not None


def teks_tanda_vital(catatan: TandaVital) -> str:
    hasil = []
    if catatan.sistolik is not None and catatan.diastolik is not None:
        hasil.append(f"TD {catatan.sistolik}/{catatan.diastolik} mmHg")
    for label, nilai, satuan in (
        ("Nadi", catatan.nadi, "kali/menit"),
        ("Respirasi", catatan.respirasi, "kali/menit"),
        ("Suhu", catatan.suhu, "°C"),
        ("SpO₂", catatan.saturasi, "%"),
        ("Berat", catatan.berat, "kg"),
    ):
        if nilai is not None:
            hasil.append(f"{label} {nilai} {satuan}")
    return "; ".join(hasil)
