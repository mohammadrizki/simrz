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
from app.models import AksesBagian, AmendemenHasilPenunjang, AuditLog, BatchStokObat, CatatanSOAP, Diagnosis, KatalogObat, Kunjungan, Lokasi, MutasiStokObat, Organisasi, Pasien, Penjamin, PermintaanPenunjang, Penempatan, PenempatanDokter, Resep, ReturObat, Role, Stase, StokObat, TandaVital, TelaahResep, TinjauanDuplikat, Triase, UnitLayanan, User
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
    for path in ("/", "/pendaftaran", "/pembimbing/akses", "/mahasiswa", "/rawat-jalan", "/theme-customizer"):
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
    assert 'aria-label="Pasien Saya" title="Pasien Saya" aria-current="page"' in page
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


def test_form_demografi_dukcapil_dan_pekerjaan_lainnya(env):
    loket = client()
    login(loket, "loket")
    for url in ("/pendaftaran", "/rawat-jalan"):
        page = loket.get(url).text
        pekerjaan = next(item for item in re.findall(r'<select name="pekerjaan".*?</select>', page, re.S)
                         if "Pilih pekerjaan" in item)
        assert pekerjaan.count("<option ") == 109
        assert "Aparatur Sipil Negara (ASN)" in pekerjaan and "Jiaosheng" in pekerjaan
        assert "Kepercayaan terhadap Tuhan Yang Maha Esa" in page and "PAUD/TK" in page
        assert "Kawin Belum Tercatat" in page and "Cerai Hidup Belum Tercatat" in page
    form = {
        **DATA_SOSIAL, "csrf_token": csrf_of(loket, "/pendaftaran"),
        "nama_lengkap": "Pasien Biodata Uji", "nik": "1234567890123456", "pekerjaan": "Lainnya",
    }
    assert loket.post("/pendaftaran", data=form, headers={"Accept": "application/json"}).status_code == 422
    saved = loket.post("/pendaftaran", data={**form, "pekerjaan_lainnya": "Perajin sintetis"})
    assert saved.status_code == 303
    pasien, = db_rows(env, select(Pasien).where(Pasien.nik == form["nik"]))
    assert pasien.pekerjaan == "Lainnya: Perajin sintetis"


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
    assert 'aria-label="Pendaftaran" title="Pendaftaran" aria-current="page"' in page.text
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
    assert 'class="workspace-topbar-title">Puskesmas Mawar</span>' in c.get("/rawat-jalan").text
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
    assert 'class="workspace-nav-label"' in nav and '<svg width="20" height="20"' in nav
    assert 'aria-label="Akses cepat"' not in nav
    panel = page.split('<aside id="workspace-right-panel"', 1)[1]
    assert panel.index('class="workspace-account"') < panel.index('aria-label="Akses cepat"')
    assert 'placeholder="Cari No. RM / NIK / nama / telepon"' in page
    assert "+ Daftarkan Pasien Baru" in page
    assert 'id="tray-cari-pasien"' not in page
    assert 'id="cari-pasien-antrean"' in page
    assert 'id="global-patient-search"' not in page
    assert 'hx-target="#pilihan-pasien"' in page
    assert 'id="tray-pasien-baru"' in page and 'id="antrean-no-rm"' in page
    main, sidebar = page.split('<aside id="antrean-sidebar" class="workspace-right-sidebar"', 1)
    assert 'id="cari-pasien-antrean"' in main and 'id="tabel-antrean"' in main
    assert 'id="pilihan-pasien"' in main and 'id="form-daftar-kunjungan"' in main
    assert 'id="pilihan-pasien"' not in sidebar and 'id="form-daftar-kunjungan"' not in sidebar
    assert 'id="form-pasien-tray"' in sidebar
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
    clinical_page = clinician.get("/rawat-jalan").text
    assert 'id="tray-pasien-baru"' not in clinical_page
    assert clinical_page.index(">Antrean Pasien</h1>") < clinical_page.index('id="global-patient-search"')
    form["csrf_token"] = csrf_of(clinician, "/rawat-jalan")
    assert clinician.post("/pendaftaran", data=form, headers=headers).status_code == 403


def test_sop_triase_igd_berlaku_di_organisasi_dan_riwayat_tetap_ada(env):
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.models import Triase

    admin, perawat = client(), client()
    login(admin, "admin")
    login(perawat, "perawat")
    token = csrf_of(admin, "/fasilitas")
    assert admin.post("/fasilitas/unit", data={
        "csrf_token": token, "lokasi_id": env["lokasi"],
        "kode": "IGD", "nama": "IGD Uji", "jenis": "igd",
    }).status_code == 303
    unit, = db_rows(env, select(UnitLayanan).where(UnitLayanan.jenis == "igd"))
    csrf = csrf_of(perawat, "/rawat-jalan?posisi=igd")
    fast = {"csrf_token": csrf, "unit_layanan_id": unit.id, "id_permintaan": str(uuid4())}
    created = perawat.post("/rawat-jalan/igd-cepat", data=fast)
    assert created.status_code == 303
    assert perawat.post("/rawat-jalan/igd-cepat", data=fast).headers["location"] == created.headers["location"]
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.jenis == "igd"))
    assert visit.penjamin_id is None and visit.emergensi
    pasien, = db_rows(env, select(Pasien).where(Pasien.id == visit.pasien_id))
    assert pasien.dasar_identitas == "tidak_dikenal" and pasien.nik is None
    path = f"/rawat-jalan/{visit.id}/triase"
    form = {"csrf_token": csrf, "prioritas": "oranye", "triase_sebelumnya": 0,
            "catatan": "Asesmen sintetis", "keluhan": "Keluhan uji",
            "abcde_a": "  Temuan jalan napas uji  ", "abcde_e": "  ",
            "cara_datang": "ambulans", "kasus": "trauma", "kondisi_tiba": "hidup",
            "jalan_napas": "parsial", "jenis_sumbatan": ["cairan", "edema"],
            "avpu": "V", "respirasi": 31, "gcs_e": 2, "gcs_v": 2, "gcs_m": 4,
            "mulai_at": datetime.now(UTC).isoformat(), "saturasi": 85, "nyeri_dada": "true"}
    triase_tiga_warna = perawat.get(path).text
    assert 'value="oranye"' not in triase_tiga_warna
    assert "ESI 1" not in triase_tiga_warna
    assert 'name="abcde_e"' in triase_tiga_warna
    assert perawat.post(path, data=form).status_code == 422
    assert perawat.post("/fasilitas/triase", data={"csrf_token": csrf, "skala": 5}).status_code == 403
    assert admin.post("/fasilitas/triase", data={
        "csrf_token": token, "skala": 5, "esi_zona_2": "kuning", "spo2_bawah": 90, "sla_kuning": 15,
    }).status_code == 303
    triase_esi = perawat.get(path).text
    form.update(level=2, protokol_form="esi")
    assert 'data-zona="kuning">ESI 2' in triase_esi
    assert 'value="doa">Death on Arrival (DOA)' in triase_esi
    assert perawat.post(path, data={**form, "jalan_napas": "invalid"}).status_code == 422
    assert perawat.post(path, data={**form, "kasus": ""}).status_code == 422
    assert perawat.post(path, data={**form, "abcde_b": "x" * 251}).status_code == 422
    assert perawat.post(path, data=form).status_code == 422
    assert perawat.post(path, data={**form, "alasan_override": "Alasan sintetis"}).status_code == 303
    awal, = db_rows(env, select(Triase))
    assert awal.saran_prioritas == "merah" and awal.alasan_override == "Alasan sintetis"
    assert awal.mulai_at and awal.asesmen["nyeri_dada"] and awal.asesmen["saturasi"] == 85
    assert awal.asesmen["esi"] == 2
    assert awal.asesmen["abcde"] == {"a": "Temuan jalan napas uji"}
    assert awal.asesmen["survei"]["a"]["jenis_sumbatan"] == ["cairan", "edema"]
    assert awal.asesmen["gcs"] == 8 and awal.asesmen["gcs_komponen"] == {"e": 2, "v": 2, "m": 4}
    assert awal.asesmen["peringatan_kritis"] == ["saturasi", "respirasi", "gcs"]
    assert awal.asesmen["loinc"]["respirasi"] == "9279-1" and awal.asesmen["snomed_avpu"] == "300202002"
    queue = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=kuning").text
    assert "Triase kuning · ESI 2" in queue and "Sisa target IGD" in queue
    assert perawat.post(path, data={
        "csrf_token": csrf, "protokol_form": "esi", "pola_napas": "apnea", "triase_sebelumnya": awal.id,
    }).status_code == 303
    riwayat = db_rows(env, select(Triase).order_by(Triase.id))
    assert [row.prioritas for row in riwayat] == ["kuning", "merah"]
    assert [row.asesmen["esi"] for row in riwayat] == [2, 1]
    rekam_medis = perawat.get(f"/pasien/{pasien.id}?kunjungan_id={visit.id}").text
    assert "ESI 2 · Kuning" in rekam_medis and "Temuan jalan napas uji" in rekam_medis
    assert "Henti napas (Apnea)" in rekam_medis and riwayat[1].asesmen["kondisi_tiba"] == "hidup"
    assert riwayat[1].asesmen["resusitasi"] and "saturasi" not in riwayat[1].asesmen
    assert "Perlu resusitasi segera" in perawat.get("/rawat-jalan/tabel?posisi=igd").text
    url_mendekati = "/rawat-jalan/tabel?posisi=igd&operasional_igd=mendekati_target"
    assert "Tidak ada pasien IGD yang cocok" in perawat.get(url_mendekati).text
    assert admin.post("/fasilitas/triase", data={
        "csrf_token": token, "skala": 5, "sla_merah": 5,
    }).status_code == 303
    mendekati = perawat.get(url_mendekati).text
    assert re.search(r'data-ringkasan-igd="mendekati_target"[^>]*>1</span>', mendekati)
    assert re.search(r'data-ringkasan-igd="lewat_target"[^>]*>0</span>', mendekati)
    assert "Mendekati target IGD · sisa" in mendekati
    assert admin.post("/fasilitas/triase", data={
        "csrf_token": token, "skala": 5, "sla_merah": 0,
    }).status_code == 303
    ringkasan = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=hijau").text
    assert re.search(r'data-ringkasan-igd="menunggu_dokter"[^>]*>1</span>', ringkasan)
    assert re.search(r'data-ringkasan-igd="lewat_target"[^>]*>1</span>', ringkasan)
    assert "Lewat target IGD" in perawat.get("/rawat-jalan/tabel?posisi=igd").text
    assert "Tidak ada pasien IGD yang cocok" in perawat.get(url_mendekati).text
    lewat = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=merah&operasional_igd=lewat_target").text
    assert "Lewat target IGD" in lewat and "Hapus filter operasional" in lewat
    assert 'hx-get="/rawat-jalan/tabel?posisi=igd&amp;triase=merah&amp;operasional_igd=lewat_target"' in lewat
    kosong = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=hijau&operasional_igd=lewat_target").text
    assert "Tidak ada pasien IGD yang cocok dengan filter operasional ini." in kosong
    assert perawat.get("/rawat-jalan/tabel?posisi=igd&operasional_igd=invalid").status_code == 422
    assert admin.post("/fasilitas/triase", data={
        "csrf_token": token, "skala": 5, "protokol": "ats", "ats_zona_5": "putih",
    }).status_code == 303
    ats = {**form, "protokol_form": "ats", "level": 5, "triase_sebelumnya": riwayat[1].id}
    assert perawat.post(path, data={**ats, "protokol_form": "esi"}).status_code == 409
    assert "ATS 5 · 120 menit · Zona Putih" in perawat.get(path).text
    assert perawat.post(path, data=ats).status_code == 303
    terakhir, = db_rows(env, select(Triase).order_by(Triase.id.desc()).limit(1))
    assert terakhir.prioritas == "putih" and terakhir.asesmen["ats"] == 5
    queue_ats = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=putih").text
    assert "Triase putih · ATS 5" in queue_ats and "Sisa target IGD" in queue_ats
    assert perawat.post(f"/rawat-jalan/{visit.id}/mulai-periksa", data={"csrf_token": csrf}).status_code == 303
    lihat = f"/rawat-jalan/{visit.id}/dokter-melihat"
    assert perawat.post(lihat, data={"csrf_token": csrf}).status_code == 403
    dokter = client()
    login(dokter, "dokter")
    form_dokter = {"csrf_token": csrf_of(dokter, "/rawat-jalan")}
    antrean_dokter = "/rawat-jalan/tabel?posisi=igd&operasional_igd=menunggu_dokter"
    assert f'hx-post="{lihat}"' in dokter.get(antrean_dokter).text
    assert f'hx-post="{lihat}"' not in perawat.get(antrean_dokter).text
    respons = dokter.post(lihat, data=form_dokter, headers={"HX-Request": "true", "HX-Target": "tabel-antrean"})
    assert respons.status_code == 204
    peristiwa = json.loads(respons.headers["HX-Trigger"])["antrean:tahap-disimpan"]
    assert peristiwa == {"kunjungan_id": visit.id, "status": "dokter_pertama",
                         "url": f"/pasien/{pasien.id}?kunjungan_id={visit.id}#triase"}
    assert f'hx-post="{lihat}"' not in dokter.get(antrean_dokter).text
    assert dokter.post(lihat, data=form_dokter).status_code == 409
    tercatat, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert tercatat.dokter_melihat_at is not None
    antrean_akhir = perawat.get("/rawat-jalan/tabel?posisi=igd&triase=putih").text
    assert "Dokter pertama " in antrean_akhir
    detail_baris = antrean_akhir.split(f'id="antrean-detail-{visit.id}"', 1)[1].split("</tr>", 1)[0]
    assert "Waktu respons IGD" in detail_baris and "Triase pertama selesai" in detail_baris
    assert "sejak mulai triase" in detail_baris and "sejak datang" in detail_baris
    assert "Triase terakhir" in detail_baris and "Keluhan uji" in detail_baris
    assert "Tanda vital triase terakhir" in detail_baris and "Peringatan triase" in detail_baris
    loket = client()
    login(loket, "loket")
    antrean_loket = loket.get("/rawat-jalan/tabel?posisi=igd&triase=putih").text
    assert "Waktu respons IGD" in antrean_loket and "Keluhan uji" not in antrean_loket
    assert "Tanda vital triase terakhir" not in antrean_loket
    detail_igd = perawat.get(f"/pasien/{pasien.id}?kunjungan_id={visit.id}").text
    assert "Waktu respons IGD" in detail_igd and "Triase pertama selesai" in detail_igd
    assert "sejak mulai triase" in detail_igd and "sejak datang" in detail_igd

    assert perawat.post("/rawat-jalan/igd-cepat", data={**fast, "id_permintaan": str(uuid4())}).status_code == 303
    kunjungan_doa, = db_rows(env, select(Kunjungan).where(Kunjungan.jenis == "igd", Kunjungan.id != visit.id))
    assert perawat.post(f"/rawat-jalan/{kunjungan_doa.id}/triase", data={
        "csrf_token": csrf, "kondisi_tiba": "doa", "triase_sebelumnya": 0, "kekuatan_nadi": "tidak_teraba",
    }).status_code == 303
    triase_doa, = db_rows(env, select(Triase).where(Triase.kunjungan_id == kunjungan_doa.id))
    assert triase_doa.prioritas == "hitam" and triase_doa.asesmen["kondisi_tiba"] == "doa"
    assert "ats" not in triase_doa.asesmen and "resusitasi" not in triase_doa.asesmen


