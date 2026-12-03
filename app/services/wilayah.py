from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ReferensiWilayah

_BATAS_HASIL = 20


async def cari(db: AsyncSession, istilah: str, kecamatan: str = "") -> dict:
    istilah = " ".join(istilah.casefold().split())
    kecamatan = " ".join(kecamatan.casefold().split())
    if len(istilah) < 2:
        return {"hasil": [], "total": 0}

    wilayah = ReferensiWilayah
    stmt = select(
        wilayah.kode, wilayah.kelurahan, wilayah.kecamatan,
        wilayah.kabupaten, wilayah.provinsi, wilayah.kode_pos,
        func.count().over().label("total"),
    ).where(wilayah.kelurahan_cari.startswith(istilah, autoescape=True))
    if kecamatan:
        stmt = stmt.where(wilayah.kecamatan_cari.startswith(kecamatan, autoescape=True))
    stmt = stmt.order_by(
        wilayah.kelurahan_cari, wilayah.kecamatan_cari, wilayah.kabupaten, wilayah.kode,
    ).limit(_BATAS_HASIL)

    baris = (await db.execute(stmt)).mappings().all()
    return {
        "hasil": [{kunci: nilai for kunci, nilai in item.items() if kunci != "total"} for item in baris],
        "total": baris[0]["total"] if baris else 0,
    }
