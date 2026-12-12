from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Kunjungan, Lokasi, Organisasi, PermintaanPenunjang, Resep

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


async def layanan_lokasi(db: AsyncSession, lokasi_id: int, *, pesanan_baru: bool = False) -> dict[str, bool]:
    if pesanan_baru:
        # Lock the profile before the location, in the same order as configuration changes.
        profil = await db.scalar(select(Organisasi.profil).where(Organisasi.id == 1).with_for_update(read=True))
        lokasi = await db.get(Lokasi, lokasi_id, with_for_update={"read": True})
        return layanan_efektif(profil, lokasi)
    lokasi, profil = (await db.execute(
        select(Lokasi, Organisasi.profil).join(Organisasi)
        .where(Lokasi.id == lokasi_id)
    )).one()
    return layanan_efektif(profil, lokasi)


async def pastikan_layanan_bisa_dinonaktifkan(
    db: AsyncSession, lokasi_per_layanan: dict[str, list[int]],
) -> None:
    for jenis, lokasi_ids in lokasi_per_layanan.items():
        if not lokasi_ids:
            continue
        if jenis == "farmasi":
            pekerjaan = select(Resep.id).join(Kunjungan).where(Resep.status.in_(("menunggu", "disiapkan")))
        else:
            pekerjaan = select(PermintaanPenunjang.id).join(Kunjungan).where(
                PermintaanPenunjang.jenis == jenis,
                PermintaanPenunjang.status.in_(("menunggu", "diproses")),
            )
        if await db.scalar(select(pekerjaan.where(Kunjungan.lokasi_id.in_(lokasi_ids)).exists())):
            raise HTTPException(409, f"{LAYANAN_OPSIONAL[jenis]} masih memiliki pekerjaan aktif. Selesaikan terlebih dahulu.")