def test_daftar_rawat_darurat_memakai_unit_igd_dan_penjamin(env, monkeypatch):
    from uuid import uuid4

    admin, loket = client(), client()
    login(admin, "admin")
    login(loket, "loket")
    tujuan = "/rawat-jalan"
    assert admin.post("/fasilitas/unit", data={
        "csrf_token": csrf_of(admin, "/fasilitas"), "lokasi_id": env["lokasi"],
        "kode": "IGD", "nama": "IGD Utama", "jenis": "igd",
    }).status_code == 303
    unit, = db_rows(env, select(UnitLayanan).where(UnitLayanan.jenis == "igd"))
    page = loket.get(tujuan).text
    assert "Layanan yang dituju" in page and '<option value="igd">Rawat Darurat (EMER)</option>' in page
    assert '<select name="penjamin_id" required' in page

    data = {"csrf_token": csrf_of(loket, tujuan), "no_rm": "RM-000001",
            "unit_layanan_id": unit.id, "penjamin_id": env["penjamin"],
            "jenis": "igd", "id_permintaan": str(uuid4())}
    headers = {"Accept": "application/json"}
    assert loket.post(tujuan, data={**data, "unit_layanan_id": env["unit"]}, headers=headers).status_code == 422
    result = loket.post(tujuan, data=data, headers=headers)
    assert result.status_code == 201
    ulang = loket.post(tujuan, data=data, headers=headers)
    assert ulang.status_code == 200 and ulang.json() == result.json()
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.jenis == "igd"))
    assert visit.penjamin_id == env["penjamin"] and visit.unit_layanan_id == unit.id and visit.kelas_encounter == "EMER"
    table = loket.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    assert "Budi Santoso" in table and "Menunggu triase" in table
    assert re.search(r'data-ringkasan-igd="belum_triase"[^>]*>1</span>', table)
    pintasan = loket.get("/igd")
    assert pintasan.status_code == 303 and pintasan.headers["location"] == "/rawat-jalan?posisi=igd"
    tampilan_igd = loket.get(pintasan.headers["location"]).text
    assert "Antrean Pasien · IGD" in tampilan_igd
    assert '<option value="igd" selected>Rawat Darurat (EMER)</option>' in tampilan_igd
    assert "Belum triase · 1" in table and "Kuning · 0" in table
    belum = loket.get(f"{tujuan}/tabel", params={"posisi": "igd", "triase": "belum"}).text
    assert "Budi Santoso" in belum and 'triase=belum' in belum
    assert loket.get(f"{tujuan}/tabel", params={"posisi": "igd", "triase": "lain"}).status_code == 422

    from app.database import settings

    nurse = client()
    login(nurse, "perawat")
    path = f"{tujuan}/{visit.id}/triase"
    detail = f"/pasien/{visit.pasien_id}?kunjungan_id={visit.id}"
    assert result.json()["url"] == detail
    assert loket.get(path).status_code == 403
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert nurse.get(path).status_code == 404
    nurse_user, = db_rows(env, select(User).where(User.username == "perawat"))
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": csrf_of(admin, "/fasilitas"), "user_id": nurse_user.id, "unit_id": unit.id, "aktif": "true",
    }).status_code == 303
    queue = nurse.get(f"{tujuan}?posisi=igd").text
    assert f'data-triase-antrean="{path}"' in queue
    assert f'aria-controls="antrean-triase-{visit.id}" aria-expanded="false"' in queue
    assert f'id="antrean-triase-{visit.id}" class="conveyor-detail bg-ui-toolbar" data-bento-triase hidden' in queue
    form = nurse.get(path)
    assert form.status_code == 200 and "Budi Santoso" in form.text
    assert "iitt_adult.pdf" in form.text and "iitt_pediatric.pdf" in form.text
    assert re.search(r'<details class="[^"]+">\s*<summary[^>]*>Panduan dan telaah IITT</summary>', form.text)
    assert '<select name="iitt_alur" required' not in form.text
    assert 'value="hitam"' not in form.text and 'value="oranye"' not in form.text
    payload = {"csrf_token": csrf_of(nurse, tujuan), "prioritas": "kuning", "catatan": "Triase sintetis IGD",
               "triase_sebelumnya": 0, "iitt_alur": "dewasa", "iitt_temuan": "kuning",
               "cara_datang": "keluarga", "kasus": "non_trauma", "kondisi_tiba": "hidup"}
    assert nurse.post(path, data={**payload, "iitt_temuan": ""}).status_code == 422
    assert nurse.post(path, data={**payload, "iitt_temuan": "merah"}).status_code == 422
    assert nurse.post(path, data={**payload, "iitt_temuan": "risiko"}).status_code == 422
    assert nurse.post(path, data={**payload, "prioritas": "hitam"}).status_code == 422
    mulai = f"{tujuan}/{visit.id}/mulai-periksa"
    assert nurse.post(mulai, data={"csrf_token": payload["csrf_token"]}).status_code == 409
    assert loket.post(mulai, data={"csrf_token": data["csrf_token"]}).status_code == 403
    selesai = f"{tujuan}/{visit.id}/selesai"
    diagnosis_path = f"/pasien/{visit.pasien_id}/kunjungan/{visit.id}/diagnosis"
    diagnosis_payload = {"csrf_token": csrf_of(admin, tujuan), "versi_icd": "10",
                         "kode_icd": "R69", "keterangan": "Diagnosis sintetis IGD", "utama": "true"}
    assert admin.post(diagnosis_path, data=diagnosis_payload).status_code == 409
    vital_path = f"/pasien/{visit.pasien_id}/kunjungan/{visit.id}/tanda-vital"
    vital_payload = {"csrf_token": payload["csrf_token"], "nadi": 76}
    assert loket.post(vital_path, data={**vital_payload, "csrf_token": data["csrf_token"]}).status_code == 403
    assert nurse.post(vital_path, data=vital_payload).status_code == 303
    soap_data = {"csrf_token": payload["csrf_token"], "pasien_id": visit.pasien_id,
                 "kunjungan_id": visit.id, "soap_data": json.dumps(DOC)}
    assert nurse.post("/simpan-soap", data=soap_data).status_code == 409
    saved = nurse.post(path, data=payload, headers=headers)
    assert saved.status_code == 200 and saved.json()["url"] == detail + "#triase"
    belum = nurse.get(f"{tujuan}/tabel", params={"posisi": "igd", "triase": "belum"}).text
    kuning = nurse.get(f"{tujuan}/tabel", params={"posisi": "igd", "triase": "kuning"}).text
    assert "Budi Santoso" not in belum and "Tidak ada pasien IGD pada filter triase ini." in belum
    assert "Budi Santoso" in kuning and "Kuning · 1" in kuning
    assert nurse.post(path, data=payload).status_code == 409
    history = nurse.get(detail).text
    assert "Triase sintetis IGD" in history
    assert mulai in history
    table = admin.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    assert "Triase kuning" in table and "Menunggu pemeriksaan" in table and "Nilai ulang triase" in table
    assert "Triase sintetis IGD" not in table
    assert mulai in table and "Progres IGD" in table
    started = nurse.post(mulai, data={"csrf_token": payload["csrf_token"]},
                         headers={"HX-Request": "true", "HX-Target": "tabel-antrean"})
    assert started.status_code == 204
    event = json.loads(started.headers["HX-Trigger"])["antrean:tahap-disimpan"]
    assert event == {"kunjungan_id": visit.id, "status": "diperiksa", "url": detail}
    assert nurse.post(mulai, data={"csrf_token": payload["csrf_token"]}).status_code == 409
    table = nurse.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    assert "<span>Periksa</span><small>Aktif</small>" in table and mulai not in table
    history = nurse.get(detail).text
    assert "Triase pertama dicatat" in history and "Pemeriksaan dimulai" in history
    assert 'id="form-soap-utama"' in history and 'data-tanda-vital=' in history
    assert nurse.post("/simpan-soap", data={**soap_data, "pasien_id": env["p2"]}).status_code == 409
    assert nurse.post(selesai, data={"csrf_token": payload["csrf_token"]}).status_code == 409
    assert nurse.post(diagnosis_path, data={**diagnosis_payload, "csrf_token": payload["csrf_token"]}).status_code == 403
    assert admin.post(diagnosis_path, data=diagnosis_payload).status_code == 303
    assert "Diagnosis sintetis IGD" in nurse.get(detail).text
    cppt = nurse.post("/simpan-soap", data=soap_data)
    assert cppt.status_code == 303 and cppt.headers["location"] == detail + "#cppt"
    saved_cppt, = db_rows(env, select(CatatanSOAP).where(CatatanSOAP.kunjungan_id == visit.id))
    assert saved_cppt.pasien_id == visit.pasien_id and saved_cppt.konten_tiptap == DOC
    assert "Buka CPPT" in nurse.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    initial, = db_rows(env, select(Triase).where(Triase.kunjungan_id == visit.id))
    assert initial.asesmen["protokol"] == "iitt-rutin" and initial.saran_prioritas == "kuning"
    assert nurse.post(path, data={**payload, "prioritas": "hijau", "iitt_alur": "", "iitt_temuan": "", "catatan": "Penilaian ulang IGD",
                                 "triase_sebelumnya": initial.id}).status_code == 303
    assert "Triase hijau" in nurse.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    assert "Triase sintetis IGD" in nurse.get(detail).text
    assert selesai in nurse.get(detail).text
    assert loket.post(selesai, data={"csrf_token": data["csrf_token"]}).status_code == 403
    saved = nurse.post(selesai, data={"csrf_token": payload["csrf_token"], "disposisi":"pulang"},
                       headers={"HX-Request": "true", "HX-Target": "tabel-antrean"})
    assert saved.status_code == 204
    assert json.loads(saved.headers["HX-Trigger"])["antrean:tahap-disimpan"]["status"] == "selesai"
    assert nurse.post(selesai, data={"csrf_token": payload["csrf_token"]}).status_code == 409
    completed, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit.id))
    assert completed.status == "selesai" and completed.keluar_at is not None
    assert f'id="antrean-kunjungan-{visit.id}"' not in nurse.get(f"{tujuan}/tabel", params={"posisi": "igd"}).text
    assert "Diagnosis sintetis IGD" in nurse.get(detail).text
    assert admin.post(diagnosis_path, data=diagnosis_payload).status_code == 409




def test_autocomplete_wilayah_membedakan_nama_sama(env):
    from csv import DictReader
    from gzip import open as gzip_open
    from pathlib import Path

    from app.models import ReferensiWilayah

    async def seed_wilayah():
        sumber = Path(__file__).resolve().parents[1] / "app" / "data" / "wilayah-indonesia.csv.gz"
        with gzip_open(sumber, "rt", encoding="utf-8", newline="") as file:
            kandidat = [
                ReferensiWilayah(
                    **row, kelurahan_cari=row["kelurahan"].casefold(),
                    kecamatan_cari=row["kecamatan"].casefold(),
                )
                for row in DictReader(file) if row["kelurahan"] == "Sukamaju"
            ]
        async with env["Session"]() as db:
            db.add_all(kandidat)
            await db.commit()

    asyncio.run(seed_wilayah())
    loket = client()
    login(loket, "loket")
    token = csrf_of(loket, "/pendaftaran")
    url = "/api/cari-wilayah"
    assert loket.post(url, data={"q": "Sukamaju"}).status_code == 403

    headers = {"X-CSRF-Token": token}
    pilihan = loket.post(url, data={"q": "Sukamaju"}, headers=headers)
    assert pilihan.status_code == 200 and pilihan.headers["cache-control"] == "no-store"
    assert pilihan.json()["total"] > 20
    assert len({item["kecamatan"] for item in pilihan.json()["hasil"]}) > 1

    terpilih = loket.post(url, data={"q": "Sukamaju", "kecamatan": "Cilodong"}, headers=headers).json()
    assert terpilih["total"] == 1
    assert terpilih["hasil"][0] == {
        "kode": "32.76.08.1001", "kelurahan": "Sukamaju", "kecamatan": "Cilodong",
        "kabupaten": "Kota Depok", "provinsi": "Jawa Barat", "kode_pos": "16415",
    }
    assert "data-alamat-pasien" in loket.get("/pendaftaran").text
    assert "data-alamat-pasien" in loket.get("/rawat-jalan").text


def test_antrean_searches_patient_master_by_number_nik_name_and_phone(env):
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
    nik = "1234567890123456"
    daftar = c.post("/pendaftaran", data={
        "csrf_token": csrf_of(c, "/rawat-jalan"),
        "nama_lengkap": "Pasien Uji NIK", "nik": nik, **DATA_SOSIAL, "telepon": "+62 812-3456-7890",
    }, headers={"Accept": "application/json"})
    assert daftar.status_code == 201
    by_nik = c.get(url, params={"q": nik, "tampilan": "pilih"})
    assert 'data-pilih-nama="Pasien Uji NIK"' in by_nik.text
    assert f"NIK: {nik}" in by_nik.text
    assert "Hasil Pencarian" in by_nik.text and "1 ditemukan" in by_nik.text
    for term in ("081234567890", "0812 3456 7890", "+62 812-3456-7890", "uji 67890", 'nik "Pasien Uji"', f"uji {nik}"):
        found = c.get(url, params={"q": term, "tampilan": "pilih"})
        assert found.status_code == 200 and 'data-pilih-nama="Pasien Uji NIK"' in found.text
    assert "0 ditemukan" in c.get(url, params={"q": "budi 67890"}).text
    assert "0 ditemukan" in c.get(url, params={"q": '"   "'}).text
    assert "Budi Santoso" in c.get(url, params={"q": "santoso budi rm-000001"}).text
    assert c.get(url, params={"q": "a" * 161}).status_code == 422
    kosong = c.get(url, params={"q": "%", "tampilan": "pilih"}).text
    assert "0 ditemukan" in kosong and "tidak ditemukan" in kosong
    assert 'href="/pendaftaran" data-buka-pasien-baru' in kosong
    assert kosong.index("tidak ditemukan") < kosong.index("+ Daftarkan Pasien Baru")
    assert "data-buka-pasien-baru" not in by_nik.text
    prefilled = c.get("/rawat-jalan?no_rm=RM-000001").text
    assert 'name="no_rm" value="RM-000001"' in prefilled and "RM-000001 · Budi Santoso" in prefilled
    clinician = client()
    login(clinician, "dosen")
    assert clinician.get(url, params={"q": "Budi", "tampilan": "pilih"}).status_code == 403


def test_pendaftaran_kelas_encounter_fhir(env):
    from uuid import uuid4

    from app.models import TempatTidur

    admin = client()
    login(admin, "admin")
    token = csrf_of(admin, "/rawat-jalan")
    assert admin.post("/rawat-inap/bangsal", data={
        "csrf_token": token, "lokasi_id": env["lokasi"], "kode": "IMP-UJI", "nama": "Bangsal FHIR",
    }).status_code == 303
    ward, = db_rows(env, select(UnitLayanan).where(UnitLayanan.jenis == "rawat_inap"))
    assert admin.post("/rawat-inap/tempat-tidur", data={
        "csrf_token": token, "unit_id": ward.id, "kode": "BED-UJI",
    }).status_code == 303
    bed, = db_rows(env, select(TempatTidur))
    page = admin.get("/rawat-jalan?no_rm=RM-000001").text
    assert all(label in page for label in ("Rawat Jalan (AMB)", "Rawat Darurat (EMER)",
                                           "Rawat Inap (IMP)", "Virtual (VR)", "Kunjungan Rumah (HH)"))
    assert "Bangsal FHIR · BED-UJI" in page

    base = {"csrf_token": token, "no_rm": "RM-000001", "penjamin_id": env["penjamin"]}
    headers = {"Accept": "application/json"}
    for jenis, kode, rm in (("virtual", "VR", "RM-000001"), ("home_health", "HH", "RM-000002")):
        data = {**base, "no_rm": rm, "jenis": jenis, "unit_layanan_id": env["unit"], "id_permintaan": str(uuid4())}
        response = admin.post("/rawat-jalan", data=data, headers=headers)
        assert response.status_code == 201
        visit, = db_rows(env, select(Kunjungan).where(Kunjungan.id == response.json()["kunjungan_id"]))
        assert visit.kelas_encounter == kode and visit.jenis == "rawat_jalan"
        assert f"({kode})" in admin.get(response.json()["url"]).text
        assert admin.post("/rawat-jalan", data={**data, "jenis": "rawat_jalan"}, headers=headers).status_code == 409

    response = admin.post("/rawat-inap/admisi", data={
        **base, "tempat_tidur_id": bed.id, "id_permintaan": str(uuid4()),
    }, headers=headers)
    assert response.status_code == 200
    assert response.json()["url"].startswith("/rawat-inap/admisi/")
    visit, = db_rows(env, select(Kunjungan).where(Kunjungan.jenis == "rawat_inap"))
    assert visit.kelas_encounter == "IMP" and visit.penjamin_id == env["penjamin"]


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
    from app.routers import rawat_jalan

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

    monkeypatch.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 1)
    outpatient = f"{base}&posisi=rawat_jalan"
    page_one = c.get(outpatient).text
    assert second_row in page_one and first_row not in page_one
    assert "Halaman 1 dari 2" in page_one
    page_two = c.get(f"{outpatient}&halaman=2").text
    assert first_row in page_two and second_row not in page_two
    inspected = c.get(f"{outpatient}&tahap=diperiksa&halaman=2").text
    assert first_row in inspected and second_row not in inspected
    assert "Halaman 2 dari 2" not in inspected

    monkeypatch.setattr(settings, "target_menunggu_menit", None)
    monkeypatch.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 50)
    unconfigured = c.get(base).text
    assert unconfigured.index(first_row) < unconfigured.index(second_row)
    assert "Lewat target" not in unconfigured


def test_emergency_marker_precedes_overdue_visits_and_is_audited(env, monkeypatch):
    from datetime import UTC, datetime

    from app.database import settings
    from app.routers import rawat_jalan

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

    # Existing outpatient assessments remain stored but never surface in the outpatient workflow.
    async def seed_legacy_triage():
        async with env["Session"]() as db:
            staff = await db.scalar(select(User.id).where(User.username == "dosen"))
            db.add(Triase(kunjungan_id=newer, petugas_id=staff, prioritas="merah", catatan="Triase lama"))
            await db.commit()

    asyncio.run(seed_legacy_triage())
    triage = f"/rawat-jalan/{newer}/triase"
    payload = {"csrf_token": token, "prioritas": "kuning", "catatan": "Penilaian sintetis",
               "triase_sebelumnya": 0}
    assert clinician.get(triage).status_code == 404
    assert clinician.post(triage, data=payload).status_code == 404
    queue = clinician.get(table).text
    assert queue.index(old_row) < queue.index(new_row)
    assert "Catat triase" not in queue and "Triase merah" not in queue
    detail = clinician.get(f"/pasien/{env['p2']}?kunjungan_id={newer}").text
    assert 'id="triase"' not in detail and "Triase lama" not in detail
    assert len(db_rows(env, select(Triase))) == 1

    async def seed_triage():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p2"], lokasi_id=env["lokasi"], jenis="igd",
                              masuk_at=datetime.now(UTC) - timedelta(minutes=5))
            db.add(visit)
            await db.flush()
            actor = await db.scalar(select(User.id).where(User.username == "dosen"))
            db.add(Triase(kunjungan_id=visit.id, petugas_id=actor, prioritas="merah",
                          catatan="Triase uji", asesmen={"ats": 1}))
            await db.commit()
            return visit.id

    triage_id = asyncio.run(seed_triage())
    triage_row = f'id="antrean-kunjungan-{triage_id}"'
    with monkeypatch.context() as pagination:
        pagination.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 1)
        first_page = clinician.get("/rawat-jalan/tabel").text
        assert triage_row in first_page and old_row not in first_page
        second_page = clinician.get("/rawat-jalan/tabel?halaman=2").text
        assert old_row in second_page and triage_row not in second_page
        assert "Halaman 2 dari 3" in second_page
        assert re.search(r'<a aria-label="Halaman 1"[^>]*href="/rawat-jalan">1</a>', second_page)
        assert '<span aria-current="page" aria-label="Halaman 2"' in second_page
        assert re.search(r'<a aria-label="Halaman 3"[^>]*href="/rawat-jalan\?halaman=3">3</a>', second_page)

        async def seed_untriaged():
            async with env["Session"]() as db:
                visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], jenis="igd", emergensi=True,
                                  masuk_at=datetime.now(UTC) - timedelta(hours=2))
                db.add(visit)
                await db.commit()
                return f'id="antrean-kunjungan-{visit.id}"'

        untriaged_row = asyncio.run(seed_untriaged())
        combined = clinician.get("/rawat-jalan/tabel").text
        assert triage_row in combined and untriaged_row not in combined
        igd = "/rawat-jalan/tabel?posisi=igd"
        assert triage_row in clinician.get(igd).text
        igd_second = clinician.get(f"{igd}&halaman=2").text
        assert untriaged_row in igd_second and triage_row not in igd_second
        assert "Halaman 2 dari 2" in igd_second
        assert re.search(r'data-ringkasan-igd="menunggu_dokter"[^>]*>1</span>', igd_second)
        filtered = clinician.get(f"{igd}&triase=belum&operasional_igd=belum_triase&halaman=2").text
        assert untriaged_row in filtered and triage_row not in filtered
        assert "Halaman 2 dari 2" not in filtered

        async def record_doctor_response():
            async with env["Session"]() as db:
                visit = await db.get(Kunjungan, triage_id)
                visit.dokter_melihat_at = datetime.now(UTC)
                await db.commit()

        asyncio.run(record_doctor_response())
        for url in ("/rawat-jalan/tabel", igd):
            first = clinician.get(url).text
            assert untriaged_row in first and triage_row not in first


def test_igd_orders_each_triage_color_by_overdue_status_before_arrival(env, monkeypatch):
    from datetime import UTC, datetime

    from app.routers import rawat_jalan

    async def seed_triage():
        async with env["Session"]() as db:
            actor = await db.scalar(select(User.id).where(User.username == "dosen"))
            now = datetime.now(UTC)
            expected = []
            for color in ("merah", "kuning", "hijau"):
                for ats, elapsed in ((2, 15), (4, 25)):
                    patient = Pasien(no_rm=f"TRIASE-{color}-{ats}", nama_lengkap="Pasien sintetis")
                    db.add(patient)
                    await db.flush()
                    visit = Kunjungan(pasien_id=patient.id, lokasi_id=env["lokasi"], jenis="igd",
                                      masuk_at=now - timedelta(minutes=elapsed))
                    db.add(visit)
                    await db.flush()
                    db.add(Triase(kunjungan_id=visit.id, petugas_id=actor, prioritas=color,
                                  catatan="Triase uji", asesmen={"ats": ats}))
                    expected.append(f'id="antrean-kunjungan-{visit.id}"')
            await db.commit()
            return expected

    expected = asyncio.run(seed_triage())
    monkeypatch.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 2)
    clinician = client()
    login(clinician, "dosen")
    for params in ({}, {"posisi": "igd"}):
        for page in range(1, 4):
            response = clinician.get("/rawat-jalan/tabel", params={**params, "halaman": page})
            assert response.status_code == 200
            assert re.findall(r'id="antrean-kunjungan-\d+"', response.text) == expected[(page - 1) * 2:page * 2]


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



def test_saran_icd_triase_mencari_gejala_indonesia_di_katalog_icd10(env, monkeypatch, tmp_path):
    from app import cli

    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])
    katalog = tmp_path / "icd.csv"
    katalog.write_text(
        "kode,nama\nR07.4,Chest pain\nR06.0,Dyspnoea\nR50.9,Fever\nI20.9,Angina with chest pain\n",
        encoding="utf-8",
    )
    asyncio.run(cli.impor_icd(str(katalog), "10"))
    katalog.write_text("kode,nama\nR07.4,Chest pain ICD-11\n", encoding="utf-8")
    asyncio.run(cli.impor_icd(str(katalog), "11"))

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], jenis="igd", kelas_encounter="EMER")
            db.add(visit)
            await db.commit()
            return visit.id

    kunjungan = asyncio.run(seed())
    path = f"/rawat-jalan/{kunjungan}/triase"
    url = path + "/saran-icd"
    perawat = client()
    login(perawat, "perawat")
    csrf = csrf_of(perawat, "/rawat-jalan")
    assert "data-saran-icd-triase" in perawat.get(path).text
    assert perawat.post(url, data={"q": "nyeri dada"}).status_code == 403
    loket = client()
    login(loket, "loket")
    assert loket.post(url, data={"q": "nyeri dada", "csrf_token": csrf_of(loket, "/rawat-jalan")}).status_code == 403
    result = perawat.post(url, data={"q": "Nyeri dada sejak 2 jam tanpa demam.", "csrf_token": csrf})
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == [{"kode": "R07.4", "nama": "Chest pain"}]
    assert perawat.post(url, data={"q": "sesak nafas", "csrf_token": csrf}).json() == [
        {"kode": "R06.0", "nama": "Dyspnoea"},
    ]
    assert perawat.post(url, data={"q": "tidak ada demam", "csrf_token": csrf}).json() == []
    assert perawat.post(url, data={"q": "r07", "csrf_token": csrf}).json() == result.json()
    assert perawat.post("/rawat-jalan/9999/triase/saran-icd", data={"q": "demam", "csrf_token": csrf}).status_code == 404
    assert perawat.post(path, data={
        "prioritas": "merah", "triase_sebelumnya": 0, "csrf_token": csrf,
        "keluhan": "Nyeri dada sejak 2 jam", "kode_gejala": result.json()[0]["kode"],
    }).status_code == 303


