"""Supervisor-controlled, read-only access of students to parts of the REAL chart.

Default deny: a student sees nothing of the real chart until the supervising teacher switches
a section on for that specific student and patient. Revoking takes effect immediately because
access is checked on every read. Students can never write to the real chart.
"""
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import (
    AksesBagian, BagianRekam, BAGIAN_TERSEDIA, Penempatan, PenugasanPasien,
)
from app.models.auth import PERAN_DOKTER, Role, User
from app.models.emr import CatatanSOAP
from app.models.pemeriksaan import Diagnosis, TandaVital
from app.services import pemeriksaan
from app.services.workflow import WorkflowError, _aktif, log, periksa_akses_pasien

PERAN_KLINIS = (*PERAN_DOKTER, Role.NURSE, Role.ADMIN)


async def penugasan_aktif(db: AsyncSession, student: User, pasien_id: int, hari: date | None = None) -> list[PenugasanPasien]:
    """Active assignments of this patient to this student's active placements."""
    hari = hari or date.today()
    pens = (await db.execute(select(Penempatan).where(Penempatan.mahasiswa_id == student.id))).scalars().all()
    ids = [p.id for p in pens if _aktif(p.mulai, p.selesai, hari)]
    if not ids:
        return []
    rows = (await db.execute(
        select(PenugasanPasien).where(PenugasanPasien.penempatan_id.in_(ids), PenugasanPasien.pasien_id == pasien_id)
    )).scalars().all()
    return [r for r in rows if _aktif(r.mulai, r.selesai, hari)]


async def _wewenang_pembimbing(db: AsyncSession, actor: User, penugasan: PenugasanPasien) -> None:
    pen = await db.get(Penempatan, penugasan.penempatan_id)
    if not (actor.role == Role.ADMIN or (actor.role == Role.TEACHER and pen and pen.pembimbing_id == actor.id)):
        raise WorkflowError("Only the supervising teacher (or an admin) can change chart access.", "Hanya pembimbing mahasiswa ini (atau admin) yang dapat mengubah akses chart.")


async def atur_akses_bagian(
    db: AsyncSession, actor: User, penugasan: PenugasanPasien, bagian: BagianRekam, diizinkan: bool,
) -> AksesBagian:
    await _wewenang_pembimbing(db, actor, penugasan)
    if bagian not in BAGIAN_TERSEDIA:
        raise WorkflowError(f"The '{bagian.value}' section is not available yet.")
    row = (await db.execute(
        select(AksesBagian).where(AksesBagian.penugasan_id == penugasan.id, AksesBagian.bagian == bagian)
    )).scalar_one_or_none()
    if row is None:
        row = AksesBagian(penugasan_id=penugasan.id, bagian=bagian, diizinkan=diizinkan, diubah_oleh_id=actor.id)
        db.add(row)
    else:
        row.diizinkan, row.diubah_oleh_id = diizinkan, actor.id
    await db.flush()
    await log(db, actor, "grant" if diizinkan else "revoke", f"akses:{bagian.value}", row.id, penugasan.pasien_id)
    return row


async def atur_akses_semua(db: AsyncSession, actor: User, penugasan: PenugasanPasien, diizinkan: bool) -> None:
    for bagian in BAGIAN_TERSEDIA:
        await atur_akses_bagian(db, actor, penugasan, bagian, diizinkan)


async def peta_akses(db: AsyncSession, penugasan_ids: list[int]) -> dict[int, set[BagianRekam]]:
    """penugasan_id -> set of sections currently enabled."""
    out: dict[int, set[BagianRekam]] = {i: set() for i in penugasan_ids}
    if penugasan_ids:
        rows = (await db.execute(
            select(AksesBagian).where(AksesBagian.penugasan_id.in_(penugasan_ids), AksesBagian.diizinkan.is_(True))
        )).scalars().all()
        for r in rows:
            out[r.penugasan_id].add(r.bagian)
    return out


async def bagian_diizinkan(db: AsyncSession, student: User, pasien_id: int, hari: date | None = None) -> set[BagianRekam]:
    aktif = await penugasan_aktif(db, student, pasien_id, hari)
    peta = await peta_akses(db, [a.id for a in aktif])
    return set().union(*peta.values()) if peta else set()


async def _pilih_bagian_mahasiswa(
    db: AsyncSession, user: User, pasien_id: int, diminta: BagianRekam | None, ip: str | None,
) -> tuple[BagianRekam, list[BagianRekam]]:
    if user.role != Role.STUDENT:
        raise WorkflowError("This chart is reserved for students.")
    await periksa_akses_pasien(db, user, pasien_id, ip)
    izin = BAGIAN_TERSEDIA & await bagian_diizinkan(db, user, pasien_id)
    tersedia = [bagian for bagian in BagianRekam if bagian in izin]
    bagian = diminta or (tersedia[0] if tersedia else BagianRekam.CATATAN_SOAP)
    if bagian not in izin:
        await log(db, user, "denied", bagian.value, None, pasien_id, ip)
        await db.commit()
        raise WorkflowError("Your supervisor has not enabled this part of the chart for you.",
                            "Pembimbing Anda belum mengizinkan Anda membaca bagian chart ini.")
    return bagian, tersedia


async def _catatan_soap_pasien(db: AsyncSession, pasien_id: int):
    return (await db.scalars(
        select(CatatanSOAP).where(CatatanSOAP.pasien_id == pasien_id)
        .order_by(CatatanSOAP.created_at.desc(), CatatanSOAP.id.desc())
    )).all()


async def baca_chart_mahasiswa(
    db: AsyncSession, user: User, pasien_id: int, diminta: BagianRekam | None, ip: str | None,
):
    """Only query the selected section after checking this patient's active assignment and grant."""
    bagian, tersedia = await _pilih_bagian_mahasiswa(db, user, pasien_id, diminta, ip)
    if bagian == BagianRekam.CATATAN_SOAP:
        rows = await _catatan_soap_pasien(db, pasien_id)
    else:
        kueri, model = {
            BagianRekam.TANDA_VITAL: (pemeriksaan.kueri_tanda_vital, TandaVital),
            BagianRekam.DIAGNOSIS: (pemeriksaan.kueri_diagnosis, Diagnosis),
        }[bagian]
        rows = await pemeriksaan.riwayat_pemeriksaan_pasien(db, pasien_id, kueri(), model)
    await log(db, user, "view", bagian.value, None, pasien_id, ip)
    return bagian, tersedia, rows


async def baca_catatan_asli(db: AsyncSession, user: User, pasien_id: int, ip: str | None = None) -> list[CatatanSOAP]:
    """Read the real doctors' notes. Students require an active assignment and SOAP access."""
    if user.role == Role.STUDENT:
        _, _, rows = await baca_chart_mahasiswa(db, user, pasien_id, BagianRekam.CATATAN_SOAP, ip)
        return list(rows)
    if user.role not in PERAN_KLINIS:
        raise WorkflowError("Your role cannot read clinical notes.")
    await periksa_akses_pasien(db, user, pasien_id, ip)
    rows = await _catatan_soap_pasien(db, pasien_id)
    await log(db, user, "view", "catatan_soap", None, pasien_id, ip)
    return list(rows)
