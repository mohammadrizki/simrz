import asyncio
import json
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import auth
from app.database import Base, get_db
from app.main import app
from app.models import AksesBagian, AuditLog, BatchStokObat, CatatanSOAP, Diagnosis, KatalogObat, Kunjungan, Lokasi, MutasiStokObat, Organisasi, Pasien, Penjamin, PermintaanPenunjang, Penempatan, PenempatanDokter, Resep, Role, Stase, StokObat, TandaVital, TelaahResep, TinjauanDuplikat, Triase, UnitLayanan, User
from app.services import workflow as wf

PW = "pw-12345!"
TODAY = date.today()
DOC = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Nyeri dada 2 jam"}]}]}


@pytest.fixture
def env(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path}/t.db"
    engine = create_async_engine(url, poolclass=NullPool)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)
        async with Session() as s:
            h = auth.hash_password(PW)
            users = {u: User(username=u, password_hash=h, nama_lengkap=n, role=r) for u, n, r in [
                ("mhs", "Siti Mahasiswa", Role.STUDENT), ("dosen", "dr. Ahmad", Role.TEACHER),
                ("lain", "dr. Lain", Role.TEACHER), ("loket", "Petugas Loket", Role.REGISTRAR),
                ("admin", "Administrator", Role.ADMIN),
                ("dokter", "dr. Ratna", Role.DOCTOR), ("perawat", "Perawat Sari", Role.NURSE)]}
            p1, p2 = Pasien(no_rm="RM-000001", nama_lengkap="Budi Santoso"), Pasien(no_rm="RM-000002", nama_lengkap="Sari")
            st = Stase(nama="Penyakit Dalam")
            s.add_all([*users.values(), p1, p2, st])
            await s.flush()
            pen = Penempatan(mahasiswa_id=users["mhs"].id, pembimbing_id=users["dosen"].id, stase_id=st.id, mulai=TODAY - timedelta(days=2))
            s.add(pen)
            await s.flush()
            png = await wf.tugaskan_pasien(s, users["dosen"], pen, p1.id, mulai=TODAY - timedelta(days=2))
            s.add(Organisasi(id=1, nama="Fasilitas SIMRZ"))
            await s.flush()
            lokasi = Lokasi(organisasi_id=1, kode="UTAMA", nama="Lokasi Utama")
            penjamin = Penjamin(kode="UMUM", nama="Umum")
            s.add_all([lokasi, penjamin])
            await s.flush()
            unit = UnitLayanan(lokasi_id=lokasi.id, kode="UMUM", nama="Poli Umum")
            s.add(unit)
            await s.flush()
            for pasien in (p1, p2):
                kunjungan = Kunjungan(pasien_id=pasien.id, lokasi_id=lokasi.id, status="selesai")
                s.add(kunjungan)
                await s.flush()
                s.add(CatatanSOAP(pasien_id=pasien.id, kunjungan_id=kunjungan.id,
                                  dokter_nama="dr. Ahmad", konten_tiptap=DOC))
            await s.commit()
            return dict(png=png.id, p1=p1.id, p2=p2.id, lokasi=lokasi.id, unit=unit.id, penjamin=penjamin.id)

    ids = asyncio.run(seed())

    async def override():
        async with Session() as s:
            yield s

    app.dependency_overrides[get_db] = override
    auth._gagal.clear()
    yield dict(Session=Session, **ids)
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def client():
    return TestClient(app, follow_redirects=False)


def login(c, username, password=PW):
    return c.post("/login", data={"username": username, "password": password})


def csrf_of(c, path="/pembimbing/akses"):
    html = c.get(path).text
    return re.search(r'"X-CSRF-Token": "([^"]+)"', html).group(1)


def is_checked(html: str) -> bool:
    """True if the switch <input> carries the `checked` attribute (not just a CSS class)."""
    return bool(re.search(r"<input[^>]*\schecked[\s>]", html))


def db_rows(env, stmt):
    async def run():
        async with env["Session"]() as s:
            return (await s.execute(stmt)).scalars().all()
    return asyncio.run(run())


def test_anonymous_redirected_to_login(env):
    c = client()
    for path in ("/", "/pendaftaran", "/pembimbing/akses", "/mahasiswa", "/rawat-jalan"):
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_ok_wrong_and_lockout(env):
    c = client()
    assert login(c, "mhs", "salah").status_code == 400
    r = login(c, "mhs")
    assert r.status_code == 303 and r.headers["location"] == "/mahasiswa"
    c2 = client()
    assert login(c2, "dosen").headers["location"] == "/"
    c3 = client()
    for _ in range(5):
        login(c3, "loket", "salah")
    assert login(c3, "loket").status_code == 429            # locked even with the right password


def test_student_cannot_touch_real_chart_or_write_to_it(env):
    c = client(); login(c, "mhs")
    token = csrf_of(c, "/mahasiswa")
    assert c.get("/").status_code == 403
    assert c.get("/rawat-jalan").status_code == 403
    assert c.get("/rawat-jalan/tabel").status_code == 403
    assert c.get(f"/pasien/{env['p1']}").status_code == 403
    page = c.get("/mahasiswa").text
    assert 'aria-current="page">Pasien Saya' in page
    assert 'href="/fasilitas"' not in page
    assert 'id="global-patient-search"' not in page
    r = c.post("/simpan-soap", headers={"X-CSRF-Token": token}, data={"pasien_id": env["p1"], "kunjungan_id": 1, "soap_data": "{}"})
    assert r.status_code == 403
    assert db_rows(env, select(CatatanSOAP)).__len__() == 2    # nothing was added


def test_csrf_required_for_mutations(env):
    c = client(); login(c, "dosen")
    r = c.post(f"/pembimbing/akses/{env['png']}/bagian/catatan_soap", data={"diizinkan": "true"})
    assert r.status_code == 403
    assert db_rows(env, select(AksesBagian)) == []


def test_supervisor_switch_controls_student_chart_access(env):
    st = client(); login(st, "mhs")
    # default deny
    assert st.get("/mahasiswa").status_code == 200
    r = st.get(f"/mahasiswa/pasien/{env['p1']}/chart")
    assert r.status_code == 403 and "belum mengizinkan" in r.text

    t = client(); login(t, "dosen")
    page = t.get("/pembimbing/akses")
    assert page.status_code == 200 and "Siti Mahasiswa" in page.text and "RM-000001" in page.text
    token = csrf_of(t)
    on = t.post(f"/pembimbing/akses/{env['png']}/bagian/catatan_soap", headers={"X-CSRF-Token": token}, data={"diizinkan": "true"})
    assert on.status_code == 200 and is_checked(on.text)

    ok = st.get(f"/mahasiswa/pasien/{env['p1']}/chart")
    assert ok.status_code == 200 and "Nyeri dada 2 jam" in ok.text and "baca-saja" in ok.text
    assert st.get(f"/mahasiswa/pasien/{env['p2']}/chart").status_code == 403    # unassigned patient

    off = t.post(f"/pembimbing/akses/{env['png']}/semua", headers={"X-CSRF-Token": token}, data={"diizinkan": "false"})
    assert off.status_code == 200 and not is_checked(off.text)
    assert st.get(f"/mahasiswa/pasien/{env['p1']}/chart").status_code == 403    # revoked immediately

    actions = {(a.aksi, a.entitas) for a in db_rows(env, select(AuditLog))}
    assert {("grant", "akses:catatan_soap"), ("revoke", "akses:catatan_soap"), ("view", "catatan_soap"), ("denied", "catatan_soap")} <= actions


def test_other_supervisor_cannot_change_access(env):
    c = client(); login(c, "lain")
    assert "Siti Mahasiswa" not in c.get("/pembimbing/akses").text          # not their student
    token = csrf_of(c)
    r = c.post(f"/pembimbing/akses/{env['png']}/bagian/catatan_soap", headers={"X-CSRF-Token": token}, data={"diizinkan": "true"})
    assert "Hanya pembimbing" in r.text
    assert db_rows(env, select(AksesBagian)) == []


def test_student_cannot_open_supervisor_screens(env):
    c = client(); login(c, "mhs"); token = csrf_of(c, "/mahasiswa")
    assert c.get("/pembimbing/akses").status_code == 403
    r = c.post(f"/pembimbing/akses/{env['png']}/bagian/catatan_soap", headers={"X-CSRF-Token": token}, data={"diizinkan": "true"})
    assert r.status_code == 403


def test_assign_patient_by_rm_number(env):
    c = client(); login(c, "dosen"); token = csrf_of(c)
    pen = db_rows(env, select(Penempatan))[0].id
    r = c.post("/pembimbing/penugasan", data={"csrf_token": token, "penempatan_id": pen, "no_rm": "rm-000002", "selesai": ""})
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert "RM-000002" in c.get("/pembimbing/akses").text
    dup = c.post("/pembimbing/penugasan", data={"csrf_token": token, "penempatan_id": pen, "no_rm": "RM-000002"})
    assert "galat=" in dup.headers["location"]


DATA_SOSIAL = {
    "agama": "Islam", "pekerjaan": "Pelajar", "pendidikan": "SMA", "status_perkawinan": "Belum kawin",
}