def test_laboratorium_spesimen_hasil_kritis_dan_tat(env):
    from datetime import UTC, datetime, timedelta
    from app.models import KatalogPemeriksaan

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=env["unit"], status="diperiksa")
            peminta = await db.scalar(select(User).where(User.username == "dokter"))
            db.add_all([visit, KatalogPemeriksaan(jenis="laboratorium", kode="PANEL-UJI", nama="Panel sintetis"),
                        KatalogPemeriksaan(jenis="laboratorium", kode="PANEL-BARU", nama="Panel tambahan")])
            await db.flush()
            order = PermintaanPenunjang(kunjungan_id=visit.id, peminta_id=peminta.id, jenis="laboratorium",
                                         kode_pemeriksaan="PANEL-UJI", pemeriksaan="Panel sintetis")
            db.add(order)
            await db.commit()
            return order.id

    order_id = asyncio.run(seed())
    admin, dokter = client(), client()
    login(admin, "admin")
    login(dokter, "dokter")
    token = csrf_of(admin, "/fasilitas")
    config = f"/fasilitas/lokasi/{env['lokasi']}/laboratorium"
    master = "/fasilitas/parameter-laboratorium"
    warna = {"csrf_token": token, "kode": "URN-WARNA", "nama": "Warna urine", "urutan": 90,
             "tipe": "deskriptif", "tampilan": "ringkas", "metode": "Observasi visual", "rujukan": "Kuning",
             "variasi_rujukan": "true", "editor_variasi": "baris",
             "variasi_kelamin": ["*", "*"], "variasi_satuan": ["jam", "jam"],
             "variasi_minimum": ["0", "0"], "variasi_maksimum": ["24", "48"],
             "variasi_nilai": ["Referensi uji usia jam", "Referensi uji prioritas kedua"]}
    assert dokter.get(master).status_code == 403
    assert admin.post(master, data=warna).status_code == 303
    assert admin.post(master, data=warna).status_code == 409
    assert "Variasi rujukan" in admin.get(master).text
    editor = admin.get(master, params={"edit": "URN-WARNA"}).text
    assert 'name="variasi_kelamin"' in editor and 'name="variasi_satuan"' in editor
    assert 'name="aturan_variasi"' not in editor
    assert editor.index("Referensi uji usia jam") < editor.index("Referensi uji prioritas kedua")
    assert admin.post(master, data={**warna, "kode": "INVALID", "variasi_maksimum": ["0", "48"]}).status_code == 422
    assert admin.post(master, data={**warna, "kode": "GDT", "nama": "Gambaran darah tepi", "urutan": 60,
                                   "tampilan": "narasi", "metode": "Mikroskopi uji", "rujukan": "", "variasi_rujukan": "false"}).status_code == 303
    assert "Observasi visual" in admin.get(master, params={"q": "warna"}).text
    payload = {"csrf_token": token, "tat_menit": 15, "kode_panel": "PANEL-UJI",
               "parameter_panel": (
                   "Parameter sintetis|unit|2–5|1|7|kuantitatif\n"
                   "Penanda Kualitatif|||||kualitatif\n"
                   "Derajat A|||||kualitatif\n"
                   "Derajat B|||||kualitatif\n"
                   "@GDT\n"
                   "@URN-WARNA|50"
               )}
    assert admin.post(config, data=payload).status_code == 303
    tabel_master = admin.get(master).text
    assert 'id="baris-editor-lab"' not in tabel_master and 'data-panel-laboratorium="PANEL-UJI"' in tabel_master
    for mode, action in (("parameter", master), ("panel", f"{master}/panel")):
        halaman = admin.get(master, params={"tambah": mode}).text
        editor = halaman.split('<tr id="baris-editor-lab"', 1)[1].split("</tr>", 1)[0]
        assert f'action="{action}"' in editor
    panel_baru = {"csrf_token": token, "lokasi_id": env["lokasi"], "kode_panel": "PANEL-BARU",
                  "kode_parameter": ["URN-WARNA", "GDT"], "urutan_parameter": ["20", ""]}
    assert admin.post(f"{master}/panel", data=panel_baru).status_code == 303
    assert admin.post(f"{master}/panel", data=panel_baru).status_code == 409
    assert admin.post(f"{master}/panel", data={**panel_baru, "kode_panel": "PANEL-UJI"}).status_code == 409
    page_master = admin.get(master, params={"q": "Panel tambahan"}).text
    assert 'data-panel-laboratorium="PANEL-BARU"' in page_master and 'data-panel-laboratorium="PANEL-UJI"' not in page_master
    from app.models import PanelLaboratorium
    panel_record, = db_rows(env, select(PanelLaboratorium))
    edit_panel = admin.get(master, params={"edit_panel": panel_record.id}).text
    assert 'name="kode_parameter"' in edit_panel and 'value="URN-WARNA"' in edit_panel
    assert admin.post(f"{master}/panel", data={**panel_baru, "id_panel": panel_record.id,
                                                "urutan_parameter": ["10", ""]}).status_code == 303

    async def cek_panel():
        from app.services.laboratorium import panel_pesanan
        async with env["Session"]() as db:
            lokasi = await db.get(Lokasi, env["lokasi"])
            panel_baru = await panel_pesanan(db, lokasi, "PANEL-BARU")
            panel_lama = await panel_pesanan(db, lokasi, "PANEL-UJI")
            assert [item["kode_master"] for item in panel_baru] == ["URN-WARNA", "GDT"]
            assert len(panel_lama) == 6

    asyncio.run(cek_panel())
    assert admin.post(config, data={**payload, "parameter_panel": "@KODE-TIDAK-ADA"}).status_code == 422
    assert admin.post(config, data={**payload, "parameter_panel": "Uji|unit||8|1"}).status_code == 422
    assert admin.post(config, data={**payload, "parameter_panel": "Uji|||1||kualitatif"}).status_code == 422

    base = f"/penunjang/laboratorium/{order_id}"
    sampel = f"{base}/spesimen"
    assert dokter.get(sampel).status_code == 403
    assert admin.get(sampel).status_code == 200
    catat = {"csrf_token": token, "identitas": "SAMPEL-1", "jenis_spesimen": "Spesimen sintetis"}
    assert admin.post(sampel, data={**catat, "aksi": "diambil", "versi": 0}).status_code == 303
    assert admin.post(sampel, data={**catat, "aksi": "diambil", "versi": 0}).status_code == 409
    assert admin.post(sampel, data={**catat, "aksi": "ditolak", "versi": 1}).status_code == 422
    assert admin.post(sampel, data={**catat, "aksi": "ditolak", "versi": 1,
                                   "alasan": "Wadah uji tidak utuh"}).status_code == 303
    mulai = {"csrf_token": token, "status": "diproses"}
    assert admin.post(f"{base}/status", data=mulai).status_code == 409
    assert admin.post(sampel, data={**catat, "aksi": "ulang", "versi": 2}).status_code == 303
    assert admin.post(sampel, data={**catat, "aksi": "diambil", "versi": 3}).status_code == 422
    assert admin.post(sampel, data={**catat, "identitas": "SAMPEL-2", "aksi": "diambil", "versi": 3}).status_code == 303
    assert admin.post(sampel, data={"csrf_token": token, "aksi": "diterima", "versi": 4}).status_code == 303
    assert "Wadah uji tidak utuh" in admin.get(sampel).text

    async def geser_tat():
        async with env["Session"]() as db:
            order = await db.get(PermintaanPenunjang, order_id)
            order.spesimen_diterima_at = datetime.now(UTC) - timedelta(minutes=16)
            await db.commit()

    asyncio.run(geser_tat())
    assert admin.post(config, data={**payload, "tat_menit": 60}).status_code == 303
    worklist = "/rawat-jalan/tabel?tampilan=laboratorium&tat=lewat"
    assert f'id="worklist-lab-{order_id}"' in admin.get(worklist).text
    assert admin.post(f"{base}/status", data=mulai).headers["location"] == f"{base}/hasil"
    halaman_hasil = admin.get(f"{base}/hasil").text
    assert "Parameter sintetis" in halaman_hasil and "usia_jam_lab" in halaman_hasil
    assert halaman_hasil.count("data-baris-hasil-lab") == 6
    assert 'inputmode="decimal" aria-label="Hasil Parameter sintetis"' in halaman_hasil
    assert 'rows="4" aria-label="Hasil Gambaran darah tepi"' in halaman_hasil
    uraian = "Gambaran sintetis baris satu.\nGambaran sintetis baris dua."
    tipe = ["kuantitatif", "kualitatif", "kualitatif", "kualitatif", "deskriptif", "deskriptif"]
    hasil = {"csrf_token": token, "status": "selesai",
             "parameter_hasil": ["Parameter sintetis", "Penanda Kualitatif", "Derajat A", "Derajat B", "Warna urine", "Gambaran darah tepi"],
             "tipe_hasil": tipe, "nilai_hasil": ["0,5", "Negatif", "+2", "2+", "Kuning", uraian],
             "satuan_hasil": ["nilai disunting", "", "", "", "", ""], "rujukan_hasil": [""] * 6,
             "catatan_hasil": ["Catatan uji", "", "", "", "", ""], "hasil": "Catatan tambahan independen",
             "usia_jam_lab": 15}
    invalid = {**hasil, "nilai_hasil": ["Negatif", "Negatif", "+2", "2+", "Kuning", uraian]}
    assert admin.post(f"{base}/status", data=invalid).status_code == 422
    peringatan = admin.post(f"{base}/status", data=invalid, headers={"Accept": "text/html"})
    assert peringatan.status_code == 422 and peringatan.headers["cache-control"] == "no-store"
    assert 'role="alert"' in peringatan.text and "Hasil belum diterbitkan" in peringatan.text
    assert 'aria-invalid="true" aria-describedby="galat-hasil-0" autofocus' in peringatan.text
    assert "Parameter sintetis harus diisi dengan angka" in peringatan.text
    assert 'value="+2"' in peringatan.text and 'value="15"' in peringatan.text and uraian in peringatan.text
    assert admin.post(f"{base}/status", data=hasil).headers["location"] == sampel
    order, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.id == order_id))
    assert order.tat_target_menit == 15 and order.kritis_terbuka
    assert order.hasil_terstruktur[0]["satuan"] == "unit" and order.hasil_terstruktur[0]["kritis"]
    assert order.hasil_terstruktur[0]["nilai_numerik"] == "0.5"
    assert [item["tipe"] for item in order.hasil_terstruktur] == tipe
    assert [item["nilai"] for item in order.hasil_terstruktur[1:]] == ["Negatif", "+2", "2+", "Kuning", uraian]
    assert all("nilai_numerik" not in item and not item["kritis"] for item in order.hasil_terstruktur[1:])
    assert uraian in order.hasil
    assert order.hasil_terstruktur[-2]["urutan"] == 50
    assert order.hasil_terstruktur[-1]["urutan"] == 60
    assert order.hasil_terstruktur[-2]["metode"] == "Observasi visual"
    assert order.hasil_terstruktur[-2]["rujukan"] == "Referensi uji usia jam"
    assert order.hasil_terstruktur[-2]["sumber_rujukan"]["usia"] == 15
    assert admin.post(f"{master}/GDT/urutan", data={"csrf_token": token, "urutan": 1}).status_code == 303
    master_page = admin.get(master).text
    assert master_page.index("Gambaran darah tepi") < master_page.index("Warna urine")
    for alamat in (
        f"{base}/amendemen",
        f"/pasien/{env['p1']}?kunjungan_id={order.kunjungan_id}",
    ):
        page = admin.get(alamat).text
        tabel = page.split('aria-label="Hasil laboratorium ringkas"', 1)[1].split("</table>", 1)[0]
        assert all(teks in tabel for teks in ("0,5", "Negatif", "+2", "2+", "Warna urine", "Kuning"))
        assert "Gambaran darah tepi" not in tabel
        narasi = page.split("data-hasil-lab-narasi", 1)[1].split("</section>", 1)[0]
        assert "Gambaran darah tepi" in narasi and uraian in narasi
        assert "Observasi visual" in tabel and "Mikroskopi uji" in narasi
        assert "Referensi uji usia jam" in tabel and "15 jam" in tabel
        assert page.index("Warna urine") < page.index("data-hasil-lab-narasi")
        assert "Narasi tambahan" in page and "Catatan tambahan independen" in page
    assert "Tindak lanjuti hasil kritis" in admin.get(worklist).text
    assert "Tindak lanjuti hasil kritis" in admin.get(f"{worklist}&tahap_lab=tindak_lanjut_kritis").text
    konfirmasi = {"csrf_token": token, "aksi": "konfirmasi", "catatan": "Dikonfirmasi melalui telepon"}
    assert admin.post(f"{base}/notifikasi-kritis", data=konfirmasi).status_code == 409
    assert admin.post(f"{base}/notifikasi-kritis", data={**konfirmasi, "aksi": "hubungi", "penerima": "Dokter Uji"}).status_code == 303
    assert admin.post(f"{base}/notifikasi-kritis", data=konfirmasi).status_code == 303
    assert f'id="worklist-lab-{order_id}"' not in admin.get(worklist).text
    assert "Dikonfirmasi melalui telepon" in admin.get(sampel).text
    assert admin.post(f"{base}/notifikasi-kritis", data=konfirmasi).status_code == 409


def test_label_spesimen_otomatis_hanya_setelah_diterima(env):
    from app.models import KatalogPemeriksaan, PanelLaboratorium

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            peminta = await db.scalar(select(User).where(User.username == "dokter"))
            db.add(visit)
            definisi = [
                ("CBC-UJI", "Darah lengkap", "Darah utuh", "258580003"),
                ("URIN-UJI", "Urinalisis", "Urine", "122575003"),
            ]
            db.add_all(KatalogPemeriksaan(jenis="laboratorium", kode=kode, nama=nama)
                       for kode, nama, _, _ in definisi)
            await db.flush()
            orders = []
            for kode, nama, sampel, snomed in definisi:
                db.add(PanelLaboratorium(lokasi_id=env["lokasi"], kode=kode, jenis="laboratorium", parameter=[],
                                         pengaturan={"sampel": sampel, "sampel_coding": {
                                             "system": "http://snomed.info/sct", "code": snomed, "display": sampel,
                                         }}))
                order = PermintaanPenunjang(kunjungan_id=visit.id, peminta_id=peminta.id,
                                            jenis="laboratorium", kode_pemeriksaan=kode, pemeriksaan=nama)
                db.add(order)
                orders.append(order)
            await db.commit()
            return [item.id for item in orders]

    darah, urine = asyncio.run(seed())
    admin, dokter = client(), client()
    login(admin, "admin")
    login(dokter, "dokter")
    base = f"/penunjang/laboratorium/{darah}/spesimen"
    label = f"{base}/label?semua=true"
    id_darah, id_urine = f"SP-{darah}-1", f"SP-{urine}-1"
    token = csrf_of(admin, base)
    page = admin.get(base).text
    assert f'value="{id_darah}"' in page and 'value="258580003"' in page and id_urine in page
    preview = admin.get(label)
    assert preview.headers["cache-control"] == "no-store"
    assert all(value in preview.text for value in (id_darah, id_urine, "Darah utuh", "Urine"))
    assert "<svg" not in preview.text and "Cetak stiker" not in preview.text
    assert dokter.get(label).status_code == 403

    payload = {"csrf_token": token, "versi": 0, "aksi": "diambil", "spesimen_snomed": "122554006"}
    assert admin.post(base, data={**payload, "identitas": id_urine}).status_code == 422
    assert admin.post(base, data=payload).status_code == 303
    assert admin.post(base, data=payload).status_code == 409
    assert "<svg" not in admin.get(label).text
    assert f'data-identitas="{id_darah}"' in admin.get(base).text
    penerimaan = {"csrf_token": token, "versi": 1, "aksi": "diterima"}
    assert admin.post(base, data={**penerimaan, "barcode_dipindai": id_urine}).status_code == 422
    assert "<svg" not in admin.get(label).text
    assert admin.post(base, data={**penerimaan, "barcode_dipindai": id_darah}).status_code == 303
    diterima = admin.get(base).text
    assert "ID diverifikasi saat penerimaan" in diterima
    assert 'data-pindai-spesimen' in diterima
    worklist = "/rawat-jalan?tampilan=laboratorium"
    fragmen = "/rawat-jalan/tabel?tampilan=laboratorium"
    ditemukan = admin.get(f"{worklist}&id_spesimen={id_darah}&tahap_lab=mulai_proses")
    assert ditemukan.status_code == 200 and f'id="worklist-lab-{darah}"' in ditemukan.text
    assert f'id="worklist-lab-{urine}"' not in ditemukan.text and f"id_spesimen={id_darah}" in ditemukan.text
    kosong = admin.get(f"{fragmen}&id_spesimen=772609511309")
    assert kosong.status_code == 200 and "tidak ditemukan pada pesanan aktif" in kosong.text
    assert dokter.get(f"{fragmen}&id_spesimen={id_darah}").status_code == 403
    for istilah, jumlah in ((id_darah.lower(), 1), ("RM-000001", 2), (f"#{darah}", 1), ("Santoso Budi", 2)):
        hasil_cari = admin.get(fragmen, params={"tampilan": "laboratorium", "cari_lab": istilah})
        assert hasil_cari.status_code == 200 and hasil_cari.text.count('id="worklist-lab-') == jumlah
        assert f'id="worklist-lab-{darah}"' in hasil_cari.text
        assert f'Permintaan #{darah}' in hasil_cari.text and "cari_lab=" in hasil_cari.text
    assert admin.get(fragmen, params={"tampilan": "laboratorium", "cari_lab": id_darah, "tahap_lab": "isi_hasil"}).text.count('id="worklist-lab-') == 0
    assert dokter.get(fragmen, params={"tampilan": "laboratorium", "cari_lab": "Budi"}).status_code == 403
    siap = admin.get(label).text
    assert siap.count("<svg") == 1 and f'aria-label="Barcode {id_darah}"' in siap
    assert f"<strong>{id_darah}</strong>" in siap and "· Darah kapiler</span>" in siap and id_urine in siap
    assert "@page { size: 40mm 20mm; margin: 0; }" in siap
    assert "@page { size: 50mm 25mm; margin: 0; }" in admin.get(f"{label}&ukuran=pot").text
    assert "@page { size: 60mm 30mm; margin: 0; }" in admin.get(f"{label}&ukuran=wadah").text
    assert admin.get(f"{label}&ukuran=invalid").status_code == 422
    assert f'aria-label="Barcode {id_urine}"' not in siap
    assert admin.post(base, data={"csrf_token": token, "versi": 2, "aksi": "ditolak", "alasan": "Sampel uji"}).status_code == 303
    assert "<svg" not in admin.get(label).text
    assert admin.post(base, data={"csrf_token": token, "versi": 3, "aksi": "ulang"}).status_code == 303
    assert f'SP-{darah}-5' in admin.get(base).text


