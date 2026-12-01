from sqlalchemy import select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import settings
from app.models import AksesUnitPetugas, Kunjungan, Role, User
from app.models.auth import PERAN_DOKTER, PERAN_PENUNJANG

PERAN_PETUGAS_UNIT = (*PERAN_DOKTER, Role.NURSE, Role.REGISTRAR, Role.PHARMACIST, *PERAN_PENUNJANG)


def dibatasi(user: User) -> bool:
    return settings.batasi_akses_unit and user.role != Role.ADMIN


def unit_diizinkan(unit_id, user: User):
    if not dibatasi(user):
        return true()
    return unit_id.in_(
        select(AksesUnitPetugas.unit_layanan_id).where(AksesUnitPetugas.user_id == user.id)
    )


def pasien_diizinkan(pasien_id, user: User):
    # The patient registry serves the whole organization. Visit details use unit scope separately.
    if not dibatasi(user) or user.role == Role.REGISTRAR:
        return true()
    return select(Kunjungan.id).where(
        Kunjungan.pasien_id == pasien_id, Kunjungan.jenis.in_(("rawat_jalan", "rawat_inap", "igd")),
        unit_diizinkan(Kunjungan.unit_layanan_id, user),
    ).exists()


async def kunjungan_diizinkan(
    db: AsyncSession, user: User, kunjungan_id: int, *, jenis: tuple[str, ...] = ("rawat_jalan",),
) -> bool:
    if not dibatasi(user):
        return True
    return bool(await db.scalar(
        select(Kunjungan.id).where(
            Kunjungan.id == kunjungan_id, Kunjungan.jenis.in_(jenis),
            unit_diizinkan(Kunjungan.unit_layanan_id, user),
        )
    ))


async def kunci_akses_pendaftaran(db: AsyncSession, user: User, unit_id: int) -> bool:
    if not dibatasi(user):
        return True
    # Keep the grant locked until the visit is registered or the transaction rolls back.
    return await db.scalar(
        update(AksesUnitPetugas).where(AksesUnitPetugas.user_id == user.id,
                                      AksesUnitPetugas.unit_layanan_id == unit_id)
        .values(unit_layanan_id=AksesUnitPetugas.unit_layanan_id)
        .returning(AksesUnitPetugas.user_id)
    ) is not None