def test_rawat_jalan_from_registration_through_discharge(env):
    loket = client()
    assert login(loket, "loket").headers["location"] == "/rawat-jalan"
    token = csrf_of(loket, "/pendaftaran")
    daftar = loket.post("/pendaftaran", data={"csrf_token": token, "nama_lengkap": "Pasien Baru", "nik": "9876543210123456", **DATA_SOSIAL})
    assert daftar.status_code == 303
    assert "RM-000003" in loket.get(daftar.headers["location"]).text
    data = {"csrf_token": token, "no_rm": "RM-000003", "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}
    assert loket.post("/rawat-jalan", data=data).status_code == 303
    visits = select(Kunjungan).where(Kunjungan.status == "terdaftar")
    visit, = db_rows(env, visits)
    assert (visit.lokasi_id, visit.unit_layanan_id, visit.penjamin_id) == (env["lokasi"], env["unit"], env["penjamin"])
    assert (visit.poli, visit.penjamin) == ("Poli Umum", "Umum")
    assert "Pasien Baru" in loket.get("/rawat-jalan").text
    assert loket.get(f"/?kunjungan_id={visit.id}").status_code == 403

    c = client()
    login(c, "dosen")
    token = csrf_of(c)
    path = f"/pasien/{visit.pasien_id}?kunjungan_id={visit.id}"
    assert c.get(f"/?kunjungan_id={visit.id}&pasien_id={env['p1']}").status_code == 404
    assert c.get(f"/pasien/{env['p1']}?kunjungan_id={visit.id}").status_code == 404
    assert f'href="{path}"' in c.get("/rawat-jalan").text
    registered = c.get(path)
    assert "tiptap-soap-editor" in registered.text
    assert "Mulai pemeriksaan" in registered.text
    assert "Selesaikan kunjungan" not in registered.text
    assert "Kunjungan didaftarkan" in registered.text and "CPPT pertama dicatat" not in registered.text
    table = c.get(f"/rawat-jalan/tabel?lokasi_id={env['lokasi']}")
    assert table.status_code == 200 and table.headers["cache-control"] == "no-store"
    assert "Menunggu pemeriksaan" in table.text and "di tahap ini" in table.text and "Total" in table.text
    assert "Progres pelayanan" in table.text and "Penanggung jawab" in table.text and "Hambatan" in table.text
    assert f'aria-controls="antrean-detail-{visit.id}"' in table.text
    assert f'action="/rawat-jalan/{visit.id}/mulai-periksa"' in table.text
    assert c.get("/rawat-jalan/tabel?lokasi_id=999").status_code == 404
    mulai = f"/rawat-jalan/{visit.id}/mulai-periksa"
    assert loket.post(mulai, data={"csrf_token": csrf_of(loket, path)}).status_code == 403
    assert c.post(mulai).status_code == 403
    started = c.post(mulai, data={"csrf_token": token})
    assert started.status_code == 303 and started.headers["location"] == path
    assert c.post(mulai, data={"csrf_token": token}).status_code == 409
    in_progress = c.get(path).text
    assert "Pemeriksaan dimulai" in in_progress and "Catat CPPT sebelum menyelesaikan kunjungan" in in_progress
    assert "Selesaikan kunjungan" not in in_progress
    pending = c.get("/rawat-jalan/tabel").text
    assert "CPPT belum tersimpan" in pending and f'href="{path}#cppt"' in pending
    assert f'action="/rawat-jalan/{visit.id}/selesai"' not in pending
    assert c.post(f"/rawat-jalan/{visit.id}/selesai", data={"csrf_token": token}).status_code == 409
    form = {"csrf_token": token, "pasien_id": visit.pasien_id,
            "kunjungan_id": visit.id, "soap_data": json.dumps(DOC)}
    assert c.post("/simpan-soap", data={**form, "pasien_id": env["p1"]}).status_code == 409
    assert c.post("/simpan-soap", data={**form, "soap_data": '{"type":"doc","content":null}'}).status_code == 422
    saved = c.post("/simpan-soap", data=form)
    assert saved.status_code == 303 and saved.headers["location"] == f"{path}#cppt"
    note, = db_rows(env, select(CatatanSOAP).where(CatatanSOAP.kunjungan_id == visit.id))
    assert note.dokter_nama == "dr. Ahmad"
    checked_table = c.get("/rawat-jalan/tabel").text
    assert f'action="/rawat-jalan/{visit.id}/selesai"' in checked_table and "CPPT belum tersimpan" not in checked_table
    assert f'action="/rawat-jalan/{visit.id}/selesai"' not in loket.get("/rawat-jalan/tabel").text
    assert "CPPT pertama dicatat" in c.get(path).text
    checked = c.get(path).text
    assert "Selesaikan kunjungan" in checked and 'name="kembali" value="pasien"' in checked
    assert "Selesaikan kunjungan" not in loket.get(path).text
    done = c.post(f"/rawat-jalan/{visit.id}/selesai", data={"csrf_token": token, "kembali": "pasien"})
    assert done.status_code == 303 and done.headers["location"] == path
    assert "Pasien Baru" not in c.get("/rawat-jalan").text
    page = c.get(path).text
    assert "Nyeri dada 2 jam" in page and "tiptap-soap-editor" not in page
    assert "Selesaikan kunjungan" not in page
    assert page.index("Kunjungan didaftarkan") < page.index("Pemeriksaan dimulai")
    assert page.index("Pemeriksaan dimulai") < page.index("CPPT pertama dicatat") < page.index("Kunjungan diselesaikan")
    start_events = db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "kunjungan", AuditLog.entitas_id == visit.id, AuditLog.aksi == "start_exam",
    ))
    assert len(start_events) == 1
    assert "Nyeri dada 2 jam" not in loket.get(path).text
    assert c.post("/simpan-soap", data=form).status_code == 409


def test_registrar_can_cancel_unexamined_visit(env):
    c = client()
    login(c, "loket")
    token = csrf_of(c, "/pendaftaran")
    data = {"no_rm": "RM-000001", "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}
    assert c.post("/rawat-jalan", data=data).status_code == 403
    assert c.post("/rawat-jalan", data={**data, "csrf_token": token}).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    path = f"/rawat-jalan/{visit.id}/batal"
    workspace = f"/pasien/{env['p1']}?kunjungan_id={visit.id}"
    assert "Batalkan kunjungan" in c.get(workspace).text
    cancelled = c.post(path, data={"csrf_token": token, "kembali": "pasien"})
    assert cancelled.status_code == 303 and cancelled.headers["location"] == workspace
    assert "Kunjungan dibatalkan" in c.get(workspace).text
    assert c.post(path, data={"csrf_token": token}).status_code == 409
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert visit.status == "batal" and visit.keluar_at is not None


def test_registrar_limited_to_registration(env):
    c = client(); login(c, "loket")
    page = c.get("/pendaftaran")
    assert page.status_code == 200
    assert 'aria-current="page">Pendaftaran' in page.text
    assert 'href="/fasilitas"' not in page.text
    search = c.get("/api/cari-pasien", params={"q": "Budi"})
    path = f"/pasien/{env['p1']}"
    assert f'href="{path}"' in search.text
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.pasien_id == env["p1"]))
    workspace = c.get(f"{path}?kunjungan_id={visit.id}").text
    assert 'href="/rawat-jalan?no_rm=RM-000001"' in workspace
    assert "Riwayat kunjungan" in workspace and "Nyeri dada 2 jam" not in workspace
    assert "tiptap-soap-editor" not in workspace
    assert c.get("/").status_code == 403


def test_logout_ends_session(env):
    c = client(); login(c, "dosen"); token = csrf_of(c)
    assert c.post("/logout").status_code == 403                # CSRF enforced
    assert c.post("/logout", headers={"X-CSRF-Token": token}).status_code == 303
    assert c.get("/").status_code == 303


def test_admin_configures_masters_and_loket_filters_visits_by_location(env):
    c = client()
    login(c, "admin")
    token = csrf_of(c, "/fasilitas")
    assert c.post("/fasilitas/organisasi", data={"csrf_token": token, "nama": "Puskesmas Mawar"}).status_code == 303
    assert c.post("/fasilitas/lokasi", data={"kode": "pustu", "nama": "Pustu Desa A"}).status_code == 403
    assert c.post("/fasilitas/lokasi", data={"csrf_token": token, "kode": "spasi", "nama": "  "}).status_code == 422
    data = {"csrf_token": token, "kode": "pustu", "nama": "Pustu Desa A"}
    assert c.post("/fasilitas/lokasi", data=data).status_code == 303
    assert c.post("/fasilitas/lokasi", data={**data, "kode": "PUSTU"}).status_code == 409
    pustu, = db_rows(env, select(Lokasi).where(Lokasi.kode == "PUSTU"))

    data = {"csrf_token": token, "lokasi_id": pustu.id, "kode": "UMUM", "nama": "Poli Umum Pustu"}
    assert c.post("/fasilitas/unit", data={**data, "lokasi_id": 999}).status_code == 404
    assert c.post("/fasilitas/unit", data=data).status_code == 303
    unit, = db_rows(env, select(UnitLayanan).where(UnitLayanan.lokasi_id == pustu.id))
    assert c.post("/fasilitas/penjamin", data={"csrf_token": token, "kode": "asuransi", "nama": "Asuransi"}).status_code == 303
    penjamin, = db_rows(env, select(Penjamin).where(Penjamin.kode == "ASURANSI"))
    page = c.get("/fasilitas").text
    assert "Puskesmas Mawar" in page and "Poli Umum Pustu" in page and "Asuransi" in page

    loket = client()
    login(loket, "loket")
    assert loket.get("/fasilitas").status_code == 403
    token = csrf_of(loket, "/rawat-jalan")
    data = {"csrf_token": token, "no_rm": "RM-000001", "unit_layanan_id": unit.id, "penjamin_id": penjamin.id}
    assert loket.post("/rawat-jalan", data={**data, "unit_layanan_id": 999}).status_code == 422
    assert loket.post("/rawat-jalan", data={**data, "penjamin_id": 999}).status_code == 422
    assert loket.post("/rawat-jalan", data=data).status_code == 303
    assert "Budi Santoso" in loket.get(f"/rawat-jalan?lokasi_id={pustu.id}").text
    assert "Budi Santoso" not in loket.get(f"/rawat-jalan?lokasi_id={env['lokasi']}").text


def test_dpjp_requires_active_unit_assignment_and_remains_in_history(env):
    dokter, = db_rows(env, select(User).where(User.role == Role.DOCTOR))
    dosen, = db_rows(env, select(User).where(User.username == "dosen"))
    loket, = db_rows(env, select(User).where(User.role == Role.REGISTRAR))
    admin = client()
    login(admin, "admin")
    token = csrf_of(admin, "/fasilitas")
    form = {"csrf_token": token, "unit_layanan_id": env["unit"], "dokter_id": dokter.id}
    path = "/fasilitas/penempatan-dokter"
    assert admin.post(path, data={**form, "dokter_id": loket.id}).status_code == 422
    assert admin.post(path, data=form).status_code == 303
    assert admin.post(path, data=form).status_code == 409
    penempatan, = db_rows(env, select(PenempatanDokter))

    registrar = client()
    login(registrar, "loket")
    daftar = "/rawat-jalan"
    token_loket = csrf_of(registrar, daftar)
    visit = {"csrf_token": token_loket, "no_rm": "RM-000001", "unit_layanan_id": env["unit"],
             "penjamin_id": env["penjamin"], "dokter_id": dokter.id}
    assert registrar.post(path, data={**form, "csrf_token": token_loket}).status_code == 403
    assert "dr. Ratna" in registrar.get(daftar).text
    assert registrar.post(daftar, data={**visit, "dokter_id": dosen.id}).status_code == 422
    assert registrar.post(daftar, data=visit).status_code == 303
    baru, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    assert baru.dokter_id == dokter.id

    status = f"{path}/{penempatan.id}"
    assert admin.post(status, data={"csrf_token": token, "aktif": "false"}).status_code == 303
    assert registrar.post(daftar, data=visit).status_code == 422
    assert "DPJP dr. Ratna" in registrar.get(daftar).text
    assert registrar.post(daftar, data={**visit, "dokter_id": ""}).status_code == 303
    assert admin.post(status, data={"csrf_token": token, "aktif": "true"}).status_code == 303

    clinical = client()
    assert login(clinical, "dokter").headers["location"] == "/"
    assert clinical.get("/pembimbing/akses").status_code == 403
    page = clinical.get(f"/?kunjungan_id={baru.id}")
    assert page.status_code == 200 and "dr. Ratna" in page.text
    assert "2 kunjungan aktif" in clinical.get(f"/pasien/{env['p1']}").text
    actions = {a.aksi for a in db_rows(env, select(AuditLog).where(AuditLog.entitas == "penempatan_dokter"))}
    assert actions == {"create", "deactivate", "activate"}