def test_master_laboratorium_menyimpan_tiga_tipe_tarif(env):
    from app.models import KatalogPemeriksaan, PanelLaboratorium, ParameterLaboratorium
    from app.services.laboratorium import panel_pesanan, persyaratan_spesimen

    admin = client()
    login(admin, "admin")
    master = "/fasilitas/parameter-laboratorium"
    token = csrf_of(admin, master)
    tunggal = {"csrf_token": token, "kode": "LAB-TUNGGAL", "nama": "Pemeriksaan sintetis tunggal",
               "tipe": "kuantitatif", "urutan": 7, "satuan": "unit", "metode": "Metode uji",
               "rujukan": "Rujukan uji", "pengerjaan": "rujuk", "loinc": "1234-5",
               "tarif": 20000, "daftarkan_pemeriksaan": "true", "sampel": "Sampel uji tunggal", "tat_menit": 35}
    assert admin.post(master, data=tunggal).status_code == 303
    assert admin.post(master, data={**tunggal, "kode": "INVALID", "loinc": "12345"}).status_code == 422
    item, = db_rows(env, select(ParameterLaboratorium).where(ParameterLaboratorium.kode == "LAB-TUNGGAL"))
    assert item.definisi["tarif"] == 20000 and item.definisi["pengerjaan"] == "rujuk"
    assert item.definisi["loinc"] == "1234-5"
    assert item.definisi["sampel"] == "Sampel uji tunggal" and item.definisi["tat_menit"] == 35
    assert db_rows(env, select(KatalogPemeriksaan).where(KatalogPemeriksaan.kode == "LAB-TUNGGAL"))

    umum = {"csrf_token": token, "lokasi_id": env["lokasi"], "kode_parameter": ["LAB-TUNGGAL"],
            "urutan_parameter": [""], "urutan_tampil": 25, "pengerjaan": "internal"}
    panel = f"{master}/panel"
    assert admin.post(panel, data={**umum, "kode_panel": "LAB-PAKET", "nama_panel": "Panel sintetis sekali tarif",
                                   "tipe_tagihan": "panel_tarif_tunggal", "tarif": 30000}).status_code == 303
    assert admin.post(master, data={**tunggal, "kode": "LAB-LIPID", "nama": "Lipid sintetis",
                                    "daftarkan_pemeriksaan": "false"}).status_code == 303
    per_item = {**umum, "kode_parameter": ["LAB-LIPID"], "kode_panel": "LAB-RINCI", "nama_panel": "Panel sintetis per parameter",
                "tipe_tagihan": "panel_tarif_per_parameter", "tarif_parameter": [27000],
                "sampel_snomed": "119364003", "tat_menit": 90}
    assert admin.post(panel, data={**per_item, "tarif_parameter": [""]}).status_code == 422
    assert admin.post(panel, data={**per_item, "tarif": 25000}).status_code == 422
    assert admin.post(panel, data={**per_item, "sampel_snomed": "99999"}).status_code == 422
    assert admin.post(panel, data=per_item).status_code == 303
    rows = db_rows(env, select(PanelLaboratorium).order_by(PanelLaboratorium.kode))
    assert rows[0].pengaturan["tarif"] == 30000 and "tarif" not in rows[0].parameter[0]
    assert rows[1].pengaturan["tarif"] is None and rows[1].parameter[0]["tarif"] == 27000
    assert rows[1].pengaturan["sampel"] == "Serum" and rows[1].pengaturan["tat_menit"] == 90
    assert rows[1].pengaturan["sampel_coding"] == {
        "system": "http://snomed.info/sct", "code": "119364003", "display": "Serum specimen",
    }

    html = admin.get(master).text
    kepala = html.split('<thead', 1)[1].split('</thead>', 1)[0]
    assert kepala.count('scope="col"') == 4 and ("Sampel &amp; TAT" in kepala or "Sampel & TAT" in kepala)
    assert all(teks in html for teks in ("Sampel uji tunggal", "Serum", "119364003", "35 menit", "90 menit", "LOINC"))
    assert all(teks in html for teks in ("Panel tarif tunggal", "Panel tarif per parameter", "Rujuk",
                                        "Rp 20.000", "Rp 27.000", "Rp 30.000"))
    editor = admin.get(master, params={"tambah": "parameter"}).text.split('<tr id="baris-editor-lab"', 1)[1].split("</tr>", 1)[0]
    assert editor.count("<td") == 4 and 'name="sampel_snomed"' in editor and 'name="tat_menit"' in editor

    async def cek_katalog():
        async with env["Session"]() as db:
            lokasi = await db.get(Lokasi, env["lokasi"])
            lokasi.tat_laboratorium_menit = 25
            satu = await panel_pesanan(db, lokasi, "LAB-TUNGGAL")
            panel = await panel_pesanan(db, lokasi, "LAB-RINCI")
            assert len(satu) == 1 and satu[0]["nama"] == "Pemeriksaan sintetis tunggal"
            assert panel[0]["nama"] == "Lipid sintetis"
            assert await persyaratan_spesimen(db, lokasi, "LAB-TUNGGAL") == ("Sampel uji tunggal", 35, None)
            assert await persyaratan_spesimen(db, lokasi, "LAB-PAKET") == ("", 25, None)
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=lokasi.id, unit_layanan_id=env["unit"], status="diperiksa")
            peminta = await db.scalar(select(User).where(User.username == "dokter"))
            db.add(visit)
            await db.flush()
            order = PermintaanPenunjang(kunjungan_id=visit.id, peminta_id=peminta.id, jenis="laboratorium",
                                        kode_pemeriksaan="LAB-RINCI", pemeriksaan="Panel sintetis per parameter")
            db.add(order)
            await db.commit()
            return order.id

    order_id = asyncio.run(cek_katalog())
    order_lama, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.id == order_id))
    kunjungan_id = order_lama.kunjungan_id
    pencarian = {"csrf_token": token, "jenis": "laboratorium", "kunjungan_id": kunjungan_id}
    api = "/penunjang/katalog"
    assert admin.post(api, data={**pencarian, "q": "LAB-TUNGGAL"}).json() == []
    assert admin.post(api, data={**pencarian, "q": "LAB-PAKET"}).json() == [
        {"kode": "LAB-PAKET", "nama": "Panel sintetis sekali tarif"},
    ]
    assert admin.post(f"/penunjang/kunjungan/{kunjungan_id}", data={
        **pencarian, "kode_pemeriksaan": "LAB-TUNGGAL",
        "pemeriksaan": "Pemeriksaan sintetis tunggal",
    }).status_code == 422
    assert admin.post(api, data={**pencarian, "q": "Lipid"}).json() == [
        {"kode": "LAB-LIPID", "nama": "Lipid sintetis"},
    ]
    order_url = f"/penunjang/kunjungan/{kunjungan_id}"
    assert admin.post(order_url, data={
        **pencarian, "kode_pemeriksaan": "LAB-LIPID", "pemeriksaan": "Lipid sintetis",
    }).status_code == 303
    from uuid import uuid4

    assert admin.post(f"{order_url}/soap", headers={"X-CSRF-Token": token}, json={
        "id_permintaan": str(uuid4()),
        "item": [{"jenis": "laboratorium", "kode": "LAB-LIPID", "nama": "Lipid sintetis"}],
    }).status_code == 201
    komponen = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.kode_pemeriksaan == "LAB-LIPID"))
    assert len(komponen) == 2
    assert all(item.konfigurasi_komponen_lab["tarif"] == 27000 for item in komponen)
    assert all(item.konfigurasi_komponen_lab["metode"] == "Metode uji" for item in komponen)
    assert admin.post(api, data={"csrf_token": token, "jenis": "laboratorium", "q": "Lipid"}).json() == []
    sampel = f"/penunjang/laboratorium/{order_id}/spesimen"
    info = admin.get(sampel).text
    editor = admin.get(master, params={"tambah": "parameter"}).text
    for kode, label in (("446952006", "Kerokan kulit"), ("258415003", "Sampel biopsi"),
                        ("119359002", "Sumsum tulang")):
        kandidat = admin.get("/penunjang/laboratorium/katalog-spesimen", params={"q": kode}).json()
        assert kandidat == [{"system": "http://snomed.info/sct", "code": kode, "label": label}]
    assert 'data-autocomplete-spesimen="aktual"' in info
    assert 'data-autocomplete-spesimen="master"' in editor
    assert "Serum" in info and "119364003" in info and "90 menit" in info
    identitas = {"csrf_token": token, "aksi": "diambil", "versi": 0, "identitas": "PANEL-SAMPEL"}
    assert admin.post(sampel, data={**identitas, "spesimen_snomed": "99999"}).status_code == 422
    assert admin.post(sampel, data={**identitas, "spesimen_snomed": "119361006"}).status_code == 303
    assert admin.post(sampel, data={"csrf_token": token, "aksi": "diterima", "versi": 1}).status_code == 303
    order, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.id == order_id))
    assert order.tat_target_menit == 90 and order.riwayat_spesimen[-1]["jenis"] == "Plasma"
    assert order.riwayat_spesimen[-1]["coding"] == {
        "system": "http://snomed.info/sct", "code": "119361006", "display": "Plasma specimen",
    }
    assert "SNOMED CT 119361006" in admin.get(sampel).text


def test_master_lab_hapus_item_baru_dan_nonaktifkan_item_berriwayat(env):
    from datetime import UTC, datetime

    from app.models import PanelLaboratorium, ParameterLaboratorium
    from app.services.laboratorium import panel_pesanan

    admin, dokter = client(), client()
    login(admin, "admin")
    login(dokter, "dokter")
    master = "/fasilitas/parameter-laboratorium"
    token = csrf_of(admin, master)
    for kode in ("LAB-HIST", "LAB-LEPAS", "LAB-ANGGOTA"):
        assert admin.post(master, data={"csrf_token": token, "kode": kode, "nama": kode,
            "tipe": "kuantitatif", "urutan": 10, "daftarkan_pemeriksaan": "true"}).status_code == 303
    assert admin.post(f"{master}/panel", data={"csrf_token": token, "kode_panel": "LAB-PAKET-HIST",
        "nama_panel": "Panel historis", "lokasi_id": env["lokasi"], "kode_parameter": ["LAB-ANGGOTA"],
        "urutan_parameter": [""]}).status_code == 303
    panel, = db_rows(env, select(PanelLaboratorium).where(PanelLaboratorium.kode == "LAB-PAKET-HIST"))
    ids = {item.kode: item.id for item in db_rows(env, select(ParameterLaboratorium))}
    historis = f"{master}/parameter/{ids['LAB-HIST']}/hapus"
    lepas = f"{master}/parameter/{ids['LAB-LEPAS']}/hapus"
    anggota = f"{master}/parameter/{ids['LAB-ANGGOTA']}/hapus"
    url_panel = f"{master}/panel/{panel.id}/hapus"
    assert dokter.get(lepas).status_code == 403
    assert admin.post(lepas, data={"aksi": "hapus"}).status_code == 403
    assert "masih dipakai panel aktif" in admin.get(anggota).text
    assert admin.post(anggota, data={"aksi": "hapus", "csrf_token": token}).status_code == 409
    assert admin.post(lepas, data={"aksi": "hapus", "csrf_token": token}).status_code == 303
    assert not db_rows(env, select(ParameterLaboratorium).where(ParameterLaboratorium.kode == "LAB-LEPAS"))

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            peminta = await db.scalar(select(User).where(User.username == "dokter"))
            db.add(visit)
            await db.flush()
            db.add_all([
                PermintaanPenunjang(kunjungan_id=visit.id, peminta_id=peminta.id, jenis="laboratorium",
                    kode_pemeriksaan="LAB-HIST", pemeriksaan="LAB-HIST", status="selesai", hasil="1",
                    hasil_oleh_id=peminta.id, hasil_at=datetime.now(UTC), hasil_terstruktur=[{"kode_master": "LAB-HIST", "nilai": "1"}]),
                PermintaanPenunjang(kunjungan_id=visit.id, peminta_id=peminta.id, jenis="laboratorium",
                    kode_pemeriksaan="LAB-PAKET-HIST", pemeriksaan="Panel historis", status="diproses"),
            ])
            await db.commit()
            return visit.id

    visit_id = asyncio.run(seed())
    assert "Nonaktifkan" in admin.get(historis).text
    assert admin.post(historis, data={"aksi": "hapus", "csrf_token": token}).status_code == 409
    for url in (historis, url_panel, anggota):
        assert admin.post(url, data={"aksi": "nonaktifkan", "csrf_token": token}).status_code == 303
    assert "Nonaktif" in admin.get(master).text
    assert admin.post("/penunjang/katalog", data={"csrf_token": token, "jenis": "laboratorium",
        "q": "LAB-", "kunjungan_id": visit_id}).json() == []
    assert admin.post(f"/penunjang/kunjungan/{visit_id}", data={"csrf_token": token, "jenis": "laboratorium",
        "pemeriksaan": "Panel historis", "kode_pemeriksaan": "LAB-PAKET-HIST"}).status_code == 422

    async def cek_riwayat():
        async with env["Session"]() as db:
            lokasi = await db.get(Lokasi, env["lokasi"])
            assert [item["nama"] for item in await panel_pesanan(db, lokasi, panel.kode)] == ["LAB-ANGGOTA"]
            item = await db.get(ParameterLaboratorium, ids["LAB-HIST"])
            assert not item.aktif
            order = await db.scalar(select(PermintaanPenunjang).where(PermintaanPenunjang.kode_pemeriksaan == "LAB-HIST"))
            assert order.hasil_terstruktur[0]["nilai"] == "1"

    asyncio.run(cek_riwayat())


def test_urutkan_parameter_master_mengubah_urutan_hasil_panel(env):
    from app.models import PanelLaboratorium, ParameterLaboratorium
    from app.services.laboratorium import parameter_panel_terurut

    admin, dokter = client(), client()
    login(admin, "admin")
    login(dokter, "dokter")
    master = "/fasilitas/parameter-laboratorium"
    token = csrf_of(admin, master)
    for kode in ("ANTA", "ANTB", "ANTC"):
        assert admin.post(master, data={
            "csrf_token": token, "kode": kode, "nama": kode, "urutan": 10,
            "tipe": "kuantitatif", "metode": f"Metode {kode}",
        }).status_code == 303
    panel_form = {
        "csrf_token": token, "lokasi_id": env["lokasi"], "kode_panel": "ANT-PANEL",
        "nama_panel": "Panel uji urutan", "kode_parameter": ["ANTA", "ANTB", "ANTC"],
        "urutan_parameter": ["", "", ""], "metode": "Metode panel lama",
    }
    assert admin.post(f"{master}/panel", data=panel_form).status_code == 303
    panel, = db_rows(env, select(PanelLaboratorium).where(PanelLaboratorium.kode == "ANT-PANEL"))
    assert "metode" not in panel.pengaturan
    editor_html = admin.get(master, params={"edit_panel": panel.id}).text
    assert "Metode panel" not in editor_html
    assert editor_html.count("data-anggota-panel>") == 4
    assert 'aria-label="Hapus dari panel"' in editor_html and 'aria-label="Simpan panel dan komponennya"' in editor_html
    html_panel = admin.get(master).text
    assert html_panel.count('data-komponen-panel="ANT-PANEL"') == 3
    assert f'data-induk-panel="panel-{panel.id}" hidden' in html_panel
    assert '<details class="mt-2" data-rincian-komponen-panel>' in html_panel
    assert admin.post(f"{master}/panel", data={
        **panel_form, "kode_panel": "ANT-PANEL-2", "nama_panel": "Panel uji kedua", "tarif": 25000,
    }).status_code == 303
    panels = db_rows(env, select(PanelLaboratorium).order_by(PanelLaboratorium.kode))
    ids = [item.id for item in panels]
    assert 'data-jenis-urut="panel"' in admin.get(master, params={"q": "Panel uji"}).text
    assert admin.post(f"{master}/urutan", data={
        "csrf_token": token, "jenis": "panel", "q": "Panel uji", "awal": ids, "baru": ids[::-1],
        "nomor": [item.pengaturan["urutan"] for item in panels],
    }).status_code == 303
    after = db_rows(env, select(PanelLaboratorium).order_by(PanelLaboratorium.pengaturan["urutan"].as_integer()))
    assert [item.id for item in after] == ids[::-1]
    assert after[0].pengaturan["tarif"] == 25000 and after[0].parameter == after[1].parameter
    items = db_rows(env, select(ParameterLaboratorium).order_by(
        ParameterLaboratorium.urutan, ParameterLaboratorium.kode, ParameterLaboratorium.id
    ))
    items = [item for item in items if item.kode in {"ANTA", "ANTB", "ANTC"}]
    awal = [item.id for item in items]
    payload = {"csrf_token": token, "awal": awal, "baru": awal[::-1], "nomor": [10, 10, 10]}
    assert "data-geser-parameter" in admin.get(master).text
    assert 'data-jenis-urut="parameter"' in admin.get(master, params={"q": "ANT"}).text
    assert dokter.post(f"{master}/urutan", data=payload).status_code == 403
    assert admin.post(f"{master}/urutan", data={**payload, "baru": [awal[0]] * 3}).status_code == 422
    assert admin.post(f"{master}/urutan", data=payload).status_code == 303
    assert admin.post(f"{master}/urutan", data=payload).status_code == 409

    async def cek_hasil():
        async with env["Session"]() as db:
            hasil = await parameter_panel_terurut(db, panel.parameter)
            assert [item["nama"] for item in hasil] == ["ANTC", "ANTB", "ANTA"]
            assert [item["metode"] for item in hasil] == ["Metode ANTC", "Metode ANTB", "Metode ANTA"]

    asyncio.run(cek_hasil())
    assert admin.post(f"{master}/panel", data={
        **panel_form, "id_panel": panel.id, "urutan_tampil": 20,
        "kode_parameter": ["ANTB", "ANTA"], "urutan_parameter": ["10", "20"],
    }).status_code == 303
    panel, = db_rows(env, select(PanelLaboratorium).where(PanelLaboratorium.kode == "ANT-PANEL"))
    assert panel.parameter == [{"kode_master": "ANTB", "urutan": 10}, {"kode_master": "ANTA", "urutan": 20}]
    assert admin.get(master).text.count('data-komponen-panel="ANT-PANEL"') == 2
    assert admin.get(master).text.count('data-form-urutan') == 1
    parameter_baru = db_rows(env, select(ParameterLaboratorium).where(
        ParameterLaboratorium.kode.in_(("ANTA", "ANTB", "ANTC")),
    ).order_by(ParameterLaboratorium.urutan))
    panel_baru = db_rows(env, select(PanelLaboratorium).order_by(
        PanelLaboratorium.pengaturan["urutan"].as_integer(),
    ))
    id_parameter = [item.id for item in parameter_baru]
    id_panel = [item.id for item in panel_baru]
    gabungan = {
        "csrf_token": token, "awal": id_parameter, "baru": id_parameter[::-1],
        "nomor": [item.urutan for item in parameter_baru],
        "awal_panel": id_panel, "baru_panel": id_panel[::-1],
        "nomor_panel": [item.pengaturan["urutan"] for item in panel_baru],
    }
    assert admin.post(f"{master}/urutan", data={**gabungan, "nomor_panel": [999, 1000]}).status_code == 409
    assert admin.post(f"{master}/urutan", data=gabungan).status_code == 303
    assert [item.id for item in db_rows(env, select(PanelLaboratorium).order_by(
        PanelLaboratorium.pengaturan["urutan"].as_integer(),
    ))] == id_panel[::-1]
    assert [item.id for item in db_rows(env, select(ParameterLaboratorium).where(
        ParameterLaboratorium.id.in_(id_parameter),
    ).order_by(ParameterLaboratorium.urutan))] == id_parameter[::-1]


