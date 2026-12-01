from datetime import date

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import JenisKarya, KaryaMahasiswa, Penempatan, Penilaian, PenugasanPasien, Role, Stase, StatusKarya, User


def dalam_periode(model, hari: date):
    return model.mulai <= hari, or_(model.selesai.is_(None), model.selesai >= hari)


def batasi_penempatan(query: Select, user: User, aktif: bool, hari: date) -> Select:
    if user.role == Role.TEACHER:
        query = query.where(Penempatan.pembimbing_id == user.id)
    if aktif:
        query = query.where(*dalam_periode(Penempatan, hari))
    return query


async def progres_stase(db: AsyncSession, user: User, aktif: bool, hari: date):
    penempatan = batasi_penempatan(
        select(Penempatan.id, Penempatan.stase_id, Penempatan.mahasiswa_id), user, aktif, hari,
    ).cte("penempatan_dasbor")
    angkatan = (
        select(penempatan.c.stase_id, func.count().label("penempatan"),
               func.count(func.distinct(penempatan.c.mahasiswa_id)).label("mahasiswa"))
        .group_by(penempatan.c.stase_id).subquery()
    )

    karya = (
        select(KaryaMahasiswa.id, KaryaMahasiswa.versi, KaryaMahasiswa.status,
               KaryaMahasiswa.pasien_id, KaryaMahasiswa.penempatan_id, penempatan.c.stase_id)
        .join(penempatan, penempatan.c.id == KaryaMahasiswa.penempatan_id)
        .where(KaryaMahasiswa.jenis == JenisKarya.SOAP,
               KaryaMahasiswa.penulis_id == penempatan.c.mahasiswa_id)
    ).cte("karya_dasbor")
    belum_mulai = ~select(karya.c.id).where(
        karya.c.penempatan_id == PenugasanPasien.penempatan_id, karya.c.pasien_id == PenugasanPasien.pasien_id,
    ).exists()
    penugasan = select(
        penempatan.c.stase_id, func.count().label("penugasan"),
        func.count().filter(belum_mulai).label("belum_mulai"),
    ).join(PenugasanPasien, PenugasanPasien.penempatan_id == penempatan.c.id)
    if aktif:
        penugasan = penugasan.where(*dalam_periode(PenugasanPasien, hari))
    penugasan = penugasan.group_by(penempatan.c.stase_id).subquery()

    nilai_terakhir = (
        select(Penilaian.nilai_akhir)
        .where(Penilaian.karya_id == karya.c.id, Penilaian.versi == karya.c.versi)
        .order_by(Penilaian.id.desc()).limit(1).scalar_subquery()
    )
    selesai = karya.c.status == StatusKarya.GRADED
    rangkuman = (
        select(
            karya.c.stase_id,
            func.count().filter(karya.c.status == StatusKarya.DRAFT).label("draf"),
            func.count().filter(karya.c.status == StatusKarya.SUBMITTED).label("menunggu"),
            func.count().filter(karya.c.status == StatusKarya.REVISION).label("revisi"),
            func.count().filter(selesai).label("dinilai"),
            func.count(nilai_terakhir).filter(selesai).label("jumlah_nilai"),
            func.avg(nilai_terakhir).filter(selesai).label("rata_rata"),
        ).group_by(karya.c.stase_id).subquery()
    )
    query = (
        select(
            Stase.id, Stase.nama, angkatan.c.mahasiswa, angkatan.c.penempatan,
            func.coalesce(penugasan.c.penugasan, 0).label("penugasan"),
            func.coalesce(penugasan.c.belum_mulai, 0).label("belum_mulai"),
            func.coalesce(rangkuman.c.draf, 0).label("draf"),
            func.coalesce(rangkuman.c.menunggu, 0).label("menunggu"),
            func.coalesce(rangkuman.c.revisi, 0).label("revisi"),
            func.coalesce(rangkuman.c.dinilai, 0).label("dinilai"),
            func.coalesce(rangkuman.c.jumlah_nilai, 0).label("jumlah_nilai"), rangkuman.c.rata_rata,
        ).join(angkatan, angkatan.c.stase_id == Stase.id)
        .outerjoin(penugasan, penugasan.c.stase_id == Stase.id)
        .outerjoin(rangkuman, rangkuman.c.stase_id == Stase.id)
        .order_by(Stase.nama, Stase.id)
    )
    return (await db.execute(query)).all()