def test_structured_exam_is_scoped_to_an_active_visit_and_clinical_roles(env):
    registrar = client()
    login(registrar, "loket")
    form = {"csrf_token": csrf_of(registrar, "/rawat-jalan"), "no_rm": "RM-000001",
            "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}
    assert registrar.post("/rawat-jalan", data=form).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    history, = db_rows(env, select(Kunjungan).where(Kunjungan.pasien_id == env["p1"], Kunjungan.status == "selesai"))
    path = f"/pasien/{env['p1']}?kunjungan_id={visit.id}"
    action = f"/pasien/{env['p1']}/kunjungan/{visit.id}"
    assert registrar.post(f"{action}/tanda-vital", data={**form, "nadi": "83"}).status_code == 403

    nurse = client()
    login(nurse, "perawat")
    token = csrf_of(nurse, path)
    readings = {"csrf_token": token, "sistolik": "120", "diastolik": "80", "suhu": "36.7",
                "nadi": "83", "respirasi": "", "saturasi": "99", "berat": ""}
    assert nurse.post(f"{action}/tanda-vital", data={"csrf_token": token}).status_code == 422
    assert nurse.post(f"{action}/tanda-vital", data={**readings, "diastolik": ""}).status_code == 422
    assert nurse.post(f"{action}/tanda-vital", data={**readings, "saturasi": "101"}).status_code == 422
    assert nurse.post(f"{action}/tanda-vital", data={**readings, "suhu": "36.77"}).status_code == 422
    mismatch = f"/pasien/{env['p2']}/kunjungan/{visit.id}/tanda-vital"
    assert nurse.post(mismatch, data=readings).status_code == 409
    assert nurse.post(f"{action}/tanda-vital", data=readings).headers["location"] == f"{path}#tanda-vital"
    measurement, = db_rows(env, select(TandaVital))
    assert measurement.kunjungan_id == visit.id and str(measurement.suhu) == "36.7"
    pending, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert pending.status == "terdaftar"

    code = {"versi_icd": "10", "kode_icd": "z00.0", "keterangan": "Diagnosis uji", "utama": "true"}
    assert nurse.post(f"{action}/diagnosis", data={**code, "csrf_token": token}).status_code == 403
    doctor = client()
    login(doctor, "dokter")
    code["csrf_token"] = csrf_of(doctor, path)
    assert doctor.post(f"{action}/diagnosis", data={**code, "versi_icd": "9"}).status_code == 422
    assert doctor.post(f"{action}/diagnosis", data=code).headers["location"] == f"{path}#diagnosis"
    assert doctor.post(f"{action}/diagnosis", data=code).status_code == 409
    assert doctor.post(f"{action}/diagnosis", data={**code, "utama": "false", "keterangan": "Tambahan uji"}).status_code == 303
    assert {d.kode_icd for d in db_rows(env, select(Diagnosis))} == {"Z00.0"}

    page = doctor.get(path).text
    assert "120/80" in page and "Diagnosis uji" in page
    assert 'data-tanda-vital="TD 120/80 mmHg; Nadi 83 kali/menit; Suhu 36.7 °C; SpO₂ 99 %"' in page
    assert 'data-mode="replace"' not in page
    assert page.index('id="tanda-vital"') < page.index('id="cppt"') < page.index('id="diagnosis"')
    nav = page.split('aria-label="Bagian kunjungan"', 1)[1].split("</nav>", 1)[0]
    assert nav.index('href="#tanda-vital"') < nav.index('href="#cppt"') < nav.index('href="#diagnosis"')
    assert "120/80" not in registrar.get(path).text and "Diagnosis uji" not in registrar.get(path).text
    assert "Diagnosis uji" not in doctor.get(f"/pasien/{env['p1']}?kunjungan_id={history.id}").text
    assert doctor.post("/simpan-soap", data={"csrf_token": code["csrf_token"], "pasien_id": visit.pasien_id,
                                          "kunjungan_id": visit.id, "soap_data": json.dumps(DOC)}).status_code == 303
    assert doctor.post(f"/rawat-jalan/{visit.id}/selesai", data={"csrf_token": code["csrf_token"]}).status_code == 303
    assert doctor.post(f"{action}/diagnosis", data=code).status_code == 409
    assert nurse.post(f"{action}/tanda-vital", data=readings).status_code == 409
    closed = doctor.get(path).text
    assert "120/80" in closed and "Diagnosis uji" in closed
    assert "Catat tanda vital" not in closed and "Catat diagnosis" not in closed
    assert "data-tanda-vital" not in closed


def test_student_can_read_only_granted_structured_sections_for_assigned_patient(env):
    async def seed():
        async with env["Session"]() as db:
            doctor_id = await db.scalar(select(User.id).where(User.username == "dosen"))
            for pasien_id, nadi, diagnosis in (
                (env["p1"], 83, "Diagnosis untuk pasien ditugaskan"),
                (env["p2"], 97, "Diagnosis pasien lain"),
            ):
                visit_id = await db.scalar(select(Kunjungan.id).where(Kunjungan.pasien_id == pasien_id))
                db.add_all([
                    TandaVital(kunjungan_id=visit_id, dicatat_oleh_id=doctor_id, nadi=nadi),
                    Diagnosis(kunjungan_id=visit_id, dicatat_oleh_id=doctor_id,
                              kode_icd="Z00.0", versi_icd="10", keterangan=diagnosis),
                ])
            await db.commit()

    asyncio.run(seed())
    student = client()
    login(student, "mhs")
    path = f"/mahasiswa/pasien/{env['p1']}/chart"
    assert student.get(f"{path}?bagian=tanda_vital").status_code == 403
    assert student.get("/mahasiswa/pasien/999/chart").status_code == 403
    teacher = client()
    login(teacher, "dosen")
    token = csrf_of(teacher)
    grants = f"/pembimbing/akses/{env['png']}/bagian"
    allow = {"csrf_token": token, "diizinkan": "true"}
    assert teacher.post(f"{grants}/tanda_vital", data=allow).status_code == 200

    assert f'href="{path}"' in student.get("/mahasiswa").text
    vitals = student.get(path)
    assert vitals.status_code == 200 and vitals.headers["cache-control"] == "no-store"
    assert ">83<" in vitals.text and ">97<" not in vitals.text
    assert "Catat tanda vital" not in vitals.text
    assert "?bagian=diagnosis" not in vitals.text and "?bagian=catatan_soap" not in vitals.text
    assert student.get(f"{path}?bagian=catatan_soap").status_code == 403
    assert student.get(f"/mahasiswa/pasien/{env['p2']}/chart?bagian=tanda_vital").status_code == 403

    assert teacher.post(f"{grants}/diagnosis", data=allow).status_code == 200
    response = student.get(f"{path}?bagian=diagnosis")
    assert response.status_code == 200 and "Diagnosis untuk pasien ditugaskan" in response.text
    assert "Diagnosis pasien lain" not in response.text and ">83<" not in response.text
    assert "?bagian=tanda_vital" in response.text and "?bagian=catatan_soap" not in response.text
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.pasien_id == env["p1"]))
    denied_write = student.post(f"/pasien/{env['p1']}/kunjungan/{visit.id}/tanda-vital",
                                data={"csrf_token": csrf_of(student, "/mahasiswa"), "nadi": 84})
    assert denied_write.status_code == 403

    assert teacher.post(f"{grants}/tanda_vital", data={**allow, "diizinkan": "false"}).status_code == 200
    assert student.get(f"{path}?bagian=tanda_vital").status_code == 403
    assert student.get(f"{path}?bagian=diagnosis").status_code == 200
    actions = {(a.aksi, a.entitas) for a in db_rows(env, select(AuditLog))}
    assert {("view", "tanda_vital"), ("view", "diagnosis"), ("denied", "tanda_vital"),
            ("grant", "akses:diagnosis"), ("revoke", "akses:tanda_vital")} <= actions