def test_impor_katalog_spesimen_dan_autocomplete(env, monkeypatch, tmp_path):
    from zipfile import ZipFile
    from app.services import impor_spesimen

    monkeypatch.setattr(impor_spesimen, "AsyncSessionLocal", env["Session"])
    snapshot = tmp_path / "snapshot.zip"
    with ZipFile(snapshot, "w") as arsip:
        arsip.writestr("Snapshot/sct2_Concept_Snapshot_INT.txt",
                       "id\tactive\n123038009\t1\n111111111\t1\n222222222\t1\n333333333\t0\n")
        arsip.writestr("Snapshot/sct2_Relationship_Snapshot_INT.txt",
                       "active\ttypeId\tcharacteristicTypeId\tsourceId\tdestinationId\n"
                       "1\t116680003\t900000000000011006\t111111111\t123038009\n"
                       "1\t116680003\t900000000000011006\t333333333\t123038009\n")
        arsip.writestr("Snapshot/sct2_Description_Snapshot-en_INT.txt",
                       "active\ttypeId\tlanguageCode\tconceptId\tterm\n"
                       "1\t900000000000003001\ten\t111111111\tSpecimen synthetic (specimen)\n"
                       "1\t900000000000003001\ten\t222222222\tUnrelated concept\n")
    parts = tmp_path / "loinc-release.zip"
    with ZipFile(parts, "w") as arsip:
        arsip.writestr("AccessoryFiles/PanelsAndForms/Loinc.csv", "kode_panel\n")
        arsip.writestr("LoincTable/Loinc.csv", "LOINC_NUM,CLASSTYPE,STATUS,LONG_COMMON_NAME,COMPONENT,SHORTNAME,RELATEDNAMES2,PanelType\n1234-5,1,ACTIVE,Glucose in Blood,Glucose,Glu,,\n1234-6,2,ACTIVE,Synthetic image,Image,Img,,\n")
        arsip.writestr("PartFile/Part.csv", "PartNumber,PartTypeName,PartName,PartDisplayName,Status\n"
                       "LP9000-1,SYSTEM,synthetic,Synthetic system,ACTIVE\n"
                       "LP9000-2,SYSTEM,synthetic,Synthetic image,ACTIVE\n")
        arsip.writestr("PartFile/LoincPartLink_Primary.csv", "LoincNumber,PartNumber,PartTypeName\n"
                       "1234-5,LP9000-1,SYSTEM\n1234-6,LP9000-2,SYSTEM\n")
    asyncio.run(impor_spesimen.impor_spesimen(snapshot, "snomed", "RF2-uji"))
    asyncio.run(impor_spesimen.impor_spesimen(parts, "loinc", "LOINC-uji"))

    admin, dokter = client(), client()
    login(admin, "admin")
    login(dokter, "dokter")
    loinc_api = "/penunjang/laboratorium/katalog-loinc"
    assert dokter.get(loinc_api, params={"q": "gula darah"}).status_code == 403
    assert admin.get(loinc_api, params={"q": "gula darah"}).json() == [
        {"kode": "1234-5", "nama": "Glucose in Blood"}
    ]
    assert admin.get(loinc_api, params={"q": "1234-6"}).json() == []
    api = "/penunjang/laboratorium/katalog-spesimen"
    assert dokter.get(api, params={"q": "synthetic"}).status_code == 403
    response = admin.get(api, params={"q": "synthetic", "mode": "master", "loinc": "1234-5"})
    assert response.headers["cache-control"] == "no-store"
    assert {item["code"] for item in response.json()} == {"111111111", "LP9000-1"}
    assert admin.get(api, params={"q": "LP9000-1", "mode": "master"}).json() == []
    assert admin.get(api, params={"q": "LP9000-1", "loinc": "1234-5"}).json() == []
    assert admin.get(api, params={"q": "LP9000-2", "mode": "master", "loinc": "1234-6"}).json() == []
    assert admin.get(api, params={"q": "111111111"}).json() == [
        {"system": "http://snomed.info/sct", "code": "111111111", "label": "Specimen synthetic"}
    ]
    token = csrf_of(admin, "/fasilitas")
    response = admin.post("/fasilitas/parameter-laboratorium", data={
        "csrf_token": token, "kode": "LOINC-UJI", "nama": "Uji Sistem LOINC", "urutan": 1,
        "tipe": "kualitatif", "sampel_snomed": "LP9000-1", "sampel_sistem": "http://loinc.org", "loinc": "1234-5",
    })
    assert response.status_code == 303


def test_batas_rujukan_kuantitatif_berbeda_dari_batas_kritis():
    from fastapi import HTTPException
    from starlette.datastructures import FormData
    from types import SimpleNamespace

    from app.services.laboratorium import (
        aturan_rujukan_form, definisi_parameter, hasil_parameter, panel_dengan_rujukan, teks_rujukan_lab,
    )

    panel = {**definisi_parameter("Parameter uji", bawah="2", atas="9", tipe="kuantitatif", ll="4", ul="7"),
             "urutan": 10}
    with pytest.raises(HTTPException):
        definisi_parameter("Parameter uji", tipe="kualitatif", ll="4")
    with pytest.raises(HTTPException):
        definisi_parameter("Parameter uji", tipe="kuantitatif", ll="8", ul="7")
    assert teks_rujukan_lab(panel) == "4–7"

    def hasil(nilai, definisi=panel):
        form = FormData({"parameter_hasil": "Parameter uji", "nilai_hasil": nilai,
                         "satuan_hasil": "", "rujukan_hasil": "", "catatan_hasil": ""})
        return hasil_parameter(form, [definisi])[0]

    assert hasil("3")["di_luar_rujukan"] == "rendah" and not hasil("3")["kritis"]
    assert hasil("8")["di_luar_rujukan"] == "tinggi" and not hasil("8")["kritis"]
    assert "di_luar_rujukan" not in hasil("4") and "di_luar_rujukan" not in hasil("7")
    assert hasil("1")["kritis"] and hasil("10")["kritis"]
    assert hasil("3")["batas"] == {"ll": "4", "ul": "7", "bawah": "2", "atas": "9"}
    variasi = aturan_rujukan_form(FormData({
        "variasi_kelamin": "P", "variasi_satuan": "", "variasi_minimum": "", "variasi_maksimum": "",
        "variasi_nilai": "", "variasi_ll": "3", "variasi_ul": "6",
    }), "kuantitatif", "2", "9")
    pasien = SimpleNamespace(tanggal_lahir=None, jenis_kelamin="P")
    sesuai, = panel_dengan_rujukan([{**panel, "variasi_rujukan": True, "aturan_rujukan": variasi}],
                                  pasien, date(2026, 12, 30))
    assert hasil("3", sesuai)["rujukan"] == "3–6" and "di_luar_rujukan" not in hasil("3", sesuai)
    assert hasil("1", sesuai)["kritis"]
    aturan_umur = aturan_rujukan_form(FormData({
        "variasi_kelamin": "*", "variasi_satuan": "tahun", "variasi_minimum": "0", "variasi_maksimum": "10",
        "variasi_nilai": "", "variasi_ll": "3", "variasi_ul": "6",
        "variasi_bawah": "1", "variasi_atas": "8",
    }), "kuantitatif", mode="umur")
    pasien.tanggal_lahir = date(2020, 1, 1)
    sesuai, = panel_dengan_rujukan([{**panel, "variasi_rujukan": True, "aturan_rujukan": aturan_umur}],
                                  pasien, date(2026, 12, 30))
    assert not hasil("1,5", sesuai)["kritis"] and hasil("9", sesuai)["kritis"]
    normal = {**definisi_parameter("Parameter uji", rujukan="Kuning", tipe="deskriptif", tampilan="ringkas"),
              "rujukan_kategori": True, "urutan": 10}
    assert "di_luar_rujukan" not in hasil("kuning", normal)
    assert hasil("Keruh", normal)["di_luar_rujukan"] == "di luar nilai normal"
    assert not hasil("Keruh", normal)["kritis"]


def test_rujukan_laboratorium_memilih_usia_dan_jenis_kelamin():
    from datetime import date
    from types import SimpleNamespace
    from app.services.laboratorium import aturan_rujukan, panel_dengan_rujukan

    aturan = aturan_rujukan(
        "P|tahun|1||Tahun P\nL|bulan|1|12|Bulan L\n*|hari|0|31|Hari umum"
    )
    lahir = date(2025, 1, 31)
    panel = [{"rujukan": "Umum", "variasi_rujukan": True, "aturan_rujukan": aturan}]
    assert panel_dengan_rujukan(panel, SimpleNamespace(tanggal_lahir=lahir, jenis_kelamin="L"), date(2025, 2, 28))[0]["rujukan"] == "Bulan L"
    assert panel_dengan_rujukan(panel, SimpleNamespace(tanggal_lahir=lahir, jenis_kelamin="P"), date(2025, 2, 28))[0]["rujukan"] == "Hari umum"
    assert panel_dengan_rujukan(panel, SimpleNamespace(tanggal_lahir=lahir, jenis_kelamin="P"), date(2026, 1, 31))[0]["rujukan"] == "Tahun P"
    hasil = panel_dengan_rujukan(panel, SimpleNamespace(tanggal_lahir=None, jenis_kelamin=None), date(2026, 1, 31))[0]
    assert hasil["rujukan"] == "Umum" and hasil["sumber_rujukan"]["data_terbatas"]
    assert panel_dengan_rujukan([{**panel[0], "variasi_rujukan": False}],
                               SimpleNamespace(tanggal_lahir=lahir, jenis_kelamin="P"), date(2026, 1, 31))[0]["rujukan"] == "Umum"


def test_worklist_laboratorium_memisahkan_pesanan_dan_membatasi_cakupan(env, monkeypatch):
    from app.database import settings
    from app.models import AksesUnitPetugas, AdmisiRawatInap, TempatTidur

    async def seed():
        async with env["Session"]() as db:
            lokasi = await db.get(Lokasi, env["lokasi"])
            lokasi_lain = Lokasi(organisasi_id=lokasi.organisasi_id, kode="NONLAB", nama="Lokasi nonaktif",
                                 aktif_laboratorium=False)
            bangsal = UnitLayanan(lokasi_id=lokasi.id, kode="INAPLAB", nama="Bangsal Worklist", jenis="rawat_inap")
            lab = User(username="lab-worklist", nama_lengkap="Petugas Worklist", role=Role.LABORATORIUM,
                       password_hash=auth.hash_password(PW))
            db.add_all([lokasi_lain, bangsal, lab])
            await db.flush()
            unit_lain = UnitLayanan(lokasi_id=lokasi_lain.id, kode="POLINONLAB", nama="Poli nonaktif")
            bed = TempatTidur(unit_id=bangsal.id, kode="BED-LAB")
            db.add_all([unit_lain, bed, AksesUnitPetugas(user_id=lab.id, unit_layanan_id=bangsal.id)])
            await db.flush()
            inap = Kunjungan(pasien_id=env["p1"], lokasi_id=lokasi.id, unit_layanan_id=bangsal.id,
                             jenis="rawat_inap", kelas_encounter="IMP", status="diperiksa")
            luar = Kunjungan(pasien_id=env["p2"], lokasi_id=lokasi.id, unit_layanan_id=env["unit"], status="diperiksa")
            nonaktif = Kunjungan(pasien_id=env["p2"], lokasi_id=lokasi_lain.id, unit_layanan_id=unit_lain.id, status="diperiksa")
            peminta = await db.scalar(select(User).where(User.username == "dokter"))
            db.add_all([inap, luar, nonaktif])
            await db.flush()
            db.add(AdmisiRawatInap(kunjungan_id=inap.id, pasien_id=inap.pasien_id, tempat_tidur_id=bed.id))
            orders = [PermintaanPenunjang(kunjungan_id=inap.id, peminta_id=peminta.id,
                                         jenis="laboratorium", pemeriksaan=f"Uji independen {nomor}")
                      for nomor in range(1, 52)]
            db.add_all(orders + [
                PermintaanPenunjang(kunjungan_id=luar.id, peminta_id=peminta.id, jenis="laboratorium", pemeriksaan="Di luar unit"),
                PermintaanPenunjang(kunjungan_id=nonaktif.id, peminta_id=peminta.id, jenis="laboratorium", pemeriksaan="Layanan nonaktif"),
                PermintaanPenunjang(kunjungan_id=inap.id, peminta_id=peminta.id, jenis="radiologi", pemeriksaan="Bukan worklist lab"),
            ])
            await db.commit()
            return bangsal.id, lokasi_lain.id, orders[0].id, orders[1].id, orders[-1].id

    unit, lokasi_nonaktif, pertama, kedua, terakhir = asyncio.run(seed())
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    lab, admin, dokter = client(), client(), client()
    assert login(lab, "lab-worklist").headers["location"] == "/rawat-jalan?tampilan=laboratorium"
    login(admin, "admin")
    login(dokter, "dokter")
    path = "/rawat-jalan?tampilan=laboratorium"
    fragmen = "/rawat-jalan/tabel?tampilan=laboratorium"
    page = lab.get(f"{path}&lokasi_id=0&unit_id={unit}")
    assert page.status_code == 200
    assert 'aria-controls="workspace-sidebar-content" aria-expanded="true"' in page.text
    assert 'aria-controls="workspace-right-content" aria-expanded="false"' in page.text
    assert page.text.count('id="worklist-lab-') == 50
    assert "51 pesanan laboratorium aktif" in page.text and "BED-LAB" in page.text
    assert "Di luar unit" not in page.text and "Bukan worklist lab" not in page.text
    next_page = lab.get(f"{fragmen}&unit_id={unit}&halaman=2").text
    assert f'id="worklist-lab-{terakhir}"' in next_page and f'id="worklist-lab-{pertama}"' not in next_page
    assert lab.get(f"{fragmen}&unit_id={env['unit']}").status_code == 404
    assert admin.get(f"{fragmen}&lokasi_id={lokasi_nonaktif}").status_code == 404
    assert "Layanan nonaktif" not in admin.get(path).text
    assert dokter.get(fragmen).status_code == 403 and lab.get("/rawat-jalan").status_code == 403

    csrf = csrf_of(lab, path)
    proses = f"/penunjang/laboratorium/{pertama}/status"
    assert lab.post(proses, data={"csrf_token": csrf, "status": "diproses"}).status_code == 303
    assert f"/penunjang/laboratorium/{pertama}/hasil" in lab.get(fragmen).text
    siap = lab.get(f"{fragmen}&unit_id={unit}&tahap_lab=isi_hasil")
    assert siap.status_code == 200 and siap.text.count('id="worklist-lab-') == 1
    assert f'id="worklist-lab-{pertama}"' in siap.text and "tahap_lab=isi_hasil" in siap.text
    gabungan = lab.get(f"{fragmen}&unit_id={unit}&tahap_lab=isi_hasil&tat=lewat")
    assert gabungan.status_code == 200 and 'id="worklist-lab-' not in gabungan.text
    assert lab.get(f"{fragmen}&unit_id={env['unit']}&tahap_lab=isi_hasil").status_code == 404
    assert lab.get(f"{path}&tahap_lab=semua").status_code == 200
    assert lab.post(proses, data={"csrf_token": csrf, "status": "selesai", "hasil": "Hasil uji"}).status_code == 303
    sesudah = lab.get(fragmen).text
    assert f'id="worklist-lab-{pertama}"' not in sesudah and f'id="worklist-lab-{kedua}"' in sesudah
    assert f'id="pesanan-{pertama}"' in lab.get("/penunjang/laboratorium?riwayat=true").text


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

    amend = f"{queue}/{lab_order.id}/amendemen"
    assert amend in lab.get(f"{queue}?riwayat=true").text
    assert "Terbitkan amendemen" in lab.get(amend).text
    assert clinician.get(amend).status_code == 403
    assert lab.get(f"/penunjang/radiologi/{rad_order.id}/amendemen").status_code == 403
    payload = {"csrf_token": lab_token, "hasil": "Hasil koreksi sintetis", "alasan": "Koreksi ketik", "versi_awal": 0}
    assert lab.post(amend, data={**payload, "alasan": " "}).status_code == 422
    assert lab.post(amend, data=payload).status_code == 303
    assert lab.post(amend, data={**payload, "hasil": "Versi usang"}).status_code == 409
    correction, = db_rows(env, select(AmendemenHasilPenunjang))
    assert correction.petugas_id == lab_id and correction.alasan == "Koreksi ketik"
    stored, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.id == lab_order.id))
    assert stored.hasil == report and stored.status == "selesai"
    page = admin.get(workspace).text
    assert "Hasil berlaku · Amendemen" in page and "Versi sebelumnya" in page
    assert page.index("Hasil koreksi sintetis") < page.index("Hasil sintetis &lt;uji&gt;")
    assert "Koreksi ketik" in page
    assert len(db_rows(env, select(AuditLog).where(AuditLog.entitas == "amendemen_hasil_penunjang",
                                                   AuditLog.aksi == "amend"))) == 1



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
    riwayat_stok = farmasi.get(f"{stok_url}/{stok.id}/mutasi").text
    assert "4 → 3 unit" in riwayat_stok
    penyerahan_awal = next(m for m in mutasi if m.resep_id and m.perubahan == -4)
    retur_url = f"{stok_url}/{stok.id}/mutasi/{penyerahan_awal.id}/retur"
    assert retur_url in riwayat_stok
    assert dokter.get(retur_url).status_code == 403
    assert farmasi.get(retur_url).status_code == 200
    retur = {"csrf_token": stok_token, "jumlah": 2, "alasan": "Alasan retur sintetis", "id_permintaan": str(uuid4())}
    assert farmasi.post(retur_url, data={**retur, "jumlah": 5}).status_code == 409
    assert farmasi.post(retur_url, data=retur).status_code == 303
    assert farmasi.post(retur_url, data=retur).status_code == 303
    assert farmasi.post(retur_url, data={**retur, "jumlah": 3, "id_permintaan": str(uuid4())}).status_code == 409
    retur_akhir = {**retur, "id_permintaan": str(uuid4())}
    assert farmasi.post(retur_url, data=retur_akhir).status_code == 303
    assert farmasi.post(retur_url, data={**retur, "jumlah": 1, "id_permintaan": str(uuid4())}).status_code == 409
    assert len(db_rows(env, select(ReturObat))) == 2
    assert db_rows(env, select(StokObat))[0].saldo == 3
    assert db_rows(env, select(Resep))[0].status == "diserahkan"
    assert "Diretur 4 unit" in admin.get(workspace).text
    assert "Alasan retur sintetis" in farmasi.get(retur_url).text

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


def test_impor_kfa_persists_only_new_catalog_items(env, monkeypatch):
    from pydantic import SecretStr
    from app import cli

    async def seed():
        async with env["Session"]() as db:
            db.add(KatalogObat(kode="92000001", nama="Nama lokal"))
            await db.flush()
            db.add(StokObat(unit_id=env["unit"], kode_obat="92000001", satuan="tablet", saldo=7))
            await db.commit()

    asyncio.run(seed())
    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])
    monkeypatch.setattr(cli.settings, "satusehat_client_id", SecretStr("sintetis"))
    monkeypatch.setattr(cli.settings, "satusehat_client_secret", SecretStr("sintetis"))
    monkeypatch.setattr(cli, "ambil_katalog_obat", lambda *_: ({"92000001": "Nama KFA", "93000001": "Produk baru"}, 0))
    asyncio.run(cli.impor_kfa_obat(dry_run=True))
    assert len(db_rows(env, select(KatalogObat))) == 1
    asyncio.run(cli.impor_kfa_obat(dry_run=False))
    asyncio.run(cli.impor_kfa_obat(dry_run=False))
    assert {obat.kode: obat.nama for obat in db_rows(env, select(KatalogObat))} == {
        "92000001": "Nama lokal", "93000001": "Produk baru",
    }
    stok, = db_rows(env, select(StokObat))
    assert stok.satuan == "tablet" and stok.saldo == 7


def test_stok_resep_soaps_filters_form_strength_and_location(env):
    async def seed():
        async with env["Session"]() as db:
            lokasi_lain = Lokasi(organisasi_id=1, kode="LAIN", nama="Lokasi lain")
            db.add(lokasi_lain)
            await db.flush()
            unit_lain = UnitLayanan(lokasi_id=lokasi_lain.id, kode="F-LAIN", nama="Unit stok lain")
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            daftar = [
                ("T500", "Paracetamol 500 mg", "Tablet"),
                ("K500", "Paracetamol 500 mg kapsul", "kapsul"),
                ("T50", "Paracetamol 50 mg", "tablet"),
                ("KOM", "Paracetamol 500 mg + bahan lain", "tablet"),
                ("LUAR", "Paracetamol 500 mg kaplet", "kaplet"),
            ]
            db.add_all([visit, unit_lain, *(KatalogObat(kode=kode, nama=nama) for kode, nama, _ in daftar)])
            await db.flush()
            db.add_all([StokObat(unit_id=unit_lain.id if kode == "LUAR" else env["unit"],
                                 kode_obat=kode, satuan=satuan) for kode, _, satuan in daftar])
            await db.commit()
            return visit.id

    visit = asyncio.run(seed())
    dokter, loket = client(), client()
    login(dokter, "dokter")
    login(loket, "loket")
    url = f"/farmasi/kunjungan/{visit}/stok-obat"
    token = csrf_of(dokter, "/rawat-jalan")
    assert dokter.post(url, data={"q": "Paracetamol"}).status_code == 403
    assert loket.post(url, data={"csrf_token": csrf_of(loket, "/rawat-jalan"), "q": "Paracetamol"}).status_code == 403
    data = {"csrf_token": token, "q": "Paracetamol tab mg 500"}
    rows = dokter.post(url, data=data).json()
    assert [row for row in rows if row["tepat"]] == [
        {"kode": "T500", "nama": "Paracetamol 500 mg", "satuan": "tablet", "tepat": True},
    ]
    rows = dokter.post(url, data={**data, "q": "Paracetamol 500 mg"}).json()
    assert {row["kode"] for row in rows} == {"T500", "K500", "KOM"}
    assert {row["kode"] for row in rows if row["tepat"]} == {"T500", "K500"}
    assert dokter.post(url, data={**data, "q": "Paracetamol 1000 mg"}).json() == []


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


