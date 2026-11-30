from sqlalchemy import select

from app.models import PenempatanDokter, User
from app.models.auth import PERAN_DOKTER


def dokter_aktif_per_unit():
    return (
        select(PenempatanDokter, User)
        .join(User, User.id == PenempatanDokter.dokter_id)
        .where(PenempatanDokter.aktif.is_(True), User.is_active.is_(True),
               User.role.in_(PERAN_DOKTER))
    )