def test_exam_corrections_keep_history_and_student_view_uses_current_version(env):
    loket = client()
    login(loket, "loket")
    form = {"csrf_token": csrf_of(loket, "/rawat-jalan"), "no_rm": "RM-000001",
            "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}
    assert loket.post("/rawat-jalan", data=form).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    pasien = f"/pasien/{env['p1']}"
    history = f"{pasien}?kunjungan_id={visit.id}"
    write = f"{pasien}/kunjungan/{visit.id}"
    clinician = client()
    login(clinician, "dosen")
    token = csrf_of(clinician, history)
    vital = {"csrf_token": token, "nadi": 83}
    assert clinician.post(f"{write}/tanda-vital", data=vital).status_code == 303
    asal, = db_rows(env, select(TandaVital))
    correction = {**vital, "nadi": 85, "koreksi_id": asal.id}
    assert clinician.post(f"{write}/tanda-vital", data=correction).status_code == 422
    assert clinician.post(f"{write}/tanda-vital", data={**correction, "alasan_koreksi": "   "}).status_code == 422
    edit = clinician.get(f"{history}&koreksi_vital={asal.id}").text
    assert 'value="83"' in edit and "Alasan koreksi" in edit
    assert loket.get(f"{history}&koreksi_vital={asal.id}").status_code == 403
    assert clinician.post(f"{write}/tanda-vital", data={**correction, "alasan_koreksi": "Salah ketik uji"}).status_code == 303
    assert clinician.post(f"{write}/tanda-vital", data={**correction, "alasan_koreksi": "Duplikat uji"}).status_code == 409
    before, after = db_rows(env, select(TandaVital).order_by(TandaVital.id))
    assert before.nadi == 83 and before.digantikan_at
    assert after.nadi == 85 and after.mengoreksi_id == before.id
    assert before.kunjungan_id == after.kunjungan_id == visit.id

    code = {"csrf_token": token, "kode_icd": "Z00.0", "versi_icd": "10",
            "keterangan": "Diagnosis awal uji", "utama": "true"}
    assert clinician.post(f"{write}/diagnosis", data=code).status_code == 303
    assert clinician.post(f"{write}/diagnosis", data={**code, "utama": "false"}).status_code == 303
    primary, secondary = db_rows(env, select(Diagnosis).order_by(Diagnosis.id))
    edit = clinician.get(f"{history}&koreksi_diagnosis={primary.id}").text
    assert 'value="Z00.0"' in edit
    conflict = {**code, "koreksi_id": secondary.id, "alasan_koreksi": "Konflik diagnosis utama"}
    assert clinician.post(f"{write}/diagnosis", data=conflict).status_code == 409
    assert db_rows(env, select(Diagnosis).where(Diagnosis.id == secondary.id))[0].digantikan_at is None
    replacement = {**code, "koreksi_id": primary.id, "alasan_koreksi": "Alasan diagnosis uji",
                   "keterangan": "Diagnosis pengganti uji"}
    assert clinician.post(f"{write}/diagnosis", data=replacement).status_code == 303
    current_primary, = db_rows(env, select(Diagnosis).where(Diagnosis.utama, Diagnosis.digantikan_at.is_(None)))
    assert current_primary.mengoreksi_id == primary.id
    chart = clinician.get(history).text
    assert "Digantikan" in chart and "Salah ketik uji" in chart and "Alasan diagnosis uji" in chart
    assert 'data-tanda-vital="Nadi 85 kali/menit"' in chart
    assert 'data-tanda-vital="Nadi 83 kali/menit"' not in chart

    grant = f"/pembimbing/akses/{env['png']}/bagian"
    for bagian in ("tanda_vital", "diagnosis"):
        assert clinician.post(f"{grant}/{bagian}", data={"csrf_token": token, "diizinkan": "true"}).status_code == 200
    student = client()
    login(student, "mhs")
    student_chart = f"/mahasiswa{pasien}/chart"
    vital_student = student.get(f"{student_chart}?bagian=tanda_vital").text
    assert ">85<" in vital_student and ">83<" not in vital_student and "Salah ketik uji" not in vital_student
    diagnosis_student = student.get(f"{student_chart}?bagian=diagnosis").text
    assert "Diagnosis pengganti uji" in diagnosis_student and "Alasan diagnosis uji" not in diagnosis_student

    assert {(a.entitas, a.entitas_id) for a in db_rows(env, select(AuditLog).where(AuditLog.aksi == "correct"))} == {
        ("tanda_vital", asal.id), ("diagnosis", primary.id),
    }


    soap = {"csrf_token": token, "pasien_id": env["p1"], "kunjungan_id": visit.id, "soap_data": json.dumps(DOC)}
    assert clinician.post("/simpan-soap", data=soap).status_code == 303
    assert clinician.post(f"/rawat-jalan/{visit.id}/selesai", data={"csrf_token": token}).status_code == 303
    closed, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert closed.status == "selesai" and closed.keluar_at is not None
    assert clinician.post("/simpan-soap", data=soap).status_code == 409
    assert clinician.post(f"{write}/tanda-vital", data=vital).status_code == 409
    assert clinician.post(f"{write}/diagnosis", data=code).status_code == 409

    amendment = {**vital, "nadi": 86, "koreksi_id": after.id, "alasan_koreksi": "Verifikasi setelah selesai"}
    edit = clinician.get(f"{history}&koreksi_vital={after.id}")
    assert edit.status_code == 200 and "Amendemen kunjungan selesai" in edit.text
    assert clinician.post(f"{write}/tanda-vital", data=amendment).status_code == 303
    assert clinician.post(f"{write}/tanda-vital", data=amendment).status_code == 409

    diagnosis_amendment = {**replacement, "koreksi_id": current_primary.id}
    assert clinician.post(f"{write}/diagnosis", data=diagnosis_amendment).status_code == 303
    updated, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert (updated.status, updated.keluar_at) == (closed.status, closed.keluar_at)
    assert {(a.entitas, a.entitas_id) for a in db_rows(env, select(AuditLog).where(AuditLog.aksi == "amend"))} == {
        ("tanda_vital", after.id), ("diagnosis", current_primary.id),
    }


def test_registrar_can_assign_and_change_dpjp_on_active_visit(env):
    admin = client()
    login(admin, "admin")
    admin_token = csrf_of(admin, "/fasilitas")
    dokter, = db_rows(env, select(User).where(User.username == "dokter"))
    dosen, = db_rows(env, select(User).where(User.username == "dosen"))
    lain, = db_rows(env, select(User).where(User.username == "lain"))
    for kandidat in (dokter, dosen):
        assert admin.post("/fasilitas/penempatan-dokter", data={
            "csrf_token": admin_token, "unit_layanan_id": env["unit"], "dokter_id": kandidat.id,
        }).status_code == 303

    loket = client()
    login(loket, "loket")
    token = csrf_of(loket, "/rawat-jalan")
    assert loket.post("/rawat-jalan", data={
        "csrf_token": token, "no_rm": "RM-000001", "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"],
    }).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    path = f"/pasien/{visit.pasien_id}?kunjungan_id={visit.id}"
    action = f"/rawat-jalan/{visit.id}/dpjp"
    page = loket.get(path).text
    assert "Tetapkan DPJP" in page and dokter.nama_lengkap in page and dosen.nama_lengkap in page
    assert lain.nama_lengkap not in page
    form = {"csrf_token": token, "dokter_id": dokter.id, "dokter_sebelumnya_id": ""}
    assert loket.post(action, data={**form, "dokter_id": lain.id}).status_code == 422
    assert loket.post(action, data={"dokter_id": dokter.id}).status_code == 403
    assert loket.post(action, data=form).headers["location"] == path
    assert "Ganti DPJP" in loket.get(path).text
    assert loket.post(action, data=form).status_code == 303  # idempotent retry
    assert loket.post(action, data={**form, "dokter_id": dosen.id}).status_code == 409

    clinician = client()
    login(clinician, "dosen")
    clinical_token = csrf_of(clinician, path)
    change = {**form, "dokter_id": dosen.id, "dokter_sebelumnya_id": dokter.id}
    assert clinician.post(action, data={**change, "csrf_token": clinical_token}).status_code == 403
    assert loket.post(action, data=change).status_code == 303
    assert f"DPJP {dosen.nama_lengkap}" in loket.get("/rawat-jalan").text
    assert clinician.post("/simpan-soap", data={
        "csrf_token": clinical_token, "pasien_id": visit.pasien_id,
        "kunjungan_id": visit.id, "soap_data": json.dumps(DOC),
    }).status_code == 303
    assert clinician.post(f"/rawat-jalan/{visit.id}/selesai", data={"csrf_token": clinical_token}).status_code == 303
    assert "Ganti DPJP" not in loket.get(path).text
    assert loket.post(action, data={**form, "dokter_sebelumnya_id": dosen.id}).status_code == 409

    events = db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "kunjungan", AuditLog.entitas_id == visit.id,
        AuditLog.aksi.in_(("assign_dpjp", "change_dpjp")),
    ).order_by(AuditLog.id))
    assert [event.aksi for event in events] == ["assign_dpjp", "change_dpjp"]


def test_pasien_baru_tray_reuses_registration_and_returns_rm(env):
    loket = client()
    login(loket, "loket")
    page = loket.get("/rawat-jalan").text
    assert "<title>Antrean Pasien" in page and ">Antrean Pasien</h1>" in page
    nav = page.split('class="workspace-sidebar"', 1)[1].split("</aside>", 1)[0]
    assert nav.index('href="/rawat-jalan"') < nav.index('href="/pendaftaran"')
    assert "Nomor RM/Nama Pasien" in page and 'id="tray-cari-pasien"' in page
    assert '<input type="search" id="cari-pasien-antrean"' in page
    assert 'hx-target="#pilihan-pasien"' in page
    assert '<aside id="tray-cari-pasien" class="patient-search-tray" aria-labelledby="judul-cari-pasien" hidden>' in page
    assert 'id="tray-pasien-baru"' in page and 'id="antrean-no-rm"' in page
    token = csrf_of(loket, "/rawat-jalan")
    headers = {"Accept": "application/json"}
    form = {"csrf_token": token, "nama_lengkap": "  Pasien Tray  ", "nik": "1234567890123456", **DATA_SOSIAL}
    assert loket.post("/pendaftaran", data={**form, "nama_lengkap": " "}, headers=headers).status_code == 422
    assert loket.post("/pendaftaran", data={**form, "nik": "123"}, headers=headers).status_code == 422
    assert loket.post("/pendaftaran", data={**form, "csrf_token": ""}, headers=headers).status_code == 403
    result = loket.post("/pendaftaran", data=form, headers=headers)
    assert result.status_code == 201
    assert result.json() == {"no_rm": "RM-000003", "nama_lengkap": "Pasien Tray"}
    duplicate = loket.post("/pendaftaran", data=form, headers=headers)
    assert duplicate.status_code == 409 and "NIK sudah terdaftar" in duplicate.json()["detail"]
    assert len(db_rows(env, select(Pasien))) == 3
    assert not db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))

    clinician = client()
    login(clinician, "dosen")
    assert 'id="tray-pasien-baru"' not in clinician.get("/rawat-jalan").text
    form["csrf_token"] = csrf_of(clinician, "/rawat-jalan")
    assert clinician.post("/pendaftaran", data=form, headers=headers).status_code == 403


def test_antrean_tray_searches_patient_master_by_number_and_name(env):
    c = client()
    login(c, "loket")
    history_patient = env["p1"]
    url = "/api/cari-pasien"
    for term in ("budi", "rm-000001", "000001"):
        response = c.get(url, params={"q": term, "tampilan": "pilih"})
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert 'data-pilih-rm="RM-000001"' in response.text
        assert 'data-pilih-nama="Budi Santoso"' in response.text
        assert f'href="/pasien/{history_patient}"' not in response.text
    assert "Pasien tidak ditemukan" in c.get(url, params={"q": "%", "tampilan": "pilih"}).text
    prefilled = c.get("/rawat-jalan?no_rm=RM-000001").text
    assert 'name="no_rm" value="RM-000001"' in prefilled and "RM-000001 · Budi Santoso" in prefilled
    clinician = client()
    login(clinician, "dosen")
    assert clinician.get(url, params={"q": "Budi", "tampilan": "pilih"}).status_code == 403


def test_inline_visit_registration_returns_a_link_and_is_idempotent(env):
    loket = client()
    login(loket, "loket")
    token = csrf_of(loket, "/rawat-jalan")
    headers = {"Accept": "application/json"}
    form = {"csrf_token": token, "no_rm": "RM-000001", "unit_layanan_id": env["unit"],
            "penjamin_id": env["penjamin"], "id_permintaan": "9567e5f8-2b4c-49fb-a55d-b132d950d859"}
    created = loket.post("/rawat-jalan", data=form, headers=headers)
    assert created.status_code == 201
    result = created.json()
    assert result["url"] == f"/pasien/{env['p1']}?kunjungan_id={result['kunjungan_id']}"
    repeated = loket.post("/rawat-jalan", data=form, headers=headers)
    assert repeated.status_code == 200 and repeated.json() == result
    conflict = loket.post("/rawat-jalan", data={**form, "no_rm": "RM-000002"}, headers=headers)
    assert conflict.status_code == 409
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    assert visit.id == result["kunjungan_id"] and visit.no_kunjungan == form["id_permintaan"]
    table = loket.get("/rawat-jalan/tabel")
    assert f'id="antrean-kunjungan-{visit.id}"' in table.text
    assert len(db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "kunjungan", AuditLog.entitas_id == visit.id, AuditLog.aksi == "create",
    ))) == 1