def test_katalog_pemeriksaan_scopes_codes_and_preserves_order_names(env, monkeypatch, tmp_path):
    from app import cli

    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            db.add(visit)
            await db.commit()
            return visit.id

    visit_id = asyncio.run(seed())
    csv = tmp_path / "katalog.csv"
    csv.write_text("kode,nama\nUJI-01,Pemeriksaan lab sintetis\n", encoding="utf-8")
    asyncio.run(cli.impor_pemeriksaan(str(csv), "laboratorium"))
    csv.write_text("kode,nama\nUJI-01,Pemeriksaan radiologi sintetis\nUJI-02,Radiologi lain\n", encoding="utf-8")
    asyncio.run(cli.impor_pemeriksaan(str(csv), "radiologi"))

    doctor = client()
    login(doctor, "dokter")
    url = "/penunjang/katalog"
    assert doctor.post(url, data={"jenis": "laboratorium", "q": "uji-01"}).status_code == 403
    token = csrf_of(doctor, "/rawat-jalan")
    result = doctor.post(url, data={"csrf_token": token, "jenis": "laboratorium", "q": "uji-01"})
    assert result.headers["cache-control"] == "no-store"
    assert result.json() == [{"kode": "UJI-01", "nama": "Pemeriksaan lab sintetis"}]
    assert doctor.post(url, data={"csrf_token": token, "jenis": "radiologi", "q": "lain"}).json() == [
        {"kode": "UJI-02", "nama": "Radiologi lain"},
    ]
    order_url = f"/penunjang/kunjungan/{visit_id}"
    data = {"csrf_token": token, "jenis": "laboratorium", "pemeriksaan": "Pemeriksaan lab sintetis",
            "kode_pemeriksaan": "UJI-01"}
    assert doctor.post(order_url, data={**data, "kode_pemeriksaan": "UJI-02"}).status_code == 422
    assert doctor.post(order_url, data={**data, "jenis": "radiologi"}).status_code == 409
    assert doctor.post(order_url, data=data).status_code == 303
    csv.write_text("kode,nama\nuji-01,Nama baru katalog\n", encoding="utf-8")
    asyncio.run(cli.impor_pemeriksaan(str(csv), "laboratorium"))
    assert doctor.post(order_url, data=data).status_code == 409
    item, = db_rows(env, select(PermintaanPenunjang))
    assert (item.kode_pemeriksaan, item.pemeriksaan) == ("UJI-01", "Pemeriksaan lab sintetis")
    html = doctor.get(f"/pasien/{env['p1']}?kunjungan_id={visit_id}").text
    assert "UJI-01" in html and "Pemeriksaan lab sintetis" in html


def test_kirim_tag_penunjang_soap_ke_kedua_layanan(env):
    from uuid import uuid4

    from app.models import KatalogPemeriksaan

    async def seed():
        async with env["Session"]() as db:
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"],
                              unit_layanan_id=env["unit"], status="diperiksa")
            db.add_all([
                visit,
                KatalogPemeriksaan(jenis="laboratorium", kode="LAB-01", nama="Lab sintetis"),
                KatalogPemeriksaan(jenis="radiologi", kode="RAD-01", nama="Radiologi sintetis"),
            ])
            await db.commit()
            return visit.id

    visit = asyncio.run(seed())
    doctor = client()
    login(doctor, "dokter")
    workspace = f"/pasien/{env['p1']}?kunjungan_id={visit}"
    token = csrf_of(doctor, workspace)
    headers = {"X-CSRF-Token": token}
    lab = {"jenis": "laboratorium", "kode": "LAB-01", "nama": "Lab sintetis",
           "keterangan": "Catatan lab uji", "informasi_klinis": "Informasi lab uji"}
    rad = {"jenis": "radiologi", "kode": "RAD-01", "nama": "Radiologi sintetis",
           "keterangan": "Catatan radiologi uji", "informasi_klinis": "Informasi radiologi uji"}
    payload = {"id_permintaan": str(uuid4()), "item": [lab, rad]}
    url = f"/penunjang/kunjungan/{visit}/soap"
    assert doctor.post(url, json=payload).status_code == 403
    awal = doctor.post("/penunjang/katalog", data={"jenis": "laboratorium", "q": ""}, headers=headers)
    assert awal.status_code == 200 and awal.json() == [{"kode": "LAB-01", "nama": "Lab sintetis"}]
    invalid = {**payload, "item": [lab, {**rad, "nama": "Nama usang"}]}
    assert doctor.post(url, json=invalid, headers=headers).status_code == 409
    assert not db_rows(env, select(PermintaanPenunjang))
    assert doctor.post(url, json=payload, headers=headers).status_code == 201
    assert doctor.post(url, json=payload, headers=headers).status_code == 200
    assert doctor.post(url, json={**payload, "item": [lab]}, headers=headers).status_code == 409
    rows = db_rows(env, select(PermintaanPenunjang).order_by(PermintaanPenunjang.id))
    assert [(r.jenis, r.kode_pemeriksaan, r.keterangan, r.informasi_klinis) for r in rows] == [
        ("laboratorium", "LAB-01", "Catatan lab uji", "Informasi lab uji"),
        ("radiologi", "RAD-01", "Catatan radiologi uji", "Informasi radiologi uji"),
    ]
    admin = client()
    login(admin, "admin")
    queue = admin.get("/penunjang/laboratorium").text
    assert "Informasi lab uji" in queue and "Informasi radiologi uji" not in queue
    assert "Informasi radiologi uji" in admin.get("/penunjang/radiologi").text


def test_order_soap_igd_tetap_terpantau_setelah_kunjungan_selesai(env, monkeypatch):
    from uuid import uuid4

    from app.database import settings
    from app.models import KatalogPemeriksaan

    async def seed():
        async with env["Session"]() as db:
            unit = UnitLayanan(lokasi_id=env["lokasi"], kode="IGD", nama="IGD Uji", jenis="igd")
            db.add(unit)
            await db.flush()
            visit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=unit.id,
                              jenis="igd", poli=unit.nama, status="diperiksa")
            db.add_all([
                visit,
                KatalogPemeriksaan(jenis="laboratorium", kode="LAB-IGD", nama="Lab sintetis IGD"),
                KatalogPemeriksaan(jenis="radiologi", kode="RAD-IGD", nama="Radiologi sintetis IGD"),
            ])
            await db.commit()
            return visit.id, unit.id

    visit, unit_id = asyncio.run(seed())
    dokter, admin = client(), client()
    login(dokter, "dokter")
    login(admin, "admin")
    detail = f"/pasien/{env['p1']}?kunjungan_id={visit}"
    token = csrf_of(dokter, "/rawat-jalan")
    headers = {"X-CSRF-Token": token}
    resep_url = f"/farmasi/kunjungan/{visit}/resep/batch"
    order_url = f"/penunjang/kunjungan/{visit}/soap"
    resep = {"id_permintaan": str(uuid4()), "item": [
        {"obat": "Obat IGD A", "aturan_pakai": "Instruksi uji", "jumlah": 1, "satuan": "unit"},
        {"obat": "Obat IGD B", "aturan_pakai": "Instruksi uji", "jumlah": 2, "satuan": "unit"},
    ]}
    pemeriksaan = {"id_permintaan": str(uuid4()), "item": [
        {"jenis": "laboratorium", "kode": "LAB-IGD", "nama": "Lab sintetis IGD"},
        {"jenis": "radiologi", "kode": "RAD-IGD", "nama": "Radiologi sintetis IGD"},
    ]}
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert dokter.post(resep_url, json=resep, headers=headers).status_code == 404
    assert dokter.post(order_url, json=pemeriksaan, headers=headers).status_code == 404
    dokter_id, = db_rows(env, select(User.id).where(User.username == "dokter"))
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": csrf_of(admin, "/fasilitas"), "user_id": dokter_id, "unit_id": unit_id, "aktif": "true",
    }).status_code == 303
    workspace = dokter.get(detail).text
    assert 'id="tray-resep-soap"' in workspace and 'id="tray-penunjang-soap"' in workspace
    assert dokter.post(resep_url, json=resep, headers=headers).status_code == 201
    assert dokter.post(order_url, json=pemeriksaan, headers=headers).status_code == 201
    assert dokter.post(resep_url, json=resep, headers=headers).status_code == 200
    assert dokter.post(order_url, json=pemeriksaan, headers=headers).status_code == 200
    farmasi = admin.get("/farmasi").text
    assert "Obat IGD A" in farmasi and "Obat IGD B" in farmasi
    assert "Lab sintetis IGD" in admin.get("/penunjang/laboratorium").text
    assert "Radiologi sintetis IGD" in admin.get("/penunjang/radiologi").text

    assert dokter.post("/simpan-soap", data={
        "csrf_token": token, "pasien_id": env["p1"], "kunjungan_id": visit, "soap_data": json.dumps(DOC),
    }).status_code == 303
    assert dokter.post(f"/rawat-jalan/{visit}/selesai", data={"csrf_token": token, "disposisi": "pulang"}).status_code == 303
    for layanan in ("farmasi", "laboratorium", "radiologi"):
        queue = dokter.get("/rawat-jalan/tabel", params={"pekerjaan": layanan}).text
        assert f'id="antrean-kunjungan-{visit}"' in queue and "Penunjang berlangsung" in queue
    assert dokter.post(resep_url, json={**resep, "id_permintaan": str(uuid4())}, headers=headers).status_code == 409
    assert dokter.post(order_url, json={**pemeriksaan, "id_permintaan": str(uuid4())}, headers=headers).status_code == 409


def test_profil_fasilitas_gates_new_orders_by_location_and_preserves_existing_work(env, monkeypatch):
    from uuid import uuid4

    async def seed():
        async with env["Session"]() as db:
            second = Lokasi(organisasi_id=1, kode="KEDUA", nama="Lokasi Kedua")
            db.add(second)
            await db.flush()
            clinic = UnitLayanan(lokasi_id=second.id, kode="UMUM", nama="Poli Lokasi Kedua")
            db.add(clinic)
            await db.flush()
            visits = [
                Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=env["unit"], status="diperiksa"),
                Kunjungan(pasien_id=env["p2"], lokasi_id=second.id, unit_layanan_id=clinic.id, status="diperiksa"),
            ]
            db.add_all(visits)
            await db.commit()
            return second.id, *(visit.id for visit in visits)

    second, first_visit, second_visit = asyncio.run(seed())
    admin, doctor = client(), client()
    login(admin, "admin")
    login(doctor, "dokter")
    token = csrf_of(admin, "/fasilitas")
    doctor_token = csrf_of(doctor, "/rawat-jalan")
    workspace = f"/pasien/{env['p1']}?kunjungan_id={first_visit}"
    pertama = f"/penunjang/kunjungan/{first_visit}"
    kedua = f"/penunjang/kunjungan/{second_visit}"
    order = {"csrf_token": doctor_token, "jenis": "laboratorium", "pemeriksaan": "Tes profil sintetis"}
    assert doctor.post(pertama, data=order).status_code == 303
    existing, = db_rows(env, select(PermintaanPenunjang))
    assert doctor.post("/fasilitas/profil", data={"csrf_token": doctor_token, "profil": "praktik_mandiri"}).status_code == 403
    ubah_profil = {"csrf_token": token, "profil": "praktik_mandiri"}
    diblokir = admin.post("/fasilitas/profil", data=ubah_profil)
    assert diblokir.status_code == 409 and "Laboratorium masih memiliki pekerjaan aktif" in diblokir.text
    lokasi_url = f"/fasilitas/lokasi/{env['lokasi']}/layanan"
    assert admin.post(lokasi_url, data={
        "csrf_token": token, "laboratorium": "nonaktif", "radiologi": "bawaan", "farmasi": "bawaan",
    }).status_code == 409
    status_url = f"/penunjang/laboratorium/{existing.id}/status"
    assert admin.post(status_url, data={"csrf_token": token, "status": "diproses"}).status_code == 303
    assert admin.post("/fasilitas/profil", data=ubah_profil).status_code == 409
    assert admin.post(status_url, data={
        "csrf_token": token, "status": "selesai", "hasil": "Hasil sintetis",
    }).status_code == 303
    assert admin.post("/fasilitas/profil", data={"csrf_token": token, "profil": "praktik_mandiri"}).status_code == 303
    assert "Profil fasilitas" in admin.get("/fasilitas").text
    assert doctor.post(pertama, data=order).status_code == 409
    content = doctor.get(workspace).text
    assert "Tes profil sintetis" in content and "Buat permintaan penunjang" not in content
    assert 'id="tray-resep-soap"' not in content
    resep = {"csrf_token": doctor_token, "id_permintaan": str(uuid4()), "obat": "Obat sintetis",
             "aturan_pakai": "Instruksi sintetis", "jumlah": 1, "satuan": "unit"}
    assert doctor.post(f"/farmasi/kunjungan/{first_visit}/resep", data=resep).status_code == 409
    assert admin.post(f"/fasilitas/lokasi/{second}/layanan", data={
        "csrf_token": token, "laboratorium": "aktif", "radiologi": "nonaktif", "farmasi": "bawaan",
    }).status_code == 303
    assert doctor.post(kedua, data=order).status_code == 303
    assert doctor.post(kedua, data={**order, "jenis": "radiologi"}).status_code == 409
    assert doctor.post(pertama, data=order).status_code == 409
    second_html = doctor.get(f"/pasien/{env['p2']}?kunjungan_id={second_visit}").text
    assert 'data-jenis="laboratorium"' in second_html and 'data-jenis="radiologi"' not in second_html
    assert admin.post("/fasilitas/profil", data={"csrf_token": token, "profil": "klinik"}).status_code == 303
    assert doctor.post(f"/farmasi/kunjungan/{first_visit}/resep", data=resep).status_code == 303
    diblokir = admin.post(lokasi_url, data={
        "csrf_token": token, "laboratorium": "bawaan", "radiologi": "bawaan", "farmasi": "nonaktif",
    })
    assert diblokir.status_code == 409 and "Farmasi masih memiliki pekerjaan aktif" in diblokir.text
    html = doctor.get(workspace).text
    assert 'id="tray-resep-soap"' in html and 'id="tray-penunjang-soap"' not in html

    utama = doctor.get("/rawat-jalan", params={"unit_id": env["unit"]}).text
    assert 'name="pekerjaan" value="farmasi"' in utama
    assert 'name="pekerjaan" value="laboratorium"' not in utama
    other = doctor.get("/rawat-jalan", params={"lokasi_id": second}).text
    assert 'name="pekerjaan" value="laboratorium"' in other
    assert 'name="pekerjaan" value="radiologi"' not in other

    async def seed_legacy_order():
        async with env["Session"]() as db:
            clinician = await db.scalar(select(User.id).where(User.username == "dokter"))
            db.add(PermintaanPenunjang(
                kunjungan_id=first_visit, peminta_id=clinician, jenis="laboratorium",
                pemeriksaan="Pemeriksaan lama yang masih menunggu",
            ))
            await db.commit()
            return clinician

    clinician = asyncio.run(seed_legacy_order())
    assert "Pemeriksaan lama yang masih menunggu" in doctor.get(workspace).text
    path = "/rawat-jalan/tabel"
    lab = doctor.get(path, params={"pekerjaan": "laboratorium"}).text
    assert f'id="antrean-kunjungan-{first_visit}"' not in lab
    assert f'id="antrean-kunjungan-{second_visit}"' in lab
    unavailable = doctor.get(path, params={"unit_id": env["unit"], "pekerjaan": "laboratorium"}).text
    assert "Tidak ada lokasi dalam cakupan ini" in unavailable
    assert f'id="antrean-kunjungan-{first_visit}"' not in unavailable

    from app.database import settings

    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": token, "user_id": clinician, "unit_id": env["unit"], "aktif": "true",
    }).status_code == 303
    scoped = doctor.get("/rawat-jalan").text
    assert 'name="pekerjaan" value="farmasi"' in scoped
    assert 'name="pekerjaan" value="laboratorium"' not in scoped


def test_mahasiswa_soap_latihan_versions_and_requires_exact_placement(env, monkeypatch):
    from app.models import KaryaMahasiswa, KaryaVersi, Penilaian, PenugasanPasien, Rubrik, RubrikKriteria, StatusKarya
    from app.routers.mahasiswa import SOAP_LATIHAN

    async def seed_other_placement():
        async with env["Session"]() as db:
            existing = (await db.get(PenugasanPasien, env["png"])).penempatan_id
            current = await db.get(Penempatan, existing)
            other = Penempatan(mahasiswa_id=current.mahasiswa_id, pembimbing_id=current.pembimbing_id,
                               stase_id=current.stase_id, mulai=TODAY)
            db.add(other)
            await db.commit()
            return existing, other.id

    assigned, unassigned = asyncio.run(seed_other_placement())
    student = client()
    login(student, "mhs")
    assert "SOAP latihan" in student.get("/mahasiswa").text
    pasien = f"/mahasiswa/pasien/{env['p1']}"
    path = f"{pasien}/karya"
    assert student.get(f"{pasien}/chart").status_code == 403
    assert student.get(f"/mahasiswa/pasien/{env['p2']}/karya").status_code == 403
    token = csrf_of(student, path)
    assert student.post(path, data={"csrf_token": token, "penempatan_id": unassigned}).status_code == 403
    data = {"csrf_token": token, "penempatan_id": assigned}
    opened = student.post(path, data=data)
    detail = opened.headers["location"]
    assert opened.status_code == 303 and student.post(path, data=data).headers["location"] == detail
    assert len(db_rows(env, select(KaryaMahasiswa))) == 1

    def revision():
        page = student.get(detail)
        assert page.headers["cache-control"] == "no-store"
        return re.search(r'name="revisi" value="([0-9a-f]{64})"', page.text).group(1)

    original = revision()
    action = {"csrf_token": token, "revisi": original, "konten": json.dumps(DOC), "aksi": "simpan"}
    assert student.post(detail, data={**action, "aksi": "kirim", "konten": json.dumps(SOAP_LATIHAN)}).status_code == 422
    assert student.post(detail, data=action).status_code == 303
    assert student.post(detail, data={**action, "aksi": "kirim"}).status_code == 409
    action["revisi"] = revision()
    assert student.post(detail, data={**action, "aksi": "kirim"}).status_code == 303
    assert student.post(detail, data={**action, "aksi": "kirim"}).status_code == 409
    karya, = db_rows(env, select(KaryaMahasiswa))
    assert karya.status == StatusKarya.SUBMITTED
    first, = db_rows(env, select(KaryaVersi))
    assert first.konten_tiptap == DOC
    assert 'id="form-soap-latihan"' not in student.get(detail).text

    teacher, other, admin = client(), client(), client()
    login(teacher, "dosen")
    login(other, "lain")
    login(admin, "admin")
    queue = "/pembimbing/telaah"
    review = f"{queue}/{karya.id}"
    review_token = csrf_of(teacher, queue)
    assert "Buka SOAP latihan" in teacher.get(queue).text
    assert "Buka SOAP latihan" not in other.get(queue).text
    assert admin.get(queue).status_code == 403
    assert other.get(review).status_code == 404
    assert student.get(review).status_code == 403
    assert "Belum ada rubrik SOAP aktif" in teacher.get(review).text
    feedback = {"csrf_token": review_token, "versi": 1, "bagian": "A",
                "komentar": "Komentar sintetis pembimbing", "kutipan": "Nyeri dada"}
    other_token = csrf_of(other, queue)
    assert other.post(f"{review}/revisi", data={**feedback, "csrf_token": other_token}).status_code == 404
    assert teacher.post(f"{review}/revisi", data={**feedback, "komentar": "  "}).status_code == 422
    assert teacher.post(f"{review}/revisi", data=feedback).status_code == 303
    assert "Buka SOAP latihan" not in teacher.get(queue).text
    assert "Buka SOAP latihan" in teacher.get(f"{queue}?status=revision_requested").text
    assert "Komentar sintetis pembimbing" in student.get(detail).text
    edited = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Revisi sintetis"}]}]}
    assert student.post(detail, data={**action, "revisi": revision(), "konten": json.dumps(edited), "aksi": "kirim"}).status_code == 303
    versions = db_rows(env, select(KaryaVersi).order_by(KaryaVersi.versi))
    assert [(row.versi, row.konten_tiptap) for row in versions] == [(1, DOC), (2, edited)]
    from app import cli

    monkeypatch.setattr(cli, "AsyncSessionLocal", env["Session"])
    asyncio.run(cli.buat_rubrik_soap_demo())
    asyncio.run(cli.buat_rubrik_soap_demo())
    rubrik, = db_rows(env, select(Rubrik))
    kriteria = db_rows(env, select(RubrikKriteria).order_by(RubrikKriteria.urutan))
    result = teacher.get(review)
    assert "Revisi sintetis" in result.text and "Komentar sintetis pembimbing" in result.text
    grade = {"csrf_token": review_token, "versi": 2, "rubrik_id": rubrik.id, "umpan_balik": "Umpan balik sintetis"}
    assert teacher.post(f"{review}/nilai", data={**grade, "versi": 1}).status_code == 409
    assert teacher.post(f"{review}/nilai", data=grade).status_code == 422
    grade.update({f"skor_{item.id}": 3 for item in kriteria})
    grade[f"komentar_{kriteria[0].id}"] = "Komentar nilai sintetis"
    assert teacher.post(f"{review}/nilai", data={**grade, f"skor_{kriteria[0].id}": 5}).status_code == 422
    assert teacher.post(f"{review}/nilai", data=grade).status_code == 303
    assert teacher.post(f"{review}/nilai", data=grade).status_code == 409
    nilai, = db_rows(env, select(Penilaian))
    assert nilai.versi == 2 and nilai.nilai_akhir == 75
    laporan = student.get(detail).text
    assert "75.00 / 100" in laporan and "Komentar nilai sintetis" in laporan and "Umpan balik sintetis" in laporan
    assert "Buka SOAP latihan" in teacher.get(f"{queue}?status=graded").text
    assert [row.konten_tiptap for row in db_rows(env, select(CatatanSOAP))] == [DOC, DOC]

    async def expire_assignment():
        async with env["Session"]() as db:
            item = await db.get(PenugasanPasien, env["png"])
            item.selesai = TODAY - timedelta(days=1)
            await db.commit()

    asyncio.run(expire_assignment())
    assert student.get(detail).status_code == 403
    assert student.post(detail, data=action).status_code == 403


