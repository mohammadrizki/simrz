import pytest
import pytest_asyncio
from datetime import date, timedelta
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
from app.models import (
    User, Role, Pasien, CatatanSOAP, Stase, Penempatan, Rubrik, RubrikKriteria,
    JenisKarya, KaryaMahasiswa, KaryaVersi, AuditLog, StatusKarya,
)
from app.services import workflow as wf

TODAY = date.today()


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def world(db):
    mhs = User(username="mhs", password_hash="x", nama_lengkap="Siti", role=Role.STUDENT)
    mhs2 = User(username="mhs2", password_hash="x", nama_lengkap="Andi", role=Role.STUDENT)
    dosen = User(username="dosen", password_hash="x", nama_lengkap="dr. Ahmad", role=Role.TEACHER)
    lain = User(username="lain", password_hash="x", nama_lengkap="dr. Lain", role=Role.TEACHER)
    p1 = Pasien(no_rm="RM-000001", nama_lengkap="Budi")
    p2 = Pasien(no_rm="RM-000002", nama_lengkap="Sari")
    stase = Stase(nama="Penyakit Dalam")
    rub = Rubrik(nama="Penilaian SOAP", jenis=JenisKarya.SOAP, kriteria=[
        RubrikKriteria(urutan=1, nama="Subjective", bobot=1, skor_maks=4),
        RubrikKriteria(urutan=2, nama="Assessment", bobot=2, skor_maks=4),
    ])
    db.add_all([mhs, mhs2, dosen, lain, p1, p2, stase, rub])
    await db.flush()
    pen = Penempatan(mahasiswa_id=mhs.id, pembimbing_id=dosen.id, stase_id=stase.id, mulai=TODAY - timedelta(days=5))
    db.add(pen)
    await db.flush()
    await wf.tugaskan_pasien(db, dosen, pen, p1.id, mulai=TODAY - timedelta(days=5))
    karya = await wf.buat_karya(db, mhs, p1.id, pen)
    return dict(mhs=mhs, mhs2=mhs2, dosen=dosen, lain=lain, p1=p1, p2=p2, pen=pen, karya=karya, rub=rub)


async def test_full_cycle(db, world):
    w, k = world, world["karya"]
    await wf.submit(db, k, w["mhs"])
    assert k.status == StatusKarya.SUBMITTED and k.versi == 1

    await wf.request_revision(db, k, w["dosen"], [{"bagian": "A", "isi": "Add differential diagnosis"}])
    assert k.status == StatusKarya.REVISION

    await wf.submit(db, k, w["mhs"])
    assert k.versi == 2
    snaps = (await db.execute(select(KaryaVersi).where(KaryaVersi.karya_id == k.id))).scalars().all()
    assert [s.versi for s in snaps] == [1, 2]

    k1, k2 = w["rub"].kriteria
    p = await wf.grade(db, k, w["dosen"], w["rub"], {k1.id: 4, k2.id: 2})
    assert k.status == StatusKarya.GRADED
    assert float(p.nilai_akhir) == pytest.approx(66.67, abs=0.01)  # (4*1+2*2)/(4*1+4*2)


async def test_student_work_never_touches_real_chart(db, world):
    await wf.submit(db, world["karya"], world["mhs"])
    assert (await db.execute(select(func.count()).select_from(CatatanSOAP))).scalar() == 0


async def test_student_only_sees_assigned_patients(db, world):
    w = world
    assert await wf.pasien_boleh_diakses(db, w["mhs"]) == [w["p1"].id]
    with pytest.raises(wf.WorkflowError):
        await wf.buat_karya(db, w["mhs"], w["p2"].id, w["pen"])
    with pytest.raises(wf.WorkflowError):
        await wf.periksa_akses_pasien(db, w["mhs2"], w["p1"].id)   # student with no placement


async def test_assignment_expires(db, world):
    w = world
    nanti = TODAY + timedelta(days=400)
    assert await wf.pasien_boleh_diakses(db, w["mhs"], hari=nanti) == [w["p1"].id]  # open-ended
    pen2 = w["pen"]
    pen2.selesai = TODAY - timedelta(days=1)                                         # placement ended
    assert await wf.pasien_boleh_diakses(db, w["mhs"]) == []


async def test_only_supervisor_can_assign_patients(db, world):
    w = world
    with pytest.raises(wf.WorkflowError):
        await wf.tugaskan_pasien(db, w["lain"], w["pen"], w["p2"].id, mulai=TODAY)
    with pytest.raises(wf.WorkflowError):
        await wf.tugaskan_pasien(db, w["mhs"], w["pen"], w["p2"].id, mulai=TODAY)


async def test_views_and_denials_are_logged(db, world):
    w = world
    await wf.periksa_akses_pasien(db, w["mhs"], w["p1"].id)
    with pytest.raises(wf.WorkflowError):
        await wf.periksa_akses_pasien(db, w["mhs"], w["p2"].id)
    aksi = [a.aksi for a in (await db.execute(select(AuditLog).where(AuditLog.user_id == w["mhs"].id))).scalars()]
    assert "view" in aksi and "denied" in aksi


async def test_other_teacher_cannot_review(db, world):
    w = world
    await wf.submit(db, w["karya"], w["mhs"])
    with pytest.raises(wf.WorkflowError):
        await wf.request_revision(db, w["karya"], w["lain"], [{"isi": "x"}])


async def test_student_cannot_edit_after_submit_or_grade_own(db, world):
    w = world
    await wf.submit(db, w["karya"], w["mhs"])
    assert not wf.can_edit(w["karya"], w["mhs"])
    with pytest.raises(wf.WorkflowError):
        await wf.submit(db, w["karya"], w["mhs"])
    with pytest.raises(wf.WorkflowError):
        await wf.grade(db, w["karya"], w["mhs"], w["rub"], {})


async def test_grade_requires_all_criteria_and_valid_range(db, world):
    w = world
    await wf.submit(db, w["karya"], w["mhs"])
    k1, k2 = w["rub"].kriteria
    with pytest.raises(wf.WorkflowError):
        await wf.grade(db, w["karya"], w["dosen"], w["rub"], {k1.id: 4})
    with pytest.raises(wf.WorkflowError):
        await wf.grade(db, w["karya"], w["dosen"], w["rub"], {k1.id: 9, k2.id: 1})
    assert w["karya"].status == StatusKarya.SUBMITTED