def test_queue_transitions_support_inline_htmx_without_changing_guards(env):
    loket = client()
    login(loket, "loket")
    token_loket = csrf_of(loket, "/rawat-jalan")
    registered = {"csrf_token": token_loket, "no_rm": "RM-000001", "unit_layanan_id": env["unit"],
                  "penjamin_id": env["penjamin"]}
    assert loket.post("/rawat-jalan", data=registered).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    headers = {"HX-Request": "true", "HX-Target": "tabel-antrean"}
    path = f"/rawat-jalan/{visit.id}"
    assert loket.post(f"{path}/mulai-periksa", data={"csrf_token": token_loket}, headers=headers).status_code == 403

    clinician = client()
    login(clinician, "dosen")
    token = csrf_of(clinician, "/rawat-jalan")
    assert 'data-aksi-antrean hx-post="' + path + '/mulai-periksa"' in clinician.get("/rawat-jalan").text
    started = clinician.post(f"{path}/mulai-periksa", data={"csrf_token": token}, headers=headers)
    assert started.status_code == 204 and not started.content
    event = json.loads(started.headers["HX-Trigger"])["antrean:tahap-disimpan"]
    assert event["status"] == "diperiksa" and event["url"] == f"/pasien/{visit.pasien_id}?kunjungan_id={visit.id}"
    assert "Catat CPPT" in clinician.get("/rawat-jalan/tabel").text
    filtered = clinician.get(f"/rawat-jalan/tabel?lokasi_id={env['lokasi']}&tahap=diperiksa")
    assert filtered.status_code == 200 and "Catat CPPT" in filtered.text
    assert f'hx-get="/rawat-jalan/tabel?lokasi_id={env["lokasi"]}&amp;tahap=diperiksa"' in filtered.text
    waiting = clinician.get("/rawat-jalan/tabel?tahap=terdaftar")
    assert f'id="antrean-kunjungan-{visit.id}"' not in waiting.text
    assert "Tidak ada kunjungan pada tahap ini." in waiting.text
    assert clinician.get("/rawat-jalan/tabel?tahap=selesai").status_code == 422
    assert clinician.post(f"{path}/selesai", data={"csrf_token": token}, headers=headers).status_code == 409
    assert clinician.post("/simpan-soap", data={
        "csrf_token": token, "pasien_id": visit.pasien_id, "kunjungan_id": visit.id, "soap_data": json.dumps(DOC),
    }).status_code == 303
    done = clinician.post(f"{path}/selesai", data={"csrf_token": token}, headers=headers)
    assert done.status_code == 204 and json.loads(done.headers["HX-Trigger"])["antrean:tahap-disimpan"]["status"] == "selesai"
    assert f'id="antrean-kunjungan-{visit.id}"' not in clinician.get("/rawat-jalan/tabel").text

    assert loket.post("/rawat-jalan", data=registered).status_code == 303
    other, = db_rows(env, select(Kunjungan).where(Kunjungan.status == "terdaftar"))
    cancelled = loket.post(f"/rawat-jalan/{other.id}/batal", data={"csrf_token": token_loket}, headers=headers)
    assert cancelled.status_code == 204 and json.loads(cancelled.headers["HX-Trigger"])["antrean:tahap-disimpan"]["status"] == "batal"


def test_antrean_targets_prioritize_overdue_visits_within_filters(env, monkeypatch):
    from datetime import UTC, datetime

    from app.database import settings

    monkeypatch.setattr(settings, "target_menunggu_menit", 30)
    monkeypatch.setattr(settings, "target_diperiksa_menit", 45)

    async def seed_visits():
        async with env["Session"]() as db:
            now = datetime.now(UTC)
            first = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], status="diperiksa",
                              masuk_at=now - timedelta(minutes=70))
            second = Kunjungan(pasien_id=env["p2"], lokasi_id=env["lokasi"], status="terdaftar",
                               masuk_at=now - timedelta(minutes=38))
            db.add_all([first, second])
            await db.flush()
            actor = await db.scalar(select(User.id).where(User.username == "dosen"))
            db.add(AuditLog(user_id=actor, pasien_id=env["p1"], entitas="kunjungan", entitas_id=first.id,
                            aksi="start_exam", at=now - timedelta(minutes=12)))
            await db.commit()
            return first.id, second.id

    first_id, second_id = asyncio.run(seed_visits())
    c = client()
    login(c, "dosen")
    base = f"/rawat-jalan/tabel?lokasi_id={env['lokasi']}"
    all_rows = c.get(base).text
    first_row = f'id="antrean-kunjungan-{first_id}"'
    second_row = f'id="antrean-kunjungan-{second_id}"'
    assert all_rows.index(second_row) < all_rows.index(first_row)
    assert "Lewat target 8 mnt" in all_rows
    inspected = c.get(f"{base}&tahap=diperiksa").text
    assert first_row in inspected and second_row not in inspected and "Lewat target" not in inspected

    monkeypatch.setattr(settings, "target_menunggu_menit", None)
    unconfigured = c.get(base).text
    assert unconfigured.index(first_row) < unconfigured.index(second_row)
    assert "Lewat target" not in unconfigured


def test_emergency_marker_precedes_overdue_visits_and_is_audited(env, monkeypatch):
    from datetime import UTC, datetime

    from app.database import settings

    monkeypatch.setattr(settings, "target_menunggu_menit", 30)

    async def seed_visits():
        async with env["Session"]() as db:
            older = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              masuk_at=datetime.now(UTC) - timedelta(minutes=60))
            newer = Kunjungan(pasien_id=env["p2"], lokasi_id=env["lokasi"])
            db.add_all([older, newer])
            await db.commit()
            return older.id, newer.id

    older, newer = asyncio.run(seed_visits())
    loket = client()
    login(loket, "loket")
    table = "/rawat-jalan/tabel?tahap=terdaftar"
    path = f"/rawat-jalan/{newer}/emergensi"
    assert loket.post(path, data={"csrf_token": csrf_of(loket, "/rawat-jalan"), "aktif": "true"}).status_code == 403

    clinician = client()
    login(clinician, "dosen")
    token = csrf_of(clinician, "/rawat-jalan")
    headers = {"HX-Request": "true", "HX-Target": "tabel-antrean"}
    assert clinician.post(path, data={"aktif": "true"}, headers=headers).status_code == 403
    marked = clinician.post(path, data={"csrf_token": token, "aktif": "true"}, headers=headers)
    assert marked.status_code == 204
    assert json.loads(marked.headers["HX-Trigger"])["antrean:tahap-disimpan"]["status"] == "emergensi"
    queue = loket.get(table).text
    old_row = f'id="antrean-kunjungan-{older}"'
    new_row = f'id="antrean-kunjungan-{newer}"'
    assert queue.index(new_row) < queue.index(old_row)
    assert ">Emergensi</span>" in queue and "Lewat target" in queue
    assert "Cabut penanda emergensi" not in queue

    assert clinician.post(path, data={"csrf_token": token, "aktif": "false"}, headers=headers).status_code == 204
    queue = clinician.get(table).text
    assert queue.index(old_row) < queue.index(new_row) and ">Emergensi</span>" not in queue
    events = db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "kunjungan", AuditLog.entitas_id == newer,
        AuditLog.aksi.in_(("emergensi", "emergensi_dicabut")),
    ).order_by(AuditLog.id))
    assert [e.aksi for e in events] == ["emergensi", "emergensi_dicabut"]


    triage = f"/rawat-jalan/{newer}/triase"
    payload = {"csrf_token": token, "prioritas": "kuning", "catatan": "Penilaian sintetis",
               "triase_sebelumnya": 0}
    assert loket.post(triage, data={**payload, "csrf_token": csrf_of(loket, "/rawat-jalan")}).status_code == 403
    assert clinician.post(triage, data={**payload, "catatan": "  "}).status_code == 422
    assert clinician.post(triage, data=payload).status_code == 303
    assert clinician.post(triage, data=payload).status_code == 409
    initial, = db_rows(env, select(Triase))
    queue = loket.get(table).text
    assert queue.index(new_row) < queue.index(old_row)
    assert "Triase kuning" in queue and "Penilaian sintetis" not in queue
    visit_path = f"/pasien/{env['p2']}?kunjungan_id={newer}"
    assert "Penilaian sintetis" in clinician.get(visit_path).text
    assert "Penilaian sintetis" not in loket.get(visit_path).text
    assert clinician.post(triage, data={**payload, "prioritas": "hijau", "catatan": "Penilaian ulang",
                                       "triase_sebelumnya": initial.id}).status_code == 303
    queue = loket.get(table).text
    assert queue.index(old_row) < queue.index(new_row)
    assert "Triase hijau" in queue and "Triase kuning" not in queue
    assert "Penilaian sintetis" in clinician.get(visit_path).text
    assert len(db_rows(env, select(AuditLog).where(AuditLog.entitas == "triase", AuditLog.aksi == "create"))) == 2
    cancel = f"/rawat-jalan/{newer}/batal"
    assert loket.post(cancel, data={"csrf_token": csrf_of(loket, "/rawat-jalan")}).status_code == 303
    assert clinician.post(triage, data=payload).status_code == 409


def test_registration_requires_nik_or_documented_referral(env):
    loket = client()
    login(loket, "loket")
    token = csrf_of(loket, "/pendaftaran")
    ajax = {"Accept": "application/json"}
    base = {"csrf_token": token, "nama_lengkap": "Pasien Uji", "alamat": "Alamat uji",
            "tanggal_lahir": "2000-01-25", "jenis_kelamin": "P", "nama_kontak": "Keluarga Uji"}
    for data in (base, {**base, "nik": "9876543210123456"}, {**base, "dasar_identitas": "surat_pengantar"}):
        assert loket.post("/pendaftaran", data=data, headers=ajax).status_code == 422
    data = {**base, "dasar_identitas": "surat_pengantar", "instansi_pengantar": "Dinas Sosial Uji",
            "nomor_surat_pengantar": "UJI/001"}
    assert loket.post("/pendaftaran", data={**data, "tanggal_lahir": "2999-01-01"}, headers=ajax).status_code == 422
    saved = loket.post("/pendaftaran", data=data, headers=ajax)
    assert saved.status_code == 201
    patient, = db_rows(env, select(Pasien).where(Pasien.no_rm == saved.json()["no_rm"]))
    assert patient.nik is None and patient.nomor_surat_pengantar == "UJI/001"
    assert patient.tanggal_lahir == date(2000, 1, 25) and patient.nama_kontak == "Keluarga Uji"
    page = loket.get(f"/pasien/{patient.id}").text
    assert "Dinas Sosial Uji" in page and "Keluarga Uji" in page