def test_admin_sets_up_academic_accounts_placement_and_rubric(env):
    from app.models import JenisKarya, Rubrik, RubrikKriteria

    root = "/pendidikan/admin"
    admin = client()
    teacher = client()
    login(admin, "admin")
    login(teacher, "dosen")
    token = csrf_of(admin, root)
    assert admin.get(root).headers["cache-control"] == "no-store"
    assert teacher.get(root).status_code == 403
    staff_token = csrf_of(teacher, "/pembimbing/akses")
    assert teacher.post(f"{root}/stase", data={"csrf_token": staff_token, "nama": "Terlarang"}).status_code == 403

    password = "sintetis-123!"
    user = {"csrf_token": token, "username": "mhs-baru", "nama": "Mahasiswa Baru", "role": "student",
            "password": password, "konfirmasi": password}
    assert admin.post(f"{root}/akun", data={**user, "role": "admin"}).status_code == 422
    assert admin.post(f"{root}/akun", data={**user, "konfirmasi": "salah"}).status_code == 422
    assert admin.post(f"{root}/akun", data=user).status_code == 303
    assert admin.post(f"{root}/akun", data=user).status_code == 409
    mahasiswa, = db_rows(env, select(User).where(User.username == "mhs-baru"))
    assert mahasiswa.password_hash != password and auth.verify_password(mahasiswa.password_hash, password)
    dosen, = db_rows(env, select(User).where(User.username == "dosen"))

    assert admin.post(f"{root}/stase", data={"csrf_token": token, "nama": "Stase Uji", "departemen": "Unit Uji"}).status_code == 303
    rotasi, = db_rows(env, select(Stase).where(Stase.nama == "Stase Uji"))
    placement = {"csrf_token": token, "mahasiswa_id": mahasiswa.id, "pembimbing_id": dosen.id,
                 "stase_id": rotasi.id, "mulai": TODAY.isoformat(), "selesai": ""}
    assert admin.post(f"{root}/penempatan", data={**placement, "pembimbing_id": mahasiswa.id}).status_code == 422
    assert admin.post(f"{root}/penempatan", data={**placement, "selesai": (TODAY - timedelta(days=1)).isoformat()}).status_code == 422
    assert admin.post(f"{root}/penempatan", data=placement).status_code == 303
    assert admin.post(f"{root}/penempatan", data=placement).status_code == 409
    pen, = db_rows(env, select(Penempatan).where(Penempatan.mahasiswa_id == mahasiswa.id))
    path = f"{root}/penempatan/{pen.id}/tanggal-selesai"
    akhir = TODAY + timedelta(days=2)
    assert admin.post(path, data={"csrf_token": token, "selesai": akhir.isoformat()}).status_code == 303
    assert db_rows(env, select(Penempatan).where(Penempatan.id == pen.id))[0].selesai == akhir
    assert "Mahasiswa Baru" in teacher.get("/pembimbing/akses").text

    rubric = {"csrf_token": token, "nama": "Rubrik Institusi Uji", "kriteria": ["Asesmen", "Rencana"],
              "bobot": ["1.25", "2"], "skor_maks": ["5", "4"], "deskripsi": ["", "Catatan kriteria"]}
    assert admin.post(f"{root}/rubrik", data={**rubric, "bobot": ["0", "2"]}).status_code == 422
    assert admin.post(f"{root}/rubrik", data={**rubric, "bobot": ["1.001", "2"]}).status_code == 422
    assert admin.post(f"{root}/rubrik", data={**rubric, "kriteria": ["Asesmen", "Asesmen"]}).status_code == 422
    assert admin.post(f"{root}/rubrik", data=rubric).status_code == 303
    rubrik, = db_rows(env, select(Rubrik))
    assert rubrik.jenis == JenisKarya.SOAP and rubrik.aktif
    assert [str(item.bobot) for item in db_rows(env, select(RubrikKriteria).order_by(RubrikKriteria.urutan))] == ["1.25", "2.00"]
    status = f"{root}/rubrik/{rubrik.id}/status"
    assert admin.post(status, data={"csrf_token": token, "aktif": "false"}).status_code == 303
    assert not db_rows(env, select(Rubrik))[0].aktif
    assert admin.post(status, data={"csrf_token": token, "aktif": "true"}).status_code == 303
    events = db_rows(env, select(AuditLog).where(AuditLog.entitas == "rubrik").order_by(AuditLog.id))
    assert [event.aksi for event in events] == ["create", "deactivate", "activate"]


def test_dasbor_pendidikan_scopes_and_aggregates_current_grades(env):
    from app.models import JenisKarya, KaryaMahasiswa, KaryaVersi, Penilaian, PenugasanPasien, Rubrik, StatusKarya

    async def seed():
        async with env["Session"]() as db:
            assignment = await db.get(PenugasanPasien, env["png"])
            own = await db.get(Penempatan, assignment.penempatan_id)
            other_teacher = await db.scalar(select(User).where(User.username == "lain"))
            other_stase = Stase(nama="Stase pembimbing lain")
            db.add(other_stase)
            await db.flush()
            older = Penempatan(mahasiswa_id=own.mahasiswa_id, pembimbing_id=own.pembimbing_id,
                               stase_id=own.stase_id, mulai=TODAY - timedelta(days=8),
                               selesai=TODAY - timedelta(days=3))
            other = Penempatan(mahasiswa_id=own.mahasiswa_id, pembimbing_id=other_teacher.id,
                               stase_id=other_stase.id, mulai=TODAY)
            rubric = Rubrik(nama="Rubrik sintetis", jenis=JenisKarya.SOAP)
            db.add_all([older, other, rubric])
            await db.flush()
            db.add(PenugasanPasien(penempatan_id=own.id, pasien_id=env["p2"], mulai=TODAY,
                                   ditugaskan_oleh_id=own.pembimbing_id))
            cases = [
                (own, StatusKarya.DRAFT), (own, StatusKarya.SUBMITTED), (own, StatusKarya.GRADED),
                (older, StatusKarya.SUBMITTED), (other, StatusKarya.SUBMITTED),
            ]
            works = [
                KaryaMahasiswa(pasien_id=env["p1"], penulis_id=own.mahasiswa_id, penempatan_id=placement.id,
                                status=status, konten_tiptap=DOC)
                for placement, status in cases
            ]
            db.add_all(works)
            await db.flush()
            for item in works[1:]:
                db.add(KaryaVersi(karya_id=item.id, versi=1, konten_tiptap=DOC))
            for score in (40, 80):
                db.add(Penilaian(karya_id=works[2].id, versi=1, penilai_id=own.pembimbing_id,
                                 rubrik_id=rubric.id, nilai_akhir=score))
            await db.commit()
            return own.stase_id, works[1].id, works[3].id, works[4].id

    stase, active_work, expired_work, other_work = asyncio.run(seed())
    teacher, admin, student = client(), client(), client()
    login(teacher, "dosen")
    login(admin, "admin")
    login(student, "mhs")
    url = "/pembimbing/dasbor"
    assert student.get(url).status_code == 403
    result = teacher.get(url)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert "Stase pembimbing lain" not in result.text and "Stase pembimbing lain" in admin.get(url).text
    assert "Budi Santoso" not in result.text
    assert re.search(r'data-metrik="penugasan">2</td>', result.text)
    assert re.search(r'data-metrik="belum_mulai">1</td>', result.text)
    assert re.search(r'data-metrik="draf">1</td>', result.text)
    assert "80.00" in result.text and "1 nilai" in result.text
    assert "60.00" not in result.text
    assert "1 penempatan" in result.text
    assert "2 penempatan" in teacher.get(f"{url}?periode=semua").text
    filtered = teacher.get(f"/pembimbing/telaah?status=submitted&stase_id={stase}&aktif=true").text
    assert f'href="/pembimbing/telaah/{active_work}"' in filtered
    assert f'href="/pembimbing/telaah/{expired_work}"' not in filtered
    assert f'href="/pembimbing/telaah/{other_work}"' not in filtered
    all_periods = teacher.get(f"/pembimbing/telaah?status=submitted&stase_id={stase}").text
    assert f'href="/pembimbing/telaah/{expired_work}"' in all_periods


def test_admisi_dari_antrean_menautkan_kunjungan_asal(env):
    from uuid import uuid4

    from app.models import AdmisiRawatInap, TempatTidur

    admin, loket, nurse = client(), client(), client()
    login(admin, "admin")
    login(loket, "loket")
    login(nurse, "perawat")
    token = csrf_of(admin, "/rawat-inap/tempat-tidur")
    assert admin.post("/rawat-inap/bangsal", data={
        "csrf_token": token, "lokasi_id": env["lokasi"], "kode": "OBS", "nama": "Bangsal Observasi",
    }).status_code == 303
    ward, = db_rows(env, select(UnitLayanan).where(UnitLayanan.jenis == "rawat_inap"))
    assert admin.post("/rawat-inap/tempat-tidur", data={
        "csrf_token": token, "unit_id": ward.id, "kode": "OBS-01",
    }).status_code == 303
    bed, = db_rows(env, select(TempatTidur).where(TempatTidur.unit_id == ward.id))
    loket_token = csrf_of(loket, "/rawat-jalan")
    headers = {"Accept": "application/json"}
    asal_data = {"csrf_token": loket_token, "no_rm": "RM-000001",
                 "unit_layanan_id": env["unit"], "penjamin_id": env["penjamin"]}
    source = loket.post("/rawat-jalan", data=asal_data, headers=headers).json()["kunjungan_id"]
    form_url = f"/rawat-inap/admisi/dari/{source}"
    assert form_url in loket.get("/rawat-jalan").text
    assert nurse.get(form_url).status_code == 403
    form = loket.get(form_url)
    assert form.status_code == 200 and "Bangsal Observasi · OBS-01" in form.text
    data = {"csrf_token": loket_token, "no_rm": "RM-000001", "tempat_tidur_id": bed.id,
            "id_permintaan": str(uuid4()), "kunjungan_asal_id": source, "alasan_admisi": "Observasi sintetis"}
    path = "/rawat-inap/admisi"
    assert loket.post(path, data={**data, "no_rm": "RM-000002"}, headers=headers).status_code == 404
    assert loket.post(path, data={**data, "alasan_admisi": " "}, headers=headers).status_code == 422
    result = loket.post(path, data=data, headers=headers)
    assert result.status_code == 200 and result.json() == {"unit_id": ward.id, "unit": "Bangsal Observasi"}
    assert loket.post(path, data=data, headers=headers).json() == result.json()
    asal, = db_rows(env, select(Kunjungan).where(Kunjungan.id == source))
    admisi, = db_rows(env, select(AdmisiRawatInap))
    assert asal.status == "selesai" and asal.keluar_at is not None
    assert admisi.kunjungan_asal_id == source and admisi.alasan_admisi == "Observasi sintetis"
    inpatient, = db_rows(env, select(Kunjungan).where(Kunjungan.id == admisi.kunjungan_id))
    assert inpatient.penjamin_id == env["penjamin"]
    detail = loket.get(f"{path}/{inpatient.id}").text
    assert f'/pasien/{env["p1"]}?kunjungan_id={source}' in detail
    assert f'id="antrean-kunjungan-{inpatient.id}"' in loket.get("/rawat-jalan/tabel").text

    second = loket.post("/rawat-jalan", data={**asal_data, "no_rm": "RM-000002"}, headers=headers).json()["kunjungan_id"]
    conflict = loket.post(path, data={**data, "no_rm": "RM-000002", "kunjungan_asal_id": second,
                                    "id_permintaan": str(uuid4())}, headers=headers)
    assert conflict.status_code == 409
    second_source, = db_rows(env, select(Kunjungan).where(Kunjungan.id == second))
    assert second_source.status == "terdaftar" and second_source.keluar_at is None


def test_bangsal_admisi_and_discharge_keep_beds_and_unit_scope_consistent(env, monkeypatch):
    from uuid import uuid4

    from app.database import settings
    from app.models import AdmisiRawatInap, KatalogPemeriksaan, TempatTidur

    admin, loket, nurse, teacher = client(), client(), client(), client()
    login(admin, "admin")
    login(loket, "loket")
    login(nurse, "perawat")
    login(teacher, "dosen")
    base = "/rawat-inap"
    token = csrf_of(admin, base + "/tempat-tidur")
    unit_data = {"csrf_token": token, "lokasi_id": env["lokasi"], "kode": "B-A", "nama": "Bangsal Uji"}
    assert nurse.post(f"{base}/bangsal", data={**unit_data, "csrf_token": csrf_of(nurse, base + "/tempat-tidur")}).status_code == 403
    assert admin.post(f"{base}/bangsal", data=unit_data).status_code == 303
    assert admin.post(f"{base}/bangsal", data=unit_data).status_code == 409
    ward, = db_rows(env, select(UnitLayanan).where(UnitLayanan.jenis == "rawat_inap"))
    bed_data = {"csrf_token": token, "unit_id": ward.id, "kode": "BED-01"}
    assert admin.post(f"{base}/tempat-tidur", data={**bed_data, "unit_id": env["unit"]}).status_code == 422
    assert admin.post(f"{base}/tempat-tidur", data=bed_data).status_code == 303
    assert admin.post(f"{base}/tempat-tidur", data={**bed_data, "kode": "BED-02"}).status_code == 303
    beds = db_rows(env, select(TempatTidur).order_by(TempatTidur.id))
    assert "2 tersedia dari 2 tempat tidur" in admin.get(base + "/tempat-tidur").text

    loket_token = csrf_of(loket, base + "/tempat-tidur")
    admission = {"csrf_token": loket_token, "no_rm": "RM-000001", "tempat_tidur_id": beds[0].id,
                 "id_permintaan": str(uuid4())}
    landing = loket.get("/rawat-jalan").text
    registration = re.search(r'<select id="unit-pendaftaran".*?</select>', landing, re.S).group()
    assert "Bangsal Uji" not in registration and "Bangsal Uji" in landing
    assert loket.post("/rawat-jalan", data={"csrf_token": loket_token, "no_rm": "RM-000001",
                                           "unit_layanan_id": ward.id, "penjamin_id": env["penjamin"]}).status_code == 422
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    assert loket.post(f"{base}/admisi", data=admission).status_code == 404
    for username in ("loket", "perawat"):
        staff, = db_rows(env, select(User).where(User.username == username))
        assert admin.post("/fasilitas/akses-unit", data={
            "csrf_token": token, "user_id": staff.id, "unit_id": ward.id, "aktif": "true",
        }).status_code == 303
    opening = loket.post(f"{base}/admisi", data=admission)
    assert opening.status_code == 303
    detail = opening.headers["location"]
    assert loket.post(f"{base}/admisi", data=admission).headers["location"] == detail
    assert loket.post(f"{base}/admisi", data={**admission, "no_rm": "RM-000002",
                                             "id_permintaan": str(uuid4())}).status_code == 409
    assert loket.post(f"{base}/admisi", data={**admission, "tempat_tidur_id": beds[1].id,
                                             "id_permintaan": str(uuid4())}).status_code == 409
    assert len(db_rows(env, select(AdmisiRawatInap))) == 1
    assert "1 tersedia dari 2 tempat tidur" in nurse.get(base + "/tempat-tidur").text
    assert "Bangsal Uji" not in teacher.get(base + "/tempat-tidur").text
    assert teacher.get(detail).status_code == 404
    assert detail in nurse.get(f"/pasien/{env['p1']}").text
    visit = int(detail.rsplit("/", 1)[1])
    assert f'antrean-kunjungan-{visit}' in admin.get("/rawat-jalan/tabel").text
    assert f'antrean-kunjungan-{visit}' not in admin.get("/rawat-jalan/tabel?posisi=rawat_jalan").text
    assert loket.post(f"{detail}/selesai", data={"csrf_token": loket_token}).status_code == 403
    nurse_token = csrf_of(nurse, detail)
    chart = f"/pasien/{env['p1']}?kunjungan_id={visit}"
    vital_url = f"/pasien/{env['p1']}/kunjungan/{visit}/tanda-vital"
    assert teacher.get(chart).status_code == 404
    assert chart + "#cppt" in nurse.get(detail).text
    assert chart + "#cppt" in nurse.get("/rawat-jalan/tabel").text
    assert 'id="form-soap-utama"' not in loket.get(chart).text
    html = nurse.get(chart).text
    assert 'id="form-soap-utama"' in html and 'id="triase"' not in html
    assert nurse.post(vital_url, data={"csrf_token": nurse_token, "nadi": 72}).status_code == 303
    soap = {"csrf_token": nurse_token, "pasien_id": env["p1"], "kunjungan_id": visit, "soap_data": json.dumps(DOC)}
    assert nurse.post("/simpan-soap", data=soap).headers["location"] == chart + "#cppt"
    assert admin.post(f"/pasien/{env['p1']}/kunjungan/{visit}/diagnosis", data={
        "csrf_token": token, "versi_icd": "10", "kode_icd": "R69", "keterangan": "Diagnosis inap sintetis",
    }).status_code == 303
    assert "Diagnosis inap sintetis" in nurse.get(chart).text

    async def seed_katalog():
        async with env["Session"]() as db:
            db.add_all([
                KatalogPemeriksaan(jenis="laboratorium", kode="LAB-INAP", nama="Lab sintetis inap"),
                KatalogPemeriksaan(jenis="radiologi", kode="RAD-INAP", nama="Radiologi sintetis inap"),
            ])
            await db.commit()

    asyncio.run(seed_katalog())
    dokter = client()
    login(dokter, "dokter")
    resep_url = f"/farmasi/kunjungan/{visit}/resep/batch"
    order_url = f"/penunjang/kunjungan/{visit}/soap"
    resep = {"id_permintaan": str(uuid4()), "item": [
        {"obat": "Obat Uji Inap", "aturan_pakai": "Instruksi uji", "jumlah": 1, "satuan": "unit"},
    ]}
    pemeriksaan = {"id_permintaan": str(uuid4()), "item": [
        {"jenis": "laboratorium", "kode": "LAB-INAP", "nama": "Lab sintetis inap"},
        {"jenis": "radiologi", "kode": "RAD-INAP", "nama": "Radiologi sintetis inap"},
    ]}
    dukungan = {"X-CSRF-Token": csrf_of(dokter, "/rawat-jalan")}
    assert dokter.post(resep_url, json=resep, headers=dukungan).status_code == 404
    assert dokter.post(order_url, json=pemeriksaan, headers=dukungan).status_code == 404
    dokter_id, = db_rows(env, select(User.id).where(User.username == "dokter"))
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": token, "user_id": dokter_id, "unit_id": ward.id, "aktif": "true",
    }).status_code == 303
    workspace = dokter.get(chart).text
    assert 'id="tray-resep-soap"' in workspace and 'id="tray-penunjang-soap"' in workspace
    assert dokter.post(f"/farmasi/kunjungan/{visit}/stok-obat",
                       data={"q": "Obat Uji Inap"}, headers=dukungan).status_code == 200
    assert dokter.post(resep_url, json=resep, headers=dukungan).status_code == 201
    assert dokter.post(order_url, json=pemeriksaan, headers=dukungan).status_code == 201
    assert "Obat Uji Inap" in admin.get("/farmasi").text
    assert "Lab sintetis inap" in admin.get("/penunjang/laboratorium").text
    assert "Radiologi sintetis inap" in admin.get("/penunjang/radiologi").text

    assert nurse.post(f"{detail}/selesai", data={"csrf_token": nurse_token}).status_code == 303
    assert nurse.post(f"{detail}/selesai", data={"csrf_token": nurse_token}).status_code == 409
    assert "2 tersedia dari 2 tempat tidur" in nurse.get(base + "/tempat-tidur").text
    lama = nurse.get(f"{base}?riwayat=true")
    assert lama.status_code == 303 and lama.headers["location"] == "/rawat-jalan?posisi=rawat_inap&riwayat_inap=true"
    history = nurse.get(lama.headers["location"]).text
    assert detail in history and "Admisi selesai" in history
    assert nurse.get(base).headers["location"] == "/rawat-jalan?posisi=rawat_inap"
    record, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit))
    admisi, = db_rows(env, select(AdmisiRawatInap))
    assert record.status == "selesai" and record.keluar_at == admisi.selesai_at
    assert dokter.post(resep_url, json=resep, headers=dukungan).status_code == 200
    assert dokter.post(order_url, json=pemeriksaan, headers=dukungan).status_code == 200
    assert dokter.post(resep_url, json={**resep, "id_permintaan": str(uuid4())}, headers=dukungan).status_code == 409
    assert dokter.post(order_url, json={**pemeriksaan, "id_permintaan": str(uuid4())}, headers=dukungan).status_code == 409
    for layanan in ("farmasi", "laboratorium", "radiologi"):
        queue = dokter.get("/rawat-jalan/tabel", params={"pekerjaan": layanan}).text
        assert f'id="antrean-kunjungan-{visit}"' in queue and "Penunjang berlangsung" in queue
    closed_chart = dokter.get(chart).text
    assert all(nama in closed_chart for nama in ("Obat Uji Inap", "Lab sintetis inap", "Radiologi sintetis inap"))
    assert 'id="tray-resep-soap"' not in closed_chart
    assert nurse.post("/simpan-soap", data=soap).status_code == 409
    assert nurse.post(vital_url, data={"csrf_token": nurse_token, "nadi": 73}).status_code == 409
    assert "Diagnosis inap sintetis" in nurse.get(chart).text

    assert loket.post(f"{base}/admisi", data={**admission, "no_rm": "RM-000002",
                                             "id_permintaan": str(uuid4())}).status_code == 303


