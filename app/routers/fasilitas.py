import re
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import StringConstraints
from sqlalchemy import JSON, delete, func, literal, or_, select, text, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db, settings
from app.models import KatalogPemeriksaan, AksesUnitPetugas, Lokasi, Organisasi, PanelLaboratorium, ParameterLaboratorium, Penjamin, PenempatanDokter, Role, UnitLayanan, User
from app.models.auth import PERAN_DOKTER
from app.services.cakupan_petugas import PERAN_PETUGAS_UNIT
from app.services.profil_fasilitas import (
    LAYANAN_BAWAAN, LAYANAN_OPSIONAL, PROFIL, Profil, layanan_efektif, pastikan_layanan_bisa_dinonaktifkan,
)
from app.services.workflow import log
from app.services.laboratorium import TIPE_HASIL, aturan_rujukan, aturan_rujukan_form, definisi_parameter, konfigurasi_panel, parameter_panel_terurut, spesimen_terpilih
from app.templating import templates

ADMIN = require_user(Role.ADMIN)
router = APIRouter(prefix="/fasilitas", dependencies=[Depends(ADMIN)])
Kode = Annotated[str, Form(), StringConstraints(strip_whitespace=True, pattern=r"^[a-zA-Z0-9_-]{1,30}$")]
Nama = Annotated[str, Form(), StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


@router.get("", response_class=HTMLResponse)
async def halaman_fasilitas(request: Request, db: AsyncSession = Depends(get_db)):
    organisasi = await db.get(Organisasi, 1)
    lokasi = (await db.scalars(select(Lokasi).order_by(Lokasi.kode))).all()
    unit = (await db.execute(
        select(UnitLayanan, Lokasi).join(Lokasi).order_by(Lokasi.kode, UnitLayanan.kode)
    )).all()
    penjamin = (await db.scalars(select(Penjamin).order_by(Penjamin.kode))).all()
    dokter = (await db.scalars(
        select(User).where(User.role.in_(PERAN_DOKTER), User.is_active.is_(True))
        .order_by(User.nama_lengkap, User.id)
    )).all()
    penempatan = (await db.execute(
        select(PenempatanDokter, User, UnitLayanan, Lokasi)
        .join(User, User.id == PenempatanDokter.dokter_id)
        .join(UnitLayanan, UnitLayanan.id == PenempatanDokter.unit_layanan_id)
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .order_by(Lokasi.kode, UnitLayanan.kode, User.nama_lengkap)
    )).all()
    petugas = (await db.scalars(
        select(User).where(User.is_active.is_(True), User.role.in_(PERAN_PETUGAS_UNIT)).order_by(User.nama_lengkap)
    )).all()
    cakupan = (await db.execute(
        select(AksesUnitPetugas, User, UnitLayanan, Lokasi)
        .join(User, User.id == AksesUnitPetugas.user_id)
        .join(UnitLayanan, UnitLayanan.id == AksesUnitPetugas.unit_layanan_id)
        .join(Lokasi, Lokasi.id == UnitLayanan.lokasi_id)
        .order_by(User.nama_lengkap, Lokasi.nama, UnitLayanan.nama)
    )).all()
    return templates.TemplateResponse(request=request, name="fasilitas.html", context={
        "active_menu": "fasilitas",
        "organisasi": organisasi,
        "profil_fasilitas": PROFIL, "layanan_opsional": LAYANAN_OPSIONAL,
        "layanan_bawaan": LAYANAN_BAWAAN[organisasi.profil],
        "layanan_per_lokasi": {item.id: layanan_efektif(organisasi.profil, item) for item in lokasi},
        "lokasi": lokasi,
        "unit": unit,
        "penjamin": penjamin,
        "dokter": dokter,
        "penempatan": penempatan,
        "petugas": petugas, "cakupan": cakupan, "pembatasan_unit": settings.batasi_akses_unit,
    })


async def simpan_master(
    db: AsyncSession, request: Request, user: User,
    data: Organisasi | Lokasi | UnitLayanan | Penjamin | PenempatanDokter, aksi: str = "create",
) -> RedirectResponse:
    db.add(data)
    try:
        await db.flush()
        await log(db, user, aksi, data.__tablename__, data.id,
                  ip=request.client.host if request.client else None)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Data sudah terdaftar atau referensi master tidak ada.") from None
    return RedirectResponse("/fasilitas", status_code=303)


@router.post("/organisasi", dependencies=[Depends(verify_csrf)])
async def ubah_organisasi(
    request: Request, nama: Nama, user: User = Depends(ADMIN),
    db: AsyncSession = Depends(get_db),
):
    organisasi = await db.get(Organisasi, 1)
    organisasi.nama = nama
    return await simpan_master(db, request, user, organisasi, "update")


@router.post("/triase", dependencies=[Depends(verify_csrf)])
async def ubah_triase(
    request: Request, skala: Annotated[int, Form(ge=3, le=5)],
    protokol: Annotated[Literal["esi", "ats"], Form()] = "esi",
    esi_zona_2: Annotated[Literal["merah", "kuning"], Form()] = "merah",
    ats_zona_2: Annotated[Literal["merah", "oranye"], Form()] = "oranye",
    ats_zona_5: Annotated[Literal["hijau", "putih"], Form()] = "hijau",
    spo2_bawah: Annotated[int | None, Form(ge=1, le=100)] = None,
    gcs_bawah: Annotated[int | None, Form(ge=4, le=15)] = None,
    sla_merah: Annotated[int | None, Form(ge=0, le=1440)] = None,
    sla_oranye: Annotated[int | None, Form(ge=0, le=1440)] = None,
    sla_kuning: Annotated[int | None, Form(ge=0, le=1440)] = None,
    sla_hijau: Annotated[int | None, Form(ge=0, le=1440)] = None,
    sla_biru: Annotated[int | None, Form(ge=0, le=1440)] = None,
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    if skala not in (3, 5):
        raise HTTPException(422, "Pilih skala 3 atau 5 warna.")
    organisasi = await db.get(Organisasi, 1)
    organisasi.skala_triase = skala
    organisasi.sop_triase = {
        "protokol": protokol, "esi_zona_2": esi_zona_2, "ats_zona_2": ats_zona_2, "ats_zona_5": ats_zona_5,
        "spo2_bawah": spo2_bawah, "gcs_bawah": gcs_bawah, "sla": {
        "merah": sla_merah, "oranye": sla_oranye, "kuning": sla_kuning, "hijau": sla_hijau, "biru": sla_biru,
    }}
    return await simpan_master(db, request, user, organisasi, "update_triase")


@router.post("/profil", dependencies=[Depends(verify_csrf)])
async def ubah_profil(
    request: Request, profil: Annotated[Profil, Form()],
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    organisasi = await db.get(Organisasi, 1, with_for_update=True)
    berubah_nonaktif = LAYANAN_BAWAAN[organisasi.profil] - LAYANAN_BAWAAN[profil]
    akan_nonaktif = {jenis: [] for jenis in LAYANAN_OPSIONAL if jenis in berubah_nonaktif}
    if akan_nonaktif:
        for lokasi in await db.scalars(select(Lokasi).where(Lokasi.organisasi_id == organisasi.id)):
            for jenis, lokasi_ids in akan_nonaktif.items():
                if getattr(lokasi, f"aktif_{jenis}") is None:
                    lokasi_ids.append(lokasi.id)
        await pastikan_layanan_bisa_dinonaktifkan(db, akan_nonaktif)
    organisasi.profil = profil
    return await simpan_master(db, request, user, organisasi, f"profil:{profil}")


StatusLayanan = Annotated[Literal["bawaan", "aktif", "nonaktif"], Form()]
NILAI_LAYANAN = {"bawaan": None, "aktif": True, "nonaktif": False}
TIPE_PANEL_LAB = Literal["panel_tarif_tunggal", "panel_tarif_per_parameter"]
PENGERJAAN_LAB = Literal["internal", "rujuk"]
LoincLab = Annotated[str, Form(max_length=10, pattern=r"^(?:[0-9]{1,8}-[0-9])?$")]
TarifLab = Annotated[int | None, Form(ge=0, le=999999999999)]
TargetTatLab = Annotated[int | None, Form(ge=1, le=10080)]
SampelLab = Annotated[str, Form(max_length=80)]


@router.get("/parameter-laboratorium", response_class=HTMLResponse)
async def master_parameter_laboratorium(
    request: Request, q: Annotated[str, Query(max_length=100)] = "",
    edit: Annotated[str | None, Query(max_length=40)] = None,
    halaman: Annotated[int, Query(ge=1, le=100000)] = 1,
    tambah: Literal["parameter", "panel"] | None = None,
    edit_panel: Annotated[int | None, Query(gt=0)] = None,
    db: AsyncSession = Depends(get_db),
):
    model = ParameterLaboratorium
    panel = PanelLaboratorium
    katalog = KatalogPemeriksaan
    kode_lama = Lokasi.panel_laboratorium["kode"].as_string()
    data = union_all(
        select(literal("parameter").label("jenis"), model.id, model.kode, model.urutan, model.definisi,
               model.definisi["nama"].as_string().label("nama"), literal("").label("lokasi"),
               literal(None, type_=JSON).label("anggota"), literal(None).label("tat_lokasi")),
        select(literal("panel"), panel.id, panel.kode, func.coalesce(panel.pengaturan["urutan"].as_integer(), 0),
               panel.pengaturan, katalog.nama, Lokasi.nama, panel.parameter, Lokasi.tat_laboratorium_menit)
        .join(Lokasi, Lokasi.id == panel.lokasi_id)
        .join(katalog, (katalog.jenis == "laboratorium") & (katalog.kode == panel.kode)),
        select(literal("panel_lama"), Lokasi.id, kode_lama, literal(0), literal(None, type_=JSON),
               katalog.nama, Lokasi.nama, Lokasi.panel_laboratorium["parameter"], Lokasi.tat_laboratorium_menit)
        .join(katalog, (katalog.jenis == "laboratorium") & (katalog.kode == kode_lama)),
    ).subquery()
    query = select(data)
    q = q.strip()
    if q:
        query = query.where(or_(*(kolom.icontains(q, autoescape=True)
                                 for kolom in (data.c.kode, data.c.nama, data.c.lokasi))))
    rows = (await db.execute(query.order_by(data.c.jenis.desc(), data.c.urutan, data.c.kode, data.c.id)
                             .offset((halaman - 1) * 50).limit(51))).all()
    kode_anggota = {item["kode_master"] for row in rows[:50] for item in (row.anggota or [])
                    if "kode_master" in item}
    definisi_anggota = {item.kode: {**item.definisi, "urutan": item.urutan} for item in await db.scalars(
        select(model).where(model.kode.in_(kode_anggota))
    )} if kode_anggota else {}
    terpilih = await db.scalar(select(model).where(model.kode == edit)) if edit else None
    panel_terpilih = await db.get(panel, edit_panel) if edit_panel else None
    if (edit and terpilih is None) or (edit_panel and panel_terpilih is None):
        raise HTTPException(404, "Parameter atau panel laboratorium tidak ditemukan.")
    mode = "parameter" if terpilih else "panel" if panel_terpilih else tambah
    def anggota_berurutan(anggota):
        hasil = []
        for posisi, item in enumerate(anggota, start=1):
            info = definisi_anggota.get(item.get("kode_master"), item)
            hasil.append({"item": item, "info": info, "urutan": item.get("urutan", info.get("urutan", posisi * 10))})
        return sorted(hasil, key=lambda nilai: nilai["urutan"])

    if panel_terpilih:
        kode_editor = {item["kode_master"] for item in panel_terpilih.parameter if item.get("kode_master")} - definisi_anggota.keys()
        if kode_editor:
            definisi_anggota.update({item.kode: {**item.definisi, "urutan": item.urutan} for item in await db.scalars(
                select(model).where(model.kode.in_(kode_editor))
            )})
    daftar_anggota = {(row.jenis, row.id): anggota_berurutan(row.anggota or []) for row in rows[:50]}
    anggota_editor = anggota_berurutan(panel_terpilih.parameter) if panel_terpilih else []
    lokasi = []
    saran_parameter = []
    saran_pemeriksaan = []
    if mode == "panel":
        lokasi = (await db.scalars(select(Lokasi).order_by(Lokasi.nama, Lokasi.id))).all()
        saran_parameter = (await db.scalars(select(model).order_by(model.urutan, model.kode).limit(100))).all()
        saran_pemeriksaan = (await db.scalars(
            select(katalog).where(katalog.jenis == "laboratorium").order_by(katalog.nama, katalog.kode).limit(100)
        )).all()
    return templates.TemplateResponse(request=request, name="master_parameter_laboratorium.html", context={
        "active_menu": "master_laboratorium", "parameter": rows[:50], "berikutnya": len(rows) > 50,
        "halaman": halaman, "q": q, "terpilih": terpilih, "tipe_hasil": TIPE_HASIL,
        "daftar_anggota": daftar_anggota, "anggota_editor": anggota_editor,
        "mode_tambah": mode, "panel_terpilih": panel_terpilih, "lokasi_panel": lokasi,
        "saran_parameter": saran_parameter, "saran_pemeriksaan": saran_pemeriksaan,
    }, headers={"Cache-Control": "no-store"})


@router.post("/parameter-laboratorium/panel", dependencies=[Depends(verify_csrf)])
async def simpan_panel_laboratorium(
    request: Request, lokasi_id: Annotated[int, Form(gt=0)],
    kode_panel: Annotated[str, Form(max_length=40)],
    nama_panel: Annotated[str, Form(max_length=150)] = "",
    id_panel: Annotated[int | None, Form(gt=0)] = None,
    tipe_tagihan: Annotated[TIPE_PANEL_LAB, Form()] = "panel_tarif_tunggal",
    urutan_tampil: Annotated[int, Form(ge=1, le=99999)] = 10,
    pengerjaan: Annotated[PENGERJAAN_LAB, Form()] = "internal",
    loinc: LoincLab = "", tarif: TarifLab = None,
    sampel: SampelLab = "", sampel_snomed: Annotated[str, Form(max_length=24)] = "",
    sampel_sistem: Annotated[Literal["http://snomed.info/sct", "http://loinc.org"], Form()] = "http://snomed.info/sct",
    tat_menit: TargetTatLab = None,
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    lokasi = await db.get(Lokasi, lokasi_id, with_for_update=True)
    if lokasi is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    kode = kode_panel.strip().upper()
    tercatat = await db.get(KatalogPemeriksaan, ("laboratorium", kode))
    katalog_baru = None
    if tercatat is None:
        if id_panel or not re.fullmatch(r"[A-Z0-9_-]{1,40}", kode) or not nama_panel.strip():
            raise HTTPException(422, "Pilih kode katalog atau isi kode dan nama pemeriksaan baru.")
        katalog_baru = KatalogPemeriksaan(jenis="laboratorium", kode=kode, nama=nama_panel.strip())
    elif nama_panel.strip() and nama_panel.strip() != tercatat.nama:
        raise HTTPException(409, "Nama tidak sesuai dengan kode pemeriksaan yang sudah terdaftar.")
    tunggal = await db.scalar(select(ParameterLaboratorium).where(ParameterLaboratorium.kode == kode))
    if tunggal and tunggal.definisi.get("pemeriksaan_tunggal"):
        raise HTTPException(409, "Kode ini sudah digunakan untuk pemeriksaan tunggal.")
    form = await request.form()
    kode_parameter, urutan = form.getlist("kode_parameter"), form.getlist("urutan_parameter")
    if len(kode_parameter) != len(urutan) or len(kode_parameter) > 12:
        raise HTTPException(422, "Isi maksimal 12 parameter panel.")
    if any(not isinstance(isi, str) or len(isi) > 40 or any(c in isi for c in "|\r\n")
           for isi in (*kode_parameter, *urutan)):
        raise HTTPException(422, "Kode atau nomor urut parameter tidak valid.")
    teks = "\n".join(f"@{kode}" + (f"|{nomor}" if nomor else "")
                     for kode, nomor in zip(kode_parameter, urutan, strict=True) if kode)
    konfigurasi = konfigurasi_panel(kode, teks)
    anggota = konfigurasi["parameter"]
    if tipe_tagihan == "panel_tarif_per_parameter":
        if tarif is not None:
            raise HTTPException(422, "Isi tarif untuk masing-masing parameter panel.")
        harga = form.getlist("tarif_parameter")
        if len(harga) != len(anggota) or any(
            not isinstance(isi, str) or not re.fullmatch(r"[0-9]{1,12}", isi) for isi in harga
        ):
            raise HTTPException(422, "Isi tarif rupiah untuk setiap parameter panel.")
        for parameter, nilai in zip(anggota, harga, strict=True):
            parameter["tarif"] = int(nilai)
    await parameter_panel_terurut(db, anggota)
    sampel, sampel_coding = await spesimen_terpilih(db, sampel_snomed, sampel, sampel_sistem, loinc)
    pengaturan = dict(tipe_tagihan=tipe_tagihan, urutan=urutan_tampil,
                      pengerjaan=pengerjaan, loinc=loinc, tarif=tarif, sampel=sampel, sampel_coding=sampel_coding, tat_menit=tat_menit)
    item = await db.get(PanelLaboratorium, id_panel, with_for_update=True) if id_panel else None
    if id_panel and (item is None or item.lokasi_id != lokasi_id or item.kode != kode):
        raise HTTPException(404, "Panel laboratorium tidak ditemukan.")
    if item is None:
        if (lokasi.panel_laboratorium or {}).get("kode") == kode:
            raise HTTPException(409, "Panel ini sudah tersimpan pada pengaturan lokasi.")
        item = PanelLaboratorium(lokasi_id=lokasi_id, kode=kode, parameter=anggota, pengaturan=pengaturan)
    else:
        item.parameter, item.pengaturan = anggota, pengaturan
    try:
        if katalog_baru is not None:
            db.add(katalog_baru)
            await db.flush()
        db.add(item)
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Panel untuk kode ini sudah terdaftar di lokasi tersebut.") from None
    await log(db, user, "ubah_panel" if id_panel else "tambah_panel", "panel_laboratorium",
              item.id, ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/fasilitas/parameter-laboratorium", status_code=303)


@router.post("/parameter-laboratorium", dependencies=[Depends(verify_csrf)])
async def simpan_parameter_laboratorium(
    request: Request, kode: Annotated[str, Form(pattern=r"^[a-zA-Z0-9_-]{1,40}$")],
    nama: Annotated[str, Form(max_length=120)], urutan: Annotated[int, Form(ge=1, le=99999)],
    tipe: Annotated[Literal["kuantitatif", "kualitatif", "deskriptif"], Form()],
    satuan: Annotated[str, Form(max_length=120)] = "", rujukan: Annotated[str, Form(max_length=120)] = "",
    metode: Annotated[str, Form(max_length=120)] = "", bawah: Annotated[str, Form(max_length=120)] = "",
    atas: Annotated[str, Form(max_length=120)] = "",
    tampilan: Annotated[Literal["", "ringkas", "narasi"], Form()] = "",
    variasi_rujukan: bool = Form(False),
    aturan_variasi: Annotated[str, Form(max_length=6000)] = "",
    pengerjaan: Annotated[PENGERJAAN_LAB, Form()] = "internal",
    loinc: LoincLab = "", tarif: TarifLab = None,
    sampel: SampelLab = "", sampel_snomed: Annotated[str, Form(max_length=24)] = "",
    sampel_sistem: Annotated[Literal["http://snomed.info/sct", "http://loinc.org"], Form()] = "http://snomed.info/sct",
    tat_menit: TargetTatLab = None,
    daftarkan_pemeriksaan: bool = Form(False),
    ubah: bool = Form(False), user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    kode = kode.upper()
    item = await db.scalar(select(ParameterLaboratorium).where(ParameterLaboratorium.kode == kode).with_for_update())
    if ubah and item is None:
        raise HTTPException(404, "Parameter laboratorium tidak ditemukan.")
    if not ubah and item is not None:
        raise HTTPException(409, "Kode parameter sudah terdaftar.")
    definisi = definisi_parameter(nama.strip(), satuan.strip(), rujukan.strip(), bawah.strip(),
                                  atas.strip(), tipe, tampilan, metode.strip())
    aturan = item.definisi.get("aturan_rujukan", []) if item else []
    if variasi_rujukan:
        form = await request.form()
        aturan = aturan_rujukan_form(form) if "editor_variasi" in form else aturan_rujukan(aturan_variasi)
    sampel, sampel_coding = await spesimen_terpilih(db, sampel_snomed, sampel, sampel_sistem, loinc)
    definisi.update(variasi_rujukan=variasi_rujukan, aturan_rujukan=aturan,
                    pengerjaan=pengerjaan, loinc=loinc, tarif=tarif, sampel=sampel, sampel_coding=sampel_coding, tat_menit=tat_menit)
    if daftarkan_pemeriksaan or item and item.definisi.get("pemeriksaan_tunggal"):
        dipakai_panel = await db.scalar(select(PanelLaboratorium.id).where(PanelLaboratorium.kode == kode).limit(1))
        panel_lama = await db.scalar(
            select(Lokasi.id).where(Lokasi.panel_laboratorium["kode"].as_string() == kode).limit(1)
        )
        if dipakai_panel or panel_lama:
            raise HTTPException(409, "Kode ini sudah digunakan untuk pemeriksaan panel.")
        katalog = await db.get(KatalogPemeriksaan, ("laboratorium", kode))
        if katalog is None:
            db.add(KatalogPemeriksaan(jenis="laboratorium", kode=kode, nama=definisi["nama"]))
        elif katalog.identitas_komponen_lab or (item and item.definisi.get("pemeriksaan_tunggal")):
            katalog.nama = definisi["nama"]
            katalog.identitas_komponen_lab = False
        elif katalog.nama != definisi["nama"]:
            raise HTTPException(409, "Nama tidak sesuai dengan kode pemeriksaan yang sudah terdaftar.")
        definisi["pemeriksaan_tunggal"] = True
    if item is None:
        item = ParameterLaboratorium(kode=kode, definisi=definisi, urutan=urutan)
        db.add(item)
    else:
        item.definisi, item.urutan = definisi, urutan
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Kode parameter sudah terdaftar.") from None
    await log(db, user, "ubah_parameter" if ubah else "tambah_parameter", "parameter_laboratorium",
              item.id, ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/fasilitas/parameter-laboratorium", status_code=303)


@router.post("/parameter-laboratorium/urutan", dependencies=[Depends(verify_csrf)])
async def simpan_urutan_parameter_laboratorium(
    request: Request,
    awal: Annotated[list[int], Form(min_length=2, max_length=50)],
    baru: Annotated[list[int], Form(min_length=2, max_length=50)],
    nomor: Annotated[list[int], Form(min_length=2, max_length=50)],
    halaman: Annotated[int, Form(ge=1)] = 1,
    q: Annotated[str, Form(max_length=100)] = "",
    jenis: Annotated[Literal["parameter", "panel"], Form()] = "parameter",
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    if len(awal) != len(baru) or len(awal) != len(set(awal)) or set(awal) != set(baru):
        raise HTTPException(422, "Susunan parameter tidak valid.")
    model = PanelLaboratorium if jenis == "panel" else ParameterLaboratorium
    kolom_urutan = (func.coalesce(PanelLaboratorium.pengaturan["urutan"].as_integer(), 0)
                    if jenis == "panel" else ParameterLaboratorium.urutan)
    # Protect the sequence while changes are validated and applied.
    if db.get_bind().dialect.name == "postgresql":
        perintah = ("LOCK TABLE panel_laboratorium IN EXCLUSIVE MODE" if jenis == "panel"
                    else "LOCK TABLE parameter_laboratorium IN EXCLUSIVE MODE")
        await db.execute(text(perintah))
    hasil = await db.execute(select(model, kolom_urutan).order_by(kolom_urutan, model.kode, model.id).limit(100000))
    items = hasil.all()
    if len(items) > 99999:
        raise HTTPException(409, "Urutan melebihi kapasitas katalog parameter.")
    id_terlihat = set(awal)
    posisi_terlihat = [posisi for posisi, (item, _) in enumerate(items) if item.id in id_terlihat]
    saat_ini = [items[posisi] for posisi in posisi_terlihat]
    if [item.id for item, _ in saat_ini] != awal or [urutan for _, urutan in saat_ini] != nomor:
        raise HTTPException(409, "Urutan telah berubah. Muat ulang halaman sebelum mengurutkan kembali.")
    item_per_id = {item.id: (item, urutan) for item, urutan in saat_ini}
    urutan_baru = items.copy()
    for posisi, id_item in zip(posisi_terlihat, baru, strict=True):
        urutan_baru[posisi] = item_per_id[id_item]
    sebelumnya = 0
    slot_awal = [urutan for _, urutan in items]
    for posisi, (slot, (item, lama)) in enumerate(zip(slot_awal, urutan_baru, strict=True)):
        maksimum = 99999 - (len(items) - posisi - 1)
        urutan = min(maksimum, max(slot, sebelumnya + 1))
        sebelumnya = urutan
        if lama != urutan:
            if jenis == "panel":
                item.pengaturan = {**(item.pengaturan or {}), "urutan": urutan}
            else:
                item.urutan = urutan
    await log(db, user, f"urutkan_{jenis}", model.__tablename__, awal[0],
              ip=request.client.host if request.client else None)
    await db.commit()
    query = urlencode({"halaman": halaman, "q": q})
    return RedirectResponse(f"/fasilitas/parameter-laboratorium?{query}", status_code=303)


@router.post("/parameter-laboratorium/{kode}/urutan", dependencies=[Depends(verify_csrf)])
async def urutkan_parameter_laboratorium(
    request: Request, kode: str, urutan: Annotated[int, Form(ge=1, le=99999)],
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    item = await db.scalar(select(ParameterLaboratorium).where(ParameterLaboratorium.kode == kode).with_for_update())
    if item is None:
        raise HTTPException(404, "Parameter laboratorium tidak ditemukan.")
    item.urutan = urutan
    await log(db, user, "urutkan_parameter", "parameter_laboratorium",
              item.id, ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/fasilitas/parameter-laboratorium", status_code=303)


@router.post("/lokasi/{lokasi_id}/laboratorium", dependencies=[Depends(verify_csrf)])
async def atur_laboratorium(
    request: Request, lokasi_id: int,
    tat_menit: Annotated[int | None, Form(ge=1, le=10080)] = None,
    kode_panel: Annotated[str, Form(max_length=40)] = "",
    parameter_panel: Annotated[str, Form(max_length=6000)] = "",
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    lokasi = await db.get(Lokasi, lokasi_id, with_for_update=True)
    if lokasi is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    kode = kode_panel.strip().upper()
    panel = konfigurasi_panel(kode, parameter_panel.strip())
    if panel and await db.get(KatalogPemeriksaan, ("laboratorium", kode)) is None:
        raise HTTPException(422, "Kode panel tidak ditemukan di katalog laboratorium.")
    if panel:
        await parameter_panel_terurut(db, panel["parameter"])
        if await db.scalar(select(PanelLaboratorium.id).where(
            PanelLaboratorium.lokasi_id == lokasi_id, PanelLaboratorium.kode == kode,
        )):
            raise HTTPException(409, "Panel ini sudah tersedia di Master Parameter Laboratorium.")
    lokasi.tat_laboratorium_menit = tat_menit
    lokasi.panel_laboratorium = panel
    return await simpan_master(db, request, user, lokasi, "atur_laboratorium")


@router.post("/lokasi/{lokasi_id}/layanan", dependencies=[Depends(verify_csrf)])
async def ubah_layanan_lokasi(
    request: Request, lokasi_id: int, laboratorium: StatusLayanan, radiologi: StatusLayanan, farmasi: StatusLayanan,
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    organisasi = await db.get(Organisasi, 1, with_for_update={"read": True})
    lokasi = await db.get(Lokasi, lokasi_id, with_for_update=True)
    if lokasi is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    perubahan = {"laboratorium": laboratorium, "radiologi": radiologi, "farmasi": farmasi}
    sebelum = layanan_efektif(organisasi.profil, lokasi)
    await pastikan_layanan_bisa_dinonaktifkan(db, {
        jenis: [lokasi.id] for jenis, status in perubahan.items()
        if sebelum[jenis] and (
            status == "nonaktif" or (status == "bawaan" and jenis not in LAYANAN_BAWAAN[organisasi.profil])
        )
    })
    for jenis, status in perubahan.items():
        setattr(lokasi, f"aktif_{jenis}", NILAI_LAYANAN[status])
    return await simpan_master(db, request, user, lokasi, "atur_layanan")


@router.post("/lokasi", dependencies=[Depends(verify_csrf)])
async def tambah_lokasi(
    request: Request, kode: Kode, nama: Nama, user: User = Depends(ADMIN),
    db: AsyncSession = Depends(get_db),
):
    lokasi = Lokasi(organisasi_id=1, kode=kode.upper(), nama=nama)
    return await simpan_master(db, request, user, lokasi)


@router.post("/unit", dependencies=[Depends(verify_csrf)])
async def tambah_unit(
    request: Request, lokasi_id: Annotated[int, Form(gt=0)], kode: Kode, nama: Nama,
    jenis: Literal["rawat_jalan", "igd"] = Form("rawat_jalan"),
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    if await db.get(Lokasi, lokasi_id) is None:
        raise HTTPException(404, "Lokasi tidak ditemukan.")
    unit = UnitLayanan(lokasi_id=lokasi_id, kode=kode.upper(), nama=nama, jenis=jenis)
    return await simpan_master(db, request, user, unit)


@router.post("/penjamin", dependencies=[Depends(verify_csrf)])
async def tambah_penjamin(
    request: Request, kode: Kode, nama: Nama, user: User = Depends(ADMIN),
    db: AsyncSession = Depends(get_db),
):
    penjamin = Penjamin(kode=kode.upper(), nama=nama)
    return await simpan_master(db, request, user, penjamin)


@router.post("/penempatan-dokter", dependencies=[Depends(verify_csrf)])
async def tempatkan_dokter(
    request: Request, dokter_id: Annotated[int, Form(gt=0)],
    unit_layanan_id: Annotated[int, Form(gt=0)],
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    dokter = await db.get(User, dokter_id)
    if dokter is None or not dokter.is_active or dokter.role not in PERAN_DOKTER:
        raise HTTPException(422, "Pilih akun dokter yang aktif.")
    if await db.get(UnitLayanan, unit_layanan_id) is None:
        raise HTTPException(404, "Unit layanan tidak ditemukan.")
    penempatan = PenempatanDokter(dokter_id=dokter_id, unit_layanan_id=unit_layanan_id)
    return await simpan_master(db, request, user, penempatan)


@router.post("/penempatan-dokter/{penempatan_id}", dependencies=[Depends(verify_csrf)])
async def ubah_status_penempatan(
    request: Request, penempatan_id: int, aktif: Annotated[bool, Form()],
    user: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    penempatan = await db.get(PenempatanDokter, penempatan_id)
    if penempatan is None:
        raise HTTPException(404, "Penempatan dokter tidak ditemukan.")
    if aktif:
        dokter = await db.get(User, penempatan.dokter_id)
        if dokter is None or not dokter.is_active or dokter.role not in PERAN_DOKTER:
            raise HTTPException(422, "Akun dokter harus aktif.")
    if penempatan.aktif == aktif:
        return RedirectResponse("/fasilitas", status_code=303)
    penempatan.aktif = aktif
    return await simpan_master(db, request, user, penempatan, "activate" if aktif else "deactivate")


@router.post("/akses-unit", dependencies=[Depends(verify_csrf)])
async def atur_akses_unit(
    request: Request, user_id: Annotated[int, Form(gt=0)], unit_id: Annotated[int, Form(gt=0)],
    aktif: Annotated[bool, Form()], admin: User = Depends(ADMIN), db: AsyncSession = Depends(get_db),
):
    if aktif:
        petugas = await db.get(User, user_id)
        if petugas is None or not petugas.is_active or petugas.role not in PERAN_PETUGAS_UNIT:
            raise HTTPException(422, "Pilih akun petugas aktif.")
        if await db.get(UnitLayanan, unit_id) is None:
            raise HTTPException(404, "Unit layanan tidak ditemukan.")
        if await db.get(AksesUnitPetugas, (user_id, unit_id)) is not None:
            return RedirectResponse("/fasilitas#akses-unit", status_code=303)
        db.add(AksesUnitPetugas(user_id=user_id, unit_layanan_id=unit_id))
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            if await db.get(AksesUnitPetugas, (user_id, unit_id)) is None:
                raise
            return RedirectResponse("/fasilitas#akses-unit", status_code=303)
    else:
        dihapus = await db.scalar(delete(AksesUnitPetugas)
            .where(AksesUnitPetugas.user_id == user_id, AksesUnitPetugas.unit_layanan_id == unit_id)
            .returning(AksesUnitPetugas.user_id))
        if dihapus is None:
            return RedirectResponse("/fasilitas#akses-unit", status_code=303)
    await log(db, admin, "grant_unit" if aktif else "revoke_unit", f"akses_unit:{unit_id}", user_id,
              ip=request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse("/fasilitas#akses-unit", status_code=303)