def test_unknown_patient_receives_a_unique_temporary_identity(env):
    loket = client()
    login(loket, "loket")
    page = loket.get("/rawat-jalan").text
    assert page.index('value="nik"') < page.index('value="surat_pengantar"') < page.index('value="tidak_dikenal"')
    data = {"csrf_token": csrf_of(loket, "/pendaftaran"), "dasar_identitas": "tidak_dikenal",
            "jenis_kelamin": "tidak_diketahui"}
    ajax = {"Accept": "application/json"}
    first = loket.post("/pendaftaran", data=data, headers=ajax)
    second = loket.post("/pendaftaran", data={**data, "nik": "1234567890123456",
                        "nama_lengkap": "Isian yang sudah tidak berlaku", "nomor_surat_pengantar": "UJI"}, headers=ajax)
    assert first.status_code == second.status_code == 201
    assert first.json() == {"no_rm": "RM-000003", "nama_lengkap": "Pasien tidak dikenal (RM-000003)"}
    assert second.json() == {"no_rm": "RM-000004", "nama_lengkap": "Pasien tidak dikenal (RM-000004)"}
    patients = db_rows(env, select(Pasien).where(Pasien.dasar_identitas == "tidak_dikenal"))
    assert len(patients) == 2 and all(p.nik is None and p.nomor_surat_pengantar is None for p in patients)
    assert "Identitas sementara" in loket.get(f"/pasien/{patients[0].id}").text


def test_resolving_unknown_identity_preserves_medical_record_and_existing_visit(env):
    loket = client()
    login(loket, "loket")
    token = csrf_of(loket, "/pendaftaran")
    draft = loket.post("/pendaftaran", data={
        "csrf_token": token, "dasar_identitas": "tidak_dikenal", "jenis_kelamin": "P",
    }, headers={"Accept": "application/json"})
    assert draft.status_code == 201
    rm = draft.json()["no_rm"]
    temp, = db_rows(env, select(Pasien).where(Pasien.no_rm == rm))
    assert loket.post("/rawat-jalan", data={"csrf_token": token, "no_rm": rm,
        "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}).status_code == 303
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.pasien_id == temp.id))
    path = f"/pasien/{temp.id}/identitas"
    form = loket.get(path)
    assert form.status_code == 200 and 'value="P" selected' in form.text and 'value="tidak_dikenal"' not in form.text

    existing_nik = "1234567890000123"
    assert loket.post("/pendaftaran", data={
        "csrf_token": token, "nama_lengkap": "Pasien Terdaftar", "nik": existing_nik, **DATA_SOSIAL,
    }).status_code == 303
    data = {"csrf_token": token, "dasar_identitas": "nik", "nama_lengkap": "Pasien Teridentifikasi",
            "nik": existing_nik, "jenis_kelamin": "P", **DATA_SOSIAL}
    clinician = client()
    login(clinician, "dosen")
    assert clinician.get(path).status_code == 403
    assert loket.post(path, data={**data, "dasar_identitas": "tidak_dikenal"}).status_code == 422
    conflict = loket.post(path, data=data)
    assert conflict.status_code == 409 and "sudah terdaftar pada rekam pasien lain" in conflict.text
    existing, = db_rows(env, select(Pasien).where(Pasien.nik == existing_nik))
    pembanding = f"{path}/bandingkan?dengan={existing.id}"
    assert f'href="{pembanding}"' in conflict.text
    assert clinician.get(pembanding).status_code == 403
    assert loket.get(f"{path}/bandingkan?dengan={temp.id}").status_code == 404
    compare = loket.get(pembanding)
    assert compare.status_code == 200 and compare.headers["cache-control"] == "no-store"
    assert "Pasien Terdaftar" in compare.text and "Pasien tidak dikenal" in compare.text
    assert "Terdaftar" in compare.text and "Belum ada kunjungan" in compare.text
    assert {log.pasien_id for log in db_rows(env, select(AuditLog).where(
        AuditLog.aksi == "review_identity",
    ))} == {temp.id, existing.id}
    pengajuan = f"{path}/tinjauan"
    payload = {"csrf_token": token, "kandidat_id": existing.id}
    assert loket.post(pengajuan, data=payload).status_code == 303
    assert loket.post(pengajuan, data=payload).status_code == 303
    req, = db_rows(env, select(TinjauanDuplikat))
    daftar = "/tinjauan-identitas"
    assert loket.get(daftar).status_code == 403
    admin = client()
    login(admin, "admin")
    admin_token = csrf_of(admin, daftar)
    assert "Pasien Terdaftar" in admin.get(daftar).text
    keputusan = f"{daftar}/{req.id}"
    confirm = {"csrf_token": admin_token, "keputusan": "orang_sama", "alasan": "Bukti identitas uji cocok"}
    preview = f"{keputusan}/pratinjau"
    assert loket.get(preview).status_code == 403
    assert admin.get(preview).status_code == 409
    assert loket.post(keputusan, data={**confirm, "csrf_token": token}).status_code == 403
    assert admin.post(keputusan, data=confirm).status_code == 303
    assert admin.post(keputusan, data=confirm).status_code == 409
    assert f'href="{preview}"' in admin.get(daftar).text
    impact = admin.get(preview)
    assert impact.status_code == 200 and impact.headers["cache-control"] == "no-store"
    assert rm in impact.text and "Usulan rekam rujukan" in impact.text
    assert re.search(r'Kunjungan aktif</th>\s*<td[^>]*>1</td>\s*<td[^>]*>0</td>', impact.text)
    assert len(db_rows(env, select(AuditLog).where(AuditLog.aksi == "preview_merge"))) == 1
    tautan = f"{keputusan}/tautan"
    aktif = {"csrf_token": admin_token, "aktif": "true"}
    assert loket.post(tautan, data={**aktif, "csrf_token": token}).status_code == 403
    page = admin.post(tautan, data=aktif)
    assert page.status_code == 303 and page.headers["location"] == preview
    assert admin.post(tautan, data=aktif).status_code == 303
    workspace = loket.get(f"/pasien/{temp.id}").text
    assert f'href="/pasien/{existing.id}"' in workspace and "Rekam rujukan" in workspace
    rujukan = loket.get(f"/pasien/{existing.id}")
    assert rujukan.status_code == 200
    assert "Rekam sementara tertaut" in rujukan.text
    assert f'href="/pasien/{temp.id}"' in rujukan.text
    assert clinician.get(f"/pasien/{existing.id}?kunjungan_id={visit.id}").status_code == 404
    assert "Lengkapi identitas" not in workspace
    assert db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))[0].pasien_id == temp.id
    assert loket.post(path, data={**data, "nik": "1234567890000999"}).status_code == 409
    assert admin.post(tautan, data={**aktif, "aktif": "false"}).status_code == 303
    assert "Rekam sementara tertaut" not in loket.get(f"/pasien/{existing.id}").text
    assert "Rekam rujukan" not in loket.get(f"/pasien/{temp.id}").text
    assert [row.aksi for row in db_rows(env, select(AuditLog)
        .where(AuditLog.aksi.in_(("link_identity", "unlink_identity"))).order_by(AuditLog.id))] == ["link_identity", "unlink_identity"]
    final_check, = db_rows(env, select(TinjauanDuplikat))
    assert final_check.status == "orang_sama" and final_check.alasan == confirm["alasan"]
    assert db_rows(env, select(Pasien).where(Pasien.id == existing.id))[0].nik == existing_nik
    unchanged, = db_rows(env, select(Pasien).where(Pasien.id == temp.id))
    assert unchanged.dasar_identitas == "tidak_dikenal"

    saved = loket.post(path, data={**data, "nik": "1234567890000124"})
    assert saved.status_code == 303 and saved.headers["location"] == f"/pasien/{temp.id}"
    resolved, = db_rows(env, select(Pasien).where(Pasien.id == temp.id))
    assert (resolved.no_rm, resolved.nama_lengkap, resolved.dasar_identitas) == (rm, "Pasien Teridentifikasi", "nik")
    assert db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))[0].pasien_id == temp.id
    assert loket.post(path, data={**data, "nik": "1234567890000125"}).status_code == 409
    assert len(db_rows(env, select(AuditLog).where(
        AuditLog.pasien_id == temp.id, AuditLog.aksi == "resolve_identity",
    ))) == 1


def test_unit_scope_limits_queue_search_and_direct_visit_mutations(env, monkeypatch):
    from app.database import settings

    async def seed():
        async with env["Session"]() as db:
            lokasi_b = Lokasi(organisasi_id=1, kode="B", nama="Lokasi B")
            db.add(lokasi_b)
            await db.flush()
            poli_b = UnitLayanan(lokasi_id=lokasi_b.id, kode="B", nama="Poli B")
            db.add(poli_b)
            await db.flush()
            in_unit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=env["unit"])
            outside = Kunjungan(pasien_id=env["p2"], lokasi_id=lokasi_b.id, unit_layanan_id=poli_b.id)
            outside_same_patient = Kunjungan(pasien_id=env["p1"], lokasi_id=lokasi_b.id, unit_layanan_id=poli_b.id)
            db.add_all([in_unit, outside, outside_same_patient])
            await db.commit()
            return in_unit.id, outside.id, outside_same_patient.id, lokasi_b.id, poli_b.id

    inside, outside, same_patient, lokasi_b, unit_b = asyncio.run(seed())
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    admin = client()
    login(admin, "admin")
    token_admin = csrf_of(admin, "/fasilitas")
    assert "Sari" in admin.get("/rawat-jalan").text
    for username in ("dosen", "loket"):
        account, = db_rows(env, select(User).where(User.username == username))
        assert admin.post("/fasilitas/akses-unit", data={
            "csrf_token": token_admin, "user_id": account.id, "unit_id": env["unit"], "aktif": "true",
        }).status_code == 303

    dosen = client()
    login(dosen, "dosen")
    token = csrf_of(dosen, "/rawat-jalan")
    table = dosen.get("/rawat-jalan/tabel").text
    assert f'antrean-kunjungan-{inside}' in table and f'antrean-kunjungan-{outside}"' not in table
    assert dosen.get(f"/rawat-jalan/tabel?lokasi_id={lokasi_b}").status_code == 404
    hasil_di_luar = dosen.get("/api/cari-pasien", params={"q": "Sari"}).text
    assert "0 ditemukan" in hasil_di_luar and f'href="/pasien/{env["p2"]}"' not in hasil_di_luar
    assert "Budi Santoso" in dosen.get("/api/cari-pasien", params={"q": "Budi"}).text
    assert dosen.get(f"/pasien/{env['p2']}").status_code == 404
    detail = dosen.get(f"/pasien/{env['p1']}")
    assert detail.status_code == 200 and f'kunjungan_id={same_patient}' not in detail.text
    assert dosen.get(f"/pasien/{env['p1']}?kunjungan_id={same_patient}").status_code == 404
    assert dosen.get(f"/?kunjungan_id={outside}").status_code == 404

    for operation in ("mulai-periksa", "selesai", "emergensi"):
        result = dosen.post(f"/rawat-jalan/{outside}/{operation}", data={"csrf_token": token, "aktif": "true"})
        assert result.status_code == 404
    assert dosen.post("/simpan-soap", data={
        "csrf_token": token, "pasien_id": env["p2"], "kunjungan_id": outside, "soap_data": json.dumps(DOC),
    }).status_code == 404
    assert dosen.post(f"/pasien/{env['p2']}/kunjungan/{outside}/tanda-vital",
                      data={"csrf_token": token, "nadi": 82}).status_code == 404
    assert dosen.post(f"/pasien/{env['p2']}/kunjungan/{outside}/diagnosis",
                      data={"csrf_token": token, "versi_icd": "10", "kode_icd": "Z00", "keterangan": "Uji"}).status_code == 404
    assert dosen.post(f"/rawat-jalan/{inside}/mulai-periksa", data={"csrf_token": token}).status_code == 303

    loket = client()
    login(loket, "loket")
    token_loket = csrf_of(loket, "/rawat-jalan")
    assert "Sari" in loket.get("/api/cari-pasien", params={"q": "Sari", "tampilan": "pilih"}).text
    assert loket.get(f"/pasien/{env['p2']}?kunjungan_id={outside}").status_code == 404
    reg = {"csrf_token": token_loket, "no_rm": "RM-000002", "penjamin_id": env["penjamin"], "unit_layanan_id": unit_b}
    assert loket.post("/rawat-jalan", data=reg).status_code == 404
    assert loket.post(f"/rawat-jalan/{outside}/batal", data=reg).status_code == 404
    assert loket.post(f"/rawat-jalan/{outside}/dpjp", data={**reg, "dokter_id": 1}).status_code == 404
    assert loket.post("/rawat-jalan", data={**reg, "unit_layanan_id": env["unit"]}).status_code == 303

    account, = db_rows(env, select(User).where(User.username == "dosen"))
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": token_admin, "user_id": account.id, "unit_id": env["unit"], "aktif": "false",
    }).status_code == 303
    assert dosen.get(f"/pasien/{env['p1']}?kunjungan_id={inside}").status_code == 404


