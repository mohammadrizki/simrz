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
from app.models import AksesBagian, AuditLog, CatatanSOAP, Diagnosis, Kunjungan, Lokasi, Organisasi, Pasien, Penjamin, Penempatan, PenempatanDokter, Role, Stase, TandaVital, UnitLayanan, User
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


def test_rawat_jalan_from_registration_through_discharge(env):
    loket = client()
    assert login(loket, "loket").headers["location"] == "/rawat-jalan"
    token = csrf_of(loket, "/pendaftaran")
    daftar = loket.post("/pendaftaran", data={"csrf_token": token, "nama_lengkap": "Pasien Baru"})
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
    form = {"csrf_token": token, "nama_lengkap": "  Pasien Tray  ", "nik": "1234567890123456"}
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
