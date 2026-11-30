from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AksesBagian, CatatanSOAP, Diagnosis, KaryaMahasiswa, Kunjungan, PenugasanPasien,
    TandaVital, TinjauanDuplikat,
)
from app.services.kunjungan import STATUS_AKTIF


async def rangkuman_dampak(db: AsyncSession, tinjauan: TinjauanDuplikat):
    pasien_ids = (tinjauan.sementara_id, tinjauan.kandidat_id)
    metrik = (
        ("Kunjungan", Kunjungan.pasien_id, select().select_from(Kunjungan)),
        ("Kunjungan aktif", Kunjungan.pasien_id, select().select_from(Kunjungan)
         .where(Kunjungan.status.in_(STATUS_AKTIF))),
        ("Catatan CPPT", CatatanSOAP.pasien_id, select().select_from(CatatanSOAP)),
        ("Tanda vital", Kunjungan.pasien_id, select().select_from(TandaVital)
         .join(Kunjungan, Kunjungan.id == TandaVital.kunjungan_id)),
        ("Diagnosis", Kunjungan.pasien_id, select().select_from(Diagnosis)
         .join(Kunjungan, Kunjungan.id == Diagnosis.kunjungan_id)),
        ("Penugasan mahasiswa", PenugasanPasien.pasien_id, select().select_from(PenugasanPasien)),
        ("Izin baca mahasiswa", PenugasanPasien.pasien_id, select().select_from(AksesBagian)
         .join(PenugasanPasien, AksesBagian.penugasan_id == PenugasanPasien.id)),
        ("Karya mahasiswa", KaryaMahasiswa.pasien_id, select().select_from(KaryaMahasiswa)),
    )
    rangkuman = []
    for label, pasien_id, query in metrik:
        hasil = await db.execute(
            query.add_columns(pasien_id, func.count())
            .where(pasien_id.in_(pasien_ids)).group_by(pasien_id)
        )
        counts = {id_: jumlah for id_, jumlah in hasil}
        rangkuman.append((label, *(counts.get(id_, 0) for id_ in pasien_ids)))

    penempatan_bersama = (await db.scalars(
        select(PenugasanPasien.penempatan_id)
        .where(PenugasanPasien.pasien_id.in_(pasien_ids))
        .group_by(PenugasanPasien.penempatan_id)
        .having(func.count() > 1)
    )).all()
    keputusan_lain = await db.scalar(
        select(func.count()).select_from(TinjauanDuplikat)
        .where(TinjauanDuplikat.id != tinjauan.id, TinjauanDuplikat.status == "orang_sama",
               TinjauanDuplikat.sementara_id == tinjauan.sementara_id)
    )
    return rangkuman, len(penempatan_bersama), keputusan_lain