def test_katalog_icd_search_requires_diagnosis_role_and_matches_code_or_name(env, monkeypatch, tmp_path):
    from app import cli

    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])
    katalog = tmp_path / "icd.csv"
    katalog.write_text("kode,nama\nX01,Istilah uji\nX01.2,Istilah lain\n", encoding="utf-8")
    asyncio.run(cli.impor_icd(str(katalog), "10"))
    katalog.write_text("kode,nama\nX01,Istilah uji diperbarui\n", encoding="utf-8")
    asyncio.run(cli.impor_icd(str(katalog), "10"))

    url = "/api/katalog-icd"
    perawat = client()
    login(perawat, "perawat")
    token = csrf_of(perawat, "/rawat-jalan")
    assert perawat.post(url, data={"q": "X01", "csrf_token": token}).status_code == 403
    dokter = client()
    login(dokter, "dokter")
    assert dokter.post(url, data={"q": "x01"}).status_code == 403
    token = csrf_of(dokter, "/rawat-jalan")
    result = dokter.post(url, data={"q": "x01", "csrf_token": token})
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == [
        {"versi": "10", "kode": "X01", "nama": "Istilah uji diperbarui"},
        {"versi": "10", "kode": "X01.2", "nama": "Istilah lain"},
    ]
    assert dokter.post(url, data={"q": "uji diperbarui", "csrf_token": token}).json() == result.json()[:1]
    assert dokter.post(url, data={"q": "%%", "csrf_token": token}).json() == []



def test_penunjang_routes_to_service_and_reports_parallel_progress(env, monkeypatch):
    from app.database import settings

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            lab = User(username="lab-uji", nama_lengkap="Petugas lab", role=Role.LABORATORIUM,
                       password_hash=auth.hash_password(PW))
            db.add_all([visit, lab])
            await db.commit()
            return visit.id, lab.id

    visit, lab_id = asyncio.run(seed())
    clinician = client()
    login(clinician, "dokter")
    workspace = f"/pasien/{env['p1']}?kunjungan_id={visit}"
    token = csrf_of(clinician, workspace)
    create = f"/penunjang/kunjungan/{visit}"
    payload = {"csrf_token": token, "jenis": "laboratorium", "pemeriksaan": "Pemeriksaan lab sintetis"}
    assert clinician.post(create, data=payload).status_code == 303
    assert clinician.post(create, data={**payload, "jenis": "radiologi", "pemeriksaan": "Pemeriksaan radiologi sintetis"}).status_code == 303
    lab_order, rad_order = db_rows(env, select(PermintaanPenunjang).order_by(PermintaanPenunjang.id))
    assert "Pemeriksaan lab sintetis" in clinician.get(workspace).text

    lab = client()
    login(lab, "lab-uji")
    queue = "/penunjang/laboratorium"
    process = f"{queue}/{lab_order.id}/status"
    lab_token = csrf_of(lab, queue)
    assert "Pemeriksaan lab sintetis" in lab.get(queue).text
    assert "Pemeriksaan radiologi sintetis" not in lab.get(queue).text
    assert lab.get("/penunjang/radiologi").status_code == 403
    assert lab.get(workspace).status_code == 403
    assert lab.post(f"{queue}/{rad_order.id}/status", data={"csrf_token": lab_token, "status": "diproses"}).status_code == 404
    report = "Hasil sintetis <uji>\nBaris kedua"
    finish = {"csrf_token": lab_token, "status": "selesai", "hasil": report}
    result_form = f"{queue}/{lab_order.id}/hasil"
    assert lab.get(result_form).status_code == 409
    assert lab.post(process, data=finish).status_code == 409

    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert "Pemeriksaan lab sintetis" not in lab.get(queue).text
    assert lab.get(result_form).status_code == 404
    assert lab.post(process, data={"csrf_token": lab_token, "status": "diproses"}).status_code == 404
    admin = client()
    login(admin, "admin")
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": csrf_of(admin, "/fasilitas"), "user_id": lab_id, "unit_id": env["unit"], "aktif": "true",
    }).status_code == 303
    assert lab.post(process, data={"csrf_token": lab_token, "status": "diproses"}).status_code == 303
    progress = admin.get("/rawat-jalan/tabel").text
    assert "Laboratorium · 1 diproses" in progress and "Radiologi · 1 menunggu" in progress
    assert "Pemeriksaan lab sintetis" not in progress
    result_page = lab.get(result_form)
    assert result_page.status_code == 200 and "Terbitkan hasil" in result_page.text
    assert lab.post(process, data={**finish, "hasil": "   "}).status_code == 422
    assert lab.post(process, data=finish).status_code == 303
    assert lab.post(process, data={**finish, "hasil": "Percobaan menimpa"}).status_code == 409
    released, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.id == lab_order.id))
    assert released.hasil == report and released.hasil_oleh_id == lab_id and released.hasil_at is not None
    patient_page = admin.get(workspace).text
    assert "Lihat hasil" in patient_page and "Hasil sintetis &lt;uji&gt;" in patient_page
    assert "Petugas lab" in patient_page
    assert "Hasil sintetis" not in admin.get("/rawat-jalan/tabel").text
    assert "Pemeriksaan lab sintetis" not in lab.get(queue).text
    assert "Laboratorium · 1 selesai" in admin.get("/rawat-jalan/tabel").text
    current, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit))
    assert current.status == "diperiksa"
    actions = db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "permintaan_penunjang", AuditLog.entitas_id == lab_order.id,
    ).order_by(AuditLog.id))
    assert [item.aksi for item in actions] == ["create", "diproses", "selesai", "view_result"]

    assert admin.post("/simpan-soap", data={
        "csrf_token": csrf_of(admin, workspace), "pasien_id": env["p1"],
        "kunjungan_id": visit, "soap_data": json.dumps(DOC),
    }).status_code == 303
    assert admin.post(f"/rawat-jalan/{visit}/selesai", data={"csrf_token": csrf_of(admin, workspace)}).status_code == 303
    radiologi = f"/penunjang/radiologi/{rad_order.id}/status"
    admin_token = csrf_of(admin, "/penunjang/radiologi")
    assert admin.post(radiologi, data={"csrf_token": admin_token, "status": "diproses"}).status_code == 303
    assert admin.post(radiologi, data={"csrf_token": admin_token, "status": "selesai",
                                      "hasil": "Hasil radiologi sintetis"}).status_code == 303
    assert "Hasil radiologi sintetis" in admin.get(workspace).text



