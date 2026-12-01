from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Penilaian, PenilaianSkor, Rubrik, RubrikKriteria, User


async def baca_penilaian(db: AsyncSession, karya_id: int, versi: int):
    penilaian = (await db.execute(
        select(Penilaian, Rubrik.nama, User.nama_lengkap)
        .join(Rubrik, Rubrik.id == Penilaian.rubrik_id)
        .join(User, User.id == Penilaian.penilai_id)
        .where(Penilaian.karya_id == karya_id, Penilaian.versi == versi)
        .order_by(Penilaian.id.desc()).limit(1)
    )).one_or_none()
    if penilaian is None:
        return None, []
    rincian = (await db.execute(
        select(PenilaianSkor, RubrikKriteria)
        .join(RubrikKriteria, RubrikKriteria.id == PenilaianSkor.kriteria_id)
        .where(PenilaianSkor.penilaian_id == penilaian.Penilaian.id)
        .order_by(RubrikKriteria.urutan, RubrikKriteria.id)
    )).all()
    return penilaian, rincian
