from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Lokasi, Organisasi

Profil = Literal["umum", "praktik_mandiri", "klinik"]
LAYANAN_OPSIONAL = {
    "laboratorium": "Laboratorium",
    "radiologi": "Radiologi",
    "farmasi": "Farmasi",
}
PROFIL = {
    "umum": "Umum",
    "praktik_mandiri": "Praktik mandiri",
    "klinik": "Klinik",
}

# The general profile preserves the behavior of installations created before profiles.
LAYANAN_BAWAAN = {
    "umum": frozenset(LAYANAN_OPSIONAL),
    "praktik_mandiri": frozenset(),
    "klinik": frozenset({"farmasi"}),
}


def layanan_efektif(profil: str, lokasi: Lokasi) -> dict[str, bool]:
    bawaan = LAYANAN_BAWAAN[profil]
    hasil = {}
    for nama in LAYANAN_OPSIONAL:
        status = getattr(lokasi, f"aktif_{nama}")
        hasil[nama] = nama in bawaan if status is None else status
    return hasil


async def layanan_lokasi(db: AsyncSession, lokasi_id: int) -> dict[str, bool]:
    lokasi, profil = (await db.execute(
        select(Lokasi, Organisasi.profil).join(Organisasi)
        .where(Lokasi.id == lokasi_id)
    )).one()
    return layanan_efektif(profil, lokasi)