def test_resep_diteruskan_ke_farmasi_dan_penyerahan_tercatat_setelah_kunjungan_selesai(env, monkeypatch):
    from uuid import uuid4

    from app.database import settings

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            pharmacist = User(username="farmasi-uji", nama_lengkap="Apoteker Uji", role=Role.PHARMACIST,
                              password_hash=auth.hash_password(PW))
            db.add_all([visit, pharmacist, KatalogObat(kode="UJI-OBAT", nama="Obat sintetis uji")])
            await db.commit()
            return visit.id, pharmacist.id

    visit_id, pharmacist_id = asyncio.run(seed())
    dokter, farmasi, admin = client(), client(), client()
    login(dokter, "dokter")
    assert login(farmasi, "farmasi-uji").headers["location"] == "/farmasi"
    login(admin, "admin")
    workspace = f"/pasien/{env['p1']}?kunjungan_id={visit_id}"
    html = dokter.get(workspace).text
    assert "Kirim resep ke Farmasi" in html and 'id="tray-resep-soap"' in html
    route = f"/farmasi/kunjungan/{visit_id}/resep"
    token = csrf_of(dokter, workspace)
    data = {"csrf_token": token, "id_permintaan": str(uuid4()), "obat": "Obat sintetis uji",
            "aturan_pakai": "Instruksi sintetis", "jumlah": 5, "satuan": "unit"}

    assert dokter.post(route, data={**data, "jumlah": 0}).status_code == 422
    ajax = {"Accept": "application/json"}
    sent = dokter.post(route, data=data, headers=ajax)
    assert sent.status_code == 201 and sent.json()["obat"] == data["obat"]
    assert sent.headers["cache-control"] == "no-store"
    retry = dokter.post(route, data=data, headers=ajax)
    assert retry.status_code == 200 and retry.json()["id"] == sent.json()["id"]
    assert dokter.post(route, data=data).status_code == 303
    assert dokter.post(route, data={**data, "jumlah": 6}).status_code == 409
    record, = db_rows(env, select(Resep))
    assert "Obat sintetis uji" in dokter.get(workspace).text
    assert dokter.get("/farmasi").status_code == 403
    assert farmasi.get(workspace).status_code == 403
    assert "Instruksi sintetis" in farmasi.get("/farmasi").text
    queue = dokter.get("/rawat-jalan/tabel").text
    assert "Farmasi · 1 menunggu" in queue and "Obat sintetis uji" not in queue

    change = f"/farmasi/resep/{record.id}/status"
    pharmacist_token = csrf_of(farmasi, "/farmasi")
    assert farmasi.post(change, data={"csrf_token": pharmacist_token, "status": "diserahkan"}).status_code == 409
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert "Obat sintetis uji" not in farmasi.get("/farmasi").text
    assert farmasi.post(change, data={"csrf_token": pharmacist_token, "status": "disiapkan"}).status_code == 404
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": csrf_of(admin, "/fasilitas"), "user_id": pharmacist_id,
        "unit_id": env["unit"], "aktif": "true",
    }).status_code == 303
    review = f"/farmasi/resep/{record.id}/telaah"
    prepare = {"csrf_token": pharmacist_token, "status": "disiapkan"}
    hold = {"csrf_token": pharmacist_token, "keputusan": "ditahan", "sebelumnya": 0}
    assert farmasi.get(review).status_code == 200
    assert farmasi.post(change, data=prepare).status_code == 409
    assert farmasi.post(review, data=hold).status_code == 422
    assert farmasi.post(review, data={**hold, "catatan": "Mohon klarifikasi sintetis"}).status_code == 303
    assert farmasi.post(change, data=prepare).status_code == 409
    assert "Farmasi · 1 ditahan" in admin.get("/rawat-jalan/tabel").text
    assert "Mohon klarifikasi sintetis" in admin.get(workspace).text
    assert "Mohon klarifikasi sintetis" not in admin.get("/rawat-jalan/tabel").text
    first_review, = db_rows(env, select(TelaahResep))
    assert farmasi.post(review, data={**hold, "keputusan": "disetujui"}).status_code == 409
    assert farmasi.post(review, data={**hold, "keputusan": "disetujui",
                                     "sebelumnya": first_review.id}).status_code == 303
    assert "Mohon klarifikasi sintetis" in farmasi.get(review).text
    assert farmasi.post(change, data=prepare).status_code == 303
    assert "Farmasi · 1 disiapkan" in admin.get("/rawat-jalan/tabel").text
    admin_token = csrf_of(admin, workspace)
    assert admin.post(f"/farmasi/resep/{record.id}/batal", data={"csrf_token": admin_token}).status_code == 409
    soap = {"csrf_token": admin_token, "pasien_id": env["p1"], "kunjungan_id": visit_id, "soap_data": json.dumps(DOC)}
    assert admin.post("/simpan-soap", data=soap).status_code == 303
    assert admin.post(f"/rawat-jalan/{visit_id}/selesai", data={"csrf_token": admin_token}).status_code == 303

    stok_url = "/farmasi/stok"
    stok_token = csrf_of(farmasi, stok_url)
    penerimaan = {"csrf_token": stok_token, "unit_id": env["unit"], "kode_obat": "uji-obat",
                  "satuan": "unit", "jumlah": 2, "catatan": "Penerimaan sintetis", "id_permintaan": str(uuid4()),
                  "nomor_batch": "UJI-1", "kedaluwarsa": (TODAY + timedelta(days=3)).isoformat()}
    assert farmasi.post(stok_url, data={**penerimaan, "kedaluwarsa": (TODAY - timedelta(days=1)).isoformat()}).status_code == 422
    assert farmasi.post(stok_url, data=penerimaan).status_code == 303
    assert farmasi.post(stok_url, data=penerimaan).status_code == 303
    stok, = db_rows(env, select(StokObat))
    assert stok.saldo == 2
    serah_url = f"/farmasi/resep/{record.id}/penyerahan"
    assert "Belum ada batch" in farmasi.get(serah_url).text
    assert farmasi.post(change, data={"csrf_token": pharmacist_token, "status": "diserahkan"}).status_code == 422
    batch, = db_rows(env, select(BatchStokObat))
    penyerahan = {"csrf_token": pharmacist_token, "status": "diserahkan", "batch_id": batch.id}
    assert farmasi.post(change, data=penyerahan).status_code == 409
    assert db_rows(env, select(Resep))[0].status == "disiapkan"
    assert db_rows(env, select(StokObat))[0].saldo == 2
    assert farmasi.post(stok_url, data={**penerimaan, "id_permintaan": str(uuid4()), "jumlah": 2}).status_code == 303
    assert farmasi.post(stok_url, data={**penerimaan, "id_permintaan": str(uuid4()), "jumlah": 5,
                                       "nomor_batch": "UJI-2",
                                       "kedaluwarsa": (TODAY + timedelta(days=7)).isoformat()}).status_code == 303
    page = farmasi.get(serah_url).text
    assert "4 unit tersedia" in page and page.index("UJI-1") < page.index("UJI-2")
    kode_rencana = re.search(r'name="kode_rencana" value="([a-f0-9]{64})"', page).group(1)
    lintas_batch = {"csrf_token": pharmacist_token, "status": "diserahkan", "stok_id": stok.id,
                    "kode_rencana": kode_rencana}

    async def atur_kedaluwarsa(tanggal):
        async with env["Session"]() as db:
            item = await db.get(BatchStokObat, batch.id)
            item.kedaluwarsa = tanggal
            await db.commit()

    asyncio.run(atur_kedaluwarsa(TODAY - timedelta(days=1)))
    assert "UJI-1" not in farmasi.get(serah_url).text
    assert farmasi.post(change, data=penyerahan).status_code == 409
    assert farmasi.post(change, data=lintas_batch).status_code == 409
    assert db_rows(env, select(StokObat))[0].saldo == 9
    asyncio.run(atur_kedaluwarsa(TODAY + timedelta(days=3)))
    assert farmasi.post(change, data=lintas_batch).status_code == 303
    assert farmasi.post(change, data=lintas_batch).status_code == 409
    assert db_rows(env, select(StokObat))[0].saldo == 4
    balances = db_rows(env, select(BatchStokObat).order_by(BatchStokObat.id))
    assert [(row.nomor_batch, row.saldo) for row in balances] == [("UJI-1", 0), ("UJI-2", 4)]
    mutasi = db_rows(env, select(MutasiStokObat).order_by(MutasiStokObat.id))
    assert [(m.perubahan, m.resep_id) for m in mutasi] == [
        (2, None), (2, None), (5, None), (-4, record.id), (-1, record.id),
    ]
    assert {m.batch_id for m in mutasi if m.resep_id} == {item.id for item in balances}
    riwayat = farmasi.get(f"{stok_url}/{stok.id}/mutasi").text
    assert "-4 unit" in riwayat and "-1 unit" in riwayat

    opname = f"{stok_url}/{stok.id}/batch/{balances[1].id}/opname"
    assert dokter.get(opname).status_code == 403
    halaman = farmasi.get(opname)
    assert halaman.status_code == 200 and "Saldo sistem" in halaman.text
    versi = re.search(r'name="mutasi_awal" value="(\d+)"', halaman.text).group(1)
    hitung = {"csrf_token": stok_token, "saldo_hitung": 3, "catatan": "Hasil hitung sintetis",
              "id_permintaan": str(uuid4()), "mutasi_awal": versi}
    assert farmasi.post(opname, data={**hitung, "catatan": " "}).status_code == 422
    assert farmasi.post(opname, data=hitung).status_code == 303
    assert farmasi.post(opname, data=hitung).status_code == 303
    assert farmasi.post(opname, data={**hitung, "id_permintaan": str(uuid4())}).status_code == 409
    assert db_rows(env, select(StokObat))[0].saldo == 3
    terakhir, = db_rows(env, select(MutasiStokObat).where(MutasiStokObat.saldo_hitung.is_not(None)))
    assert (terakhir.perubahan, terakhir.saldo_hitung) == (-1, 3)
    assert farmasi.post(opname, data={**hitung, "id_permintaan": str(uuid4()),
                                     "mutasi_awal": terakhir.id}).status_code == 303
    assert db_rows(env, select(StokObat))[0].saldo == 3
    assert "4 → 3 unit" in farmasi.get(f"{stok_url}/{stok.id}/mutasi").text

    assert "Obat sintetis uji" not in farmasi.get("/farmasi").text
    assert "Diserahkan" in admin.get(workspace).text
    actions = db_rows(env, select(AuditLog).where(
        AuditLog.entitas == "resep", AuditLog.entitas_id == record.id,
    ).order_by(AuditLog.id))
    assert [event.aksi for event in actions] == ["create", "disiapkan", "diserahkan"]


def test_katalog_obat_search_and_reimport(env, monkeypatch, tmp_path):
    from app import cli

    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])
    katalog = tmp_path / "obat.csv"
    katalog.write_text("kode,nama\nUJI-01,Tablet sintetis 10 mg\nUJI-02,Tablet sintetis 20 mg\n", encoding="utf-8")
    asyncio.run(cli.impor_obat(str(katalog)))
    katalog.write_text("kode,nama\nuji-01,Tablet sintetis 5 mg\n", encoding="utf-8")
    asyncio.run(cli.impor_obat(str(katalog)))

    url = "/farmasi/katalog-obat"
    dokter = client()
    login(dokter, "dokter")
    assert dokter.post(url, data={"q": "tablet"}).status_code == 403
    token = csrf_of(dokter, "/rawat-jalan")
    result = dokter.post(url, data={"q": "uji-01", "csrf_token": token})
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == [{"kode": "UJI-01", "nama": "Tablet sintetis 5 mg"}]
    assert len(dokter.post(url, data={"q": "SINTETIS", "csrf_token": token}).json()) == 2
    assert dokter.post(url, data={"q": "%%", "csrf_token": token}).json() == []
    loket = client()
    login(loket, "loket")
    assert loket.post(url, data={"q": "tablet", "csrf_token": csrf_of(loket, "/rawat-jalan")}).status_code == 403


def test_kirim_daftar_resep_atomik_dan_aman_diulang(env):
    from uuid import uuid4

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            db.add(visit)
            await db.commit()
            return visit.id

    visit_id = asyncio.run(seed())
    dokter = client()
    login(dokter, "dokter")
    url = f"/farmasi/kunjungan/{visit_id}/resep/batch"
    headers = {"X-CSRF-Token": csrf_of(dokter, "/rawat-jalan")}
    first = {"obat": "Obat A", "aturan_pakai": "Instruksi uji", "jumlah": 6, "satuan": "unit"}
    second = {**first, "obat": "Obat B", "jumlah": 8}
    batch = {"id_permintaan": str(uuid4()), "item": [first, second]}
    bad = {**batch, "item": [first, {**second, "satuan": " "}]}
    assert dokter.post(url, json=bad, headers=headers).status_code == 422
    assert db_rows(env, select(Resep)) == []
    result = dokter.post(url, json=batch, headers=headers)
    assert result.status_code == 201 and result.json()["jumlah_item"] == 2
    assert dokter.post(url, json=batch, headers=headers).status_code == 200
    assert dokter.post(url, json={**batch, "item": [first]}, headers=headers).status_code == 409
    rows = db_rows(env, select(Resep).order_by(Resep.id))
    assert [(item.obat, item.jumlah) for item in rows] == [("Obat A", 6), ("Obat B", 8)]
    admin = client()
    login(admin, "admin")
    queue = admin.get("/farmasi").text
    assert "Obat A" in queue and "Obat B" in queue
