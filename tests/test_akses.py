import pytest
import pytest_asyncio
from datetime import date, timedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
from app.models import (
    User, Role, Pasien, CatatanSOAP, Kunjungan, Lokasi, Organisasi, Stase, Penempatan, BagianRekam, AuditLog,
)
from app.services import workflow as wf, akses

TODAY = date.today()
DOC = {"type": "doc", "content": [{"type": "paragraph"}]}


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def w(db):
    mhs = User(username="mhs", password_hash="x", nama_lengkap="Siti", role=Role.STUDENT)
    dosen = User(username="dosen", password_hash="x", nama_lengkap="dr. Ahmad", role=Role.TEACHER)
    lain = User(username="lain", password_hash="x", nama_lengkap="dr. Lain", role=Role.TEACHER)
    admin = User(username="adm", password_hash="x", nama_lengkap="Admin", role=Role.ADMIN)
    farm = User(username="farm", password_hash="x", nama_lengkap="Apt", role=Role.PHARMACIST)
    p1, p2 = Pasien(no_rm="RM-000001", nama_lengkap="Budi"), Pasien(no_rm="RM-000002", nama_lengkap="Sari")
    stase = Stase(nama="Penyakit Dalam")
    db.add_all([mhs, dosen, lain, admin, farm, p1, p2, stase])
    await db.flush()
    pen = Penempatan(mahasiswa_id=mhs.id, pembimbing_id=dosen.id, stase_id=stase.id, mulai=TODAY - timedelta(days=3))
    db.add(pen)
    await db.flush()
    png = await wf.tugaskan_pasien(db, dosen, pen, p1.id, mulai=TODAY - timedelta(days=3))
    db.add(Organisasi(id=1, nama="Fasilitas SIMRZ"))
    await db.flush()
    lokasi = Lokasi(organisasi_id=1, kode="UTAMA", nama="Lokasi Utama")
    db.add(lokasi)
    await db.flush()
    for pasien in (p1, p2):
        kunjungan = Kunjungan(pasien_id=pasien.id, lokasi_id=lokasi.id, status="selesai")
        db.add(kunjungan)
        await db.flush()
        db.add(CatatanSOAP(pasien_id=pasien.id, kunjungan_id=kunjungan.id,
                           dokter_nama="dr. Ahmad", konten_tiptap=DOC))
    await db.flush()
    return dict(mhs=mhs, dosen=dosen, lain=lain, admin=admin, farm=farm, p1=p1, p2=p2, pen=pen, png=png)


async def test_default_deny(db, w):
    assert await akses.bagian_diizinkan(db, w["mhs"], w["p1"].id) == set()
    with pytest.raises(wf.WorkflowError):
        await akses.baca_catatan_asli(db, w["mhs"], w["p1"].id)


async def test_grant_then_read_then_revoke(db, w):
    await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.CATATAN_SOAP, True)
    notes = await akses.baca_catatan_asli(db, w["mhs"], w["p1"].id)
    assert len(notes) == 1 and notes[0].pasien_id == w["p1"].id          # only this patient's notes
    await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.CATATAN_SOAP, False)
    with pytest.raises(wf.WorkflowError):                                 # revoke is immediate
        await akses.baca_catatan_asli(db, w["mhs"], w["p1"].id)


async def test_grant_does_not_leak_to_unassigned_patient(db, w):
    await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.CATATAN_SOAP, True)
    with pytest.raises(wf.WorkflowError):
        await akses.baca_catatan_asli(db, w["mhs"], w["p2"].id)


async def test_only_own_supervisor_or_admin_can_change(db, w):
    for who in (w["lain"], w["mhs"], w["farm"]):
        with pytest.raises(wf.WorkflowError):
            await akses.atur_akses_bagian(db, who, w["png"], BagianRekam.CATATAN_SOAP, True)
    await akses.atur_akses_bagian(db, w["admin"], w["png"], BagianRekam.CATATAN_SOAP, True)


async def test_unavailable_section_rejected(db, w):
    with pytest.raises(wf.WorkflowError):
        await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.LAB, True)


async def test_access_ends_with_assignment_even_if_switch_on(db, w):
    await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.CATATAN_SOAP, True)
    w["png"].selesai = TODAY - timedelta(days=1)
    assert await akses.bagian_diizinkan(db, w["mhs"], w["p1"].id) == set()


async def test_clinical_staff_read_and_others_cannot(db, w):
    assert len(await akses.baca_catatan_asli(db, w["dosen"], w["p2"].id)) == 1
    with pytest.raises(wf.WorkflowError):
        await akses.baca_catatan_asli(db, w["farm"], w["p1"].id)


async def test_grants_reads_and_denials_are_audited(db, w):
    with pytest.raises(wf.WorkflowError):
        await akses.baca_catatan_asli(db, w["mhs"], w["p1"].id)
    await akses.atur_akses_bagian(db, w["dosen"], w["png"], BagianRekam.CATATAN_SOAP, True)
    await akses.baca_catatan_asli(db, w["mhs"], w["p1"].id)
    log_ = (await db.execute(select(AuditLog))).scalars().all()
    pairs = {(a.aksi, a.entitas) for a in log_}
    assert ("denied", "catatan_soap") in pairs and ("grant", "akses:catatan_soap") in pairs
    assert ("view", "catatan_soap") in pairs