def test_antrean_pasien_unifies_wards_and_parallel_services(env, monkeypatch):
    from datetime import UTC, datetime

    from app.database import settings
    from app.models import AdmisiRawatInap, TempatTidur
    from app.routers import rawat_jalan

    async def seed():
        async with env["Session"]() as db:
            ward = UnitLayanan(lokasi_id=env["lokasi"], kode="ICU", nama="ICU Uji", jenis="rawat_inap")
            db.add(ward)
            await db.flush()
            bed = TempatTidur(unit_id=ward.id, kode="ICU-01")
            db.add(bed)
            await db.flush()
            now = datetime.now(UTC)
            first = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=env["unit"],
                              poli="Poli Uji", status="selesai", keluar_at=now)
            second = Kunjungan(pasien_id=env["p2"], lokasi_id=env["lokasi"], unit_layanan_id=env["unit"],
                               poli="Poli Uji", status="selesai", keluar_at=now)
            admit = Kunjungan(pasien_id=env["p1"], lokasi_id=env["lokasi"], unit_layanan_id=ward.id,
                              poli=ward.nama, jenis="rawat_inap", status="diperiksa")
            doctor = await db.scalar(select(User).where(User.username == "dokter"))
            db.add_all([first, second, admit])
            await db.flush()
            db.add_all([
                AdmisiRawatInap(kunjungan_id=admit.id, pasien_id=admit.pasien_id, tempat_tidur_id=bed.id),
                PermintaanPenunjang(kunjungan_id=first.id, peminta_id=doctor.id,
                                    jenis="laboratorium", pemeriksaan="Pemeriksaan sintetis"),
                PermintaanPenunjang(kunjungan_id=second.id, peminta_id=doctor.id,
                                    jenis="radiologi", pemeriksaan="Pemeriksaan sintetis"),
            ])
            await db.commit()
            return ward.id, admit.id, first.id, second.id

    ward, admit, prior, radiology = asyncio.run(seed())
    admin, teacher = client(), client()
    login(admin, "admin")
    login(teacher, "dosen")
    path = "/rawat-jalan/tabel"
    all_rows = admin.get(path).text
    assert all_rows.count('class="conveyor-row"') == 3
    assert f'id="antrean-kunjungan-{admit}"' in all_rows
    assert f'id="antrean-kunjungan-{prior}"' in all_rows
    assert f'/pasien/{env["p1"]}?kunjungan_id={prior}' in all_rows
    assert "Rawat Inap · ICU Uji · ICU-01" in all_rows
    assert "Penunjang berlangsung" in all_rows
    assert "Laboratorium · 1 menunggu" in all_rows
    assert "Radiologi · 1 menunggu" in all_rows
    with monkeypatch.context() as pagination:
        pagination.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 1)
        first_page = admin.get(path).text
        assert first_page.count('class="conveyor-row"') == 1
        assert 'href="/rawat-jalan?halaman=2"' in first_page
        second_page = admin.get(path, params={"halaman": 2}).text
        assert second_page.count('class="conveyor-row"') == 1
        assert 'hx-get="/rawat-jalan/tabel?halaman=2"' in second_page
        assert "Halaman 2 dari 3" in second_page
        assert admin.get(path, params={"halaman": 0}).status_code == 422
    lab = admin.get(f"{path}?posisi=laboratorium").text
    assert f'id="antrean-kunjungan-{prior}"' in lab
    assert f'id="antrean-kunjungan-{admit}"' not in lab and f'id="antrean-kunjungan-{radiology}"' not in lab
    assert f'href="/rawat-inap/admisi/{admit}"' in lab
    assert 'hx-get="/rawat-jalan/tabel?pekerjaan=laboratorium"' in lab
    assert "Penunjang berlangsung" in lab and "Laboratorium · 1 menunggu" in lab
    combined = admin.get(path, params={"posisi": "rawat_inap", "unit_id": ward, "pekerjaan": "laboratorium"})
    assert f'id="antrean-kunjungan-{admit}"' not in combined.text and "0 kunjungan ditampilkan" in combined.text
    assert f'posisi=rawat_inap&amp;unit_id={ward}&amp;pekerjaan=laboratorium' in combined.text
    empty = admin.get(path, params={"posisi": "rawat_inap", "unit_id": ward, "pekerjaan": "radiologi"})
    assert "0 kunjungan ditampilkan" in empty.text
    assert admin.get(path, params={"posisi": "", "unit_id": "", "pekerjaan": ""}).status_code == 200
    rad = admin.get(f"{path}?posisi=radiologi").text
    assert f'id="antrean-kunjungan-{radiology}"' in rad and f'id="antrean-kunjungan-{admit}"' not in rad
    assert f'id="antrean-kunjungan-{admit}"' in admin.get(f"{path}?posisi=unit:{ward}").text
    assert "Tidak ada pasien pada posisi ini." in admin.get(f"{path}?posisi=igd").text
    assert admin.get(f"{path}?posisi=").status_code == 200
    assert admin.get(f"{path}?posisi=unit:9999").status_code == 404
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    token = csrf_of(admin, "/fasilitas")
    doc, = db_rows(env, select(User).where(User.username == "dosen"))
    assert admin.post("/fasilitas/akses-unit", data={
        "csrf_token": token, "user_id": doc.id, "unit_id": ward, "aktif": "true",
    }).status_code == 303
    scoped = teacher.get(path).text
    assert "ICU-01" in scoped and "Laboratorium · 1 menunggu" not in scoped
    assert teacher.get(f"{path}?posisi=unit:{env['unit']}").status_code == 404
    request, = db_rows(env, select(PermintaanPenunjang).where(PermintaanPenunjang.kunjungan_id == radiology))
    status = f"/penunjang/radiologi/{request.id}/status"
    assert admin.post(status, data={"csrf_token": token, "status": "diproses"}).status_code == 303
    assert admin.post(status, data={"csrf_token": token, "status": "selesai",
                                   "hasil": "Hasil sintetis"}).status_code == 303
    assert f'id="antrean-kunjungan-{radiology}"' not in admin.get(path).text
    assert f'id="antrean-kunjungan-{admit}"' in admin.get(path).text

    async def tambah_penunjang_inap():
        async with env["Session"]() as db:
            for jenis in ("laboratorium", "radiologi"):
                db.add(PermintaanPenunjang(kunjungan_id=admit, peminta_id=doc.id, jenis=jenis,
                                            pemeriksaan="Pemeriksaan inap sintetis"))
            await db.commit()

    asyncio.run(tambah_penunjang_inap())
    for jenis in ("laboratorium", "radiologi"):
        rows = teacher.get(path, params={"posisi": "rawat_inap", "unit_id": ward, "pekerjaan": jenis}).text
        assert f'id="antrean-kunjungan-{admit}"' in rows and "1 kunjungan ditampilkan" in rows
        assert "ICU-01" in rows and "Laboratorium · 1 menunggu" in rows and "Radiologi · 1 menunggu" in rows
    both_services = {
        "posisi": "rawat_inap", "unit_id": ward, "lokasi_id": env["lokasi"],
        "pekerjaan": ["laboratorium", "radiologi"],
    }
    combined_url = teacher.get("/rawat-jalan", params=both_services)
    assert combined_url.status_code == 200
    assert 'name="pekerjaan" value="laboratorium" checked' in combined_url.text
    assert 'name="pekerjaan" value="radiologi" checked' in combined_url.text
    assert f'id="antrean-kunjungan-{admit}"' in combined_url.text
    assert "pekerjaan=laboratorium%2Cradiologi" in combined_url.text
    assert teacher.get(path, params={"pekerjaan": ["laboratorium", "invalid"]}).status_code == 422
    lab_inap, = db_rows(env, select(PermintaanPenunjang).where(
        PermintaanPenunjang.kunjungan_id == admit, PermintaanPenunjang.jenis == "laboratorium",
    ))
    status_lab = f"/penunjang/laboratorium/{lab_inap.id}/status"
    assert admin.post(status_lab, data={"csrf_token": token, "status": "diproses"}).status_code == 303
    assert admin.post(status_lab, data={"csrf_token": token, "status": "selesai", "hasil": "Selesai sintetis"}).status_code == 303
    assert f'id="antrean-kunjungan-{admit}"' not in teacher.get(path, params={"pekerjaan": "laboratorium"}).text
    assert f'id="antrean-kunjungan-{admit}"' in teacher.get(path, params={"pekerjaan": "radiologi"}).text
    assert f'id="antrean-kunjungan-{admit}"' not in teacher.get(path, params=both_services).text

    async def tambah_admisi_emergensi():
        async with env["Session"]() as db:
            bed = TempatTidur(unit_id=ward, kode="ICU-02")
            urgent = Kunjungan(pasien_id=env["p2"], lokasi_id=env["lokasi"], unit_layanan_id=ward,
                               poli="ICU Uji", jenis="rawat_inap", status="diperiksa", emergensi=True)
            db.add_all([bed, urgent])
            await db.flush()
            db.add(AdmisiRawatInap(kunjungan_id=urgent.id, pasien_id=urgent.pasien_id, tempat_tidur_id=bed.id))
            await db.commit()
            return urgent.id

    urgent = asyncio.run(tambah_admisi_emergensi())
    monkeypatch.setattr(rawat_jalan, "UKURAN_HALAMAN_ANTREAN", 1)
    params = {"posisi": "rawat_inap", "unit_id": ward}
    first_page = teacher.get(path, params=params).text
    assert f'id="antrean-kunjungan-{urgent}"' in first_page
    assert f'id="antrean-kunjungan-{admit}"' not in first_page
    assert "Halaman 1 dari 2" in first_page
    second_page = teacher.get(path, params={**params, "halaman": 2}).text
    assert f'id="antrean-kunjungan-{admit}"' in second_page and "ICU-01" in second_page
    assert f'id="antrean-kunjungan-{urgent}"' not in second_page
    assert "Halaman 2 dari 2" in second_page


def test_pindah_bed_updates_conveyor_and_keeps_admission_history(env, monkeypatch):
    from datetime import UTC, datetime

    from app.database import settings
    from app.models import AdmisiRawatInap, PerpindahanRawatInap, TempatTidur

    async def seed():
        async with env["Session"]() as db:
            remote = Lokasi(organisasi_id=1, kode="KEDUA", nama="Lokasi Kedua")
            db.add(remote)
            await db.flush()
            wards = [
                UnitLayanan(lokasi_id=location, kode=code, nama=name, jenis="rawat_inap")
                for location, code, name in (
                    (env["lokasi"], "B-A", "Bangsal Awal"), (env["lokasi"], "ICU", "ICU Tujuan"),
                    (remote.id, "B-B", "Bangsal Lokasi Kedua"),
                )
            ]
            db.add_all(wards)
            await db.flush()
            beds = [
                TempatTidur(unit_id=ward.id, kode=code) for ward, code in
                ((wards[0], "BED-A"), (wards[1], "BED-B"), (wards[1], "BED-TERISI"), (wards[2], "BED-LUAR"))
            ]
            db.add_all(beds)
            await db.flush()
            visit_a, visit_b = [
                Kunjungan(pasien_id=pid, lokasi_id=env["lokasi"], unit_layanan_id=ward.id, poli=ward.nama,
                           jenis="rawat_inap", status="diperiksa", masuk_at=datetime.now(UTC) - timedelta(hours=2))
                for pid, ward in ((env["p1"], wards[0]), (env["p2"], wards[1]))
            ]
            db.add_all([visit_a, visit_b])
            await db.flush()
            db.add_all([
                AdmisiRawatInap(kunjungan_id=visit.id, pasien_id=visit.pasien_id, tempat_tidur_id=bed.id)
                for visit, bed in ((visit_a, beds[0]), (visit_b, beds[2]))
            ])
            await db.commit()
            return visit_a.id, [ward.id for ward in wards], [bed.id for bed in beds]

    visit, wards, beds = asyncio.run(seed())
    admin, nurse, loket = client(), client(), client()
    login(admin, "admin")
    login(nurse, "perawat")
    login(loket, "loket")
    detail = f"/rawat-inap/admisi/{visit}"
    route = f"{detail}/pindah"
    token = csrf_of(admin, detail)
    data = {"csrf_token": token, "tempat_tidur_id": beds[1], "perpindahan_terakhir": 0,
            "alasan": "Perpindahan sintetis"}
    html = admin.get(detail).text
    assert "ICU Tujuan · BED-B" in html and "BED-TERISI" not in html and "BED-LUAR" not in html
    panel = admin.get(route)
    assert panel.status_code == 200 and panel.headers["Cache-Control"] == "no-store"
    assert "ICU Tujuan · BED-B" in panel.text and "BED-TERISI" not in panel.text and "BED-LUAR" not in panel.text
    assert "Bangsal Awal · BED-A" in panel.text
    assert loket.get(route).status_code == 403
    assert loket.post(route, data={**data, "csrf_token": csrf_of(loket, detail)}).status_code == 403
    assert admin.post(route, data={**data, "alasan": " "}).status_code == 422
    assert admin.post(route, data={**data, "tempat_tidur_id": beds[0]}).status_code == 409
    assert admin.post(route, data={**data, "tempat_tidur_id": beds[2]}).status_code == 409
    assert admin.post(route, data={**data, "tempat_tidur_id": beds[3]}).status_code == 404
    monkeypatch.setattr(settings, "batasi_akses_unit", True)
    nurse_id, = db_rows(env, select(User.id).where(User.username == "perawat"))
    grants = "/fasilitas/akses-unit"
    assert admin.post(grants, data={"csrf_token": token, "user_id": nurse_id,
                                   "unit_id": wards[0], "aktif": "true"}).status_code == 303
    nurse_data = {**data, "csrf_token": csrf_of(nurse, detail)}
    assert "BED-B" not in nurse.get(detail).text
    assert "BED-B" not in nurse.get(route).text
    antrean = nurse.get("/rawat-jalan").text
    assert f'data-pindah-antrean="{route}"' in antrean and 'id="panel-pindah-antrean"' in antrean
    assert nurse.post(route, data=nurse_data).status_code == 404
    assert admin.post(grants, data={"csrf_token": token, "user_id": nurse_id,
                                   "unit_id": wards[1], "aktif": "true"}).status_code == 303
    hasil = nurse.post(route, data=nurse_data, headers={"Accept": "application/json"})
    assert hasil.status_code == 200 and hasil.json() == {"unit_id": wards[1], "unit": "ICU Tujuan"}
    assert nurse.post(route, data={**nurse_data, "tempat_tidur_id": beds[0]}).status_code == 409

    html = nurse.get(detail).text
    assert "Riwayat perpindahan" in html and "Perpindahan sintetis" in html and "Bangsal Awal · BED-A" in html
    current, = db_rows(env, select(Kunjungan).where(Kunjungan.id == visit))
    assert current.unit_layanan_id == wards[1] and current.status == "diperiksa"
    admisi, = db_rows(env, select(AdmisiRawatInap).where(AdmisiRawatInap.kunjungan_id == visit))
    transfer, = db_rows(env, select(PerpindahanRawatInap))
    assert admisi.tempat_tidur_id == beds[1]
    assert (transfer.dari_tempat_tidur_id, transfer.ke_tempat_tidur_id, transfer.petugas_id) == (beds[0], beds[1], nurse_id)
    path = "/rawat-jalan/tabel"
    row_id = f'id="antrean-kunjungan-{visit}"'
    assert row_id not in nurse.get(f"{path}?posisi=unit:{wards[0]}").text
    queue = nurse.get(f"{path}?posisi=unit:{wards[1]}").text
    assert row_id in queue and "Rawat Inap · ICU Tujuan · BED-B" in queue and "di posisi ini" in queue
    beds_page = nurse.get("/rawat-inap/tempat-tidur").text
    assert "1 tersedia dari 3 tempat tidur" in beds_page
    assert nurse.post(f"{detail}/selesai", data={"csrf_token": nurse_data["csrf_token"]}).status_code == 303
    assert nurse.post(route, data={**nurse_data, "perpindahan_terakhir": transfer.id,
                                  "tempat_tidur_id": beds[0]}).status_code == 409
    assert nurse.get(route).status_code == 409
    assert "Perpindahan sintetis" in nurse.get(detail).text
