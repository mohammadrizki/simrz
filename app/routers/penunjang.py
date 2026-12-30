from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import AmendemenHasilPenunjang, KatalogPemeriksaan, Kunjungan, Lokasi, Pasien, PermintaanPenunjang, Role, PemeriksaanLoinc, ParameterLaboratorium, SistemSampelLoinc, TerminologiSpesimen, User
from app.models.auth import PERAN_DOKTER, PERAN_PENUNJANG
from app.services import cakupan_petugas as cakupan
from app.services.label_spesimen import UKURAN_STIKER, barcode_spesimen, identitas_spesimen_baru, ukuran_stiker_bawaan
from app.services.kunjungan import kunjungan_untuk_order, menit_berlalu, sebagai_utc
from app.services.laboratorium import LABEL_HASIL_KRITIS, NilaiKuantitatifTidakValid, SISTEM_LOINC, SISTEM_SNOMED_CT, SPESIMEN_SNOMED, aturan_order_komponen_lab, kode_lab_aktif, hasil_parameter, panel_dengan_rujukan, panel_pesanan, persyaratan_spesimen, persyaratan_spesimen_banyak, ringkas_parameter, spesimen_terpilih
from app.services.profil_fasilitas import layanan_lokasi
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/penunjang")
Jenis = Literal["laboratorium", "radiologi"]
PERAN_PEMINTA = (*PERAN_DOKTER, Role.ADMIN)
peminta = require_user(*PERAN_PEMINTA)
pelaksana = require_user(Role.ADMIN, *PERAN_PENUNJANG)


def pastikan_pelaksana(user: User, jenis: Jenis) -> None:
    if user.role != Role.ADMIN and user.role.value != jenis:
        raise HTTPException(403, "Layanan penunjang ini di luar peran Anda.")


def permintaan_untuk_pelaksana(jenis: Jenis, user: User):
    return (
        select(PermintaanPenunjang, Pasien, Kunjungan)
        .join(Kunjungan, Kunjungan.id == PermintaanPenunjang.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .where(PermintaanPenunjang.jenis == jenis, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )


@router.get("/{jenis}", response_class=HTMLResponse)
async def antrean(
    request: Request, jenis: Jenis, riwayat: bool = False,
    sebelum: Annotated[int | None, Query(gt=0)] = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    query = permintaan_untuk_pelaksana(jenis, user)
    berikut = None
    if riwayat:
        query = query.where(PermintaanPenunjang.status == "selesai")
        if sebelum is not None:
            query = query.where(PermintaanPenunjang.id < sebelum)
        rows = (await db.execute(query.order_by(PermintaanPenunjang.id.desc()).limit(51))).all()
        if len(rows) > 50:
            berikut = rows[49].PermintaanPenunjang.id
            rows = rows[:50]
    else:
        rows = (await db.execute(query.where(PermintaanPenunjang.status.in_(("menunggu", "diproses")))
                                 .order_by(PermintaanPenunjang.dibuat_at, PermintaanPenunjang.id))).all()
    return templates.TemplateResponse(request=request, name="penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "antrean": rows, "riwayat": riwayat, "berikut": berikut},
        headers={"Cache-Control": "no-store"})


@router.post("/katalog", dependencies=[Depends(verify_csrf)])
async def cari_katalog(
    jenis: Annotated[Jenis, Form()], q: Annotated[str, Form(max_length=150)] = "",
    kunjungan_id: Annotated[int | None, Form(gt=0)] = None,
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    istilah = q.strip()
    lokasi_id = None
    if kunjungan_id is not None:
        lokasi_id = await db.scalar(select(Kunjungan.lokasi_id).where(
            Kunjungan.id == kunjungan_id, kunjungan_untuk_order(),
            cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
        ))
        if lokasi_id is None:
            raise HTTPException(404, "Kunjungan tidak ditemukan.")
    hasil = []
    if len(istilah) != 1:
        katalog = KatalogPemeriksaan
        query = select(katalog.kode, katalog.nama).where(
            katalog.jenis == jenis, katalog.aktif.is_(True), katalog.identitas_komponen_lab.is_(False),
        )
        if jenis == "laboratorium":
            query = query.where(kode_lab_aktif(lokasi_id))
            tersembunyi, terpisah = await aturan_order_komponen_lab(db, lokasi_id)
            if tersembunyi or terpisah:
                query = query.where(katalog.kode.not_in(tersembunyi.union(terpisah)))
            if terpisah:
                parameter = ParameterLaboratorium
                query = query.union_all(select(parameter.kode, parameter.definisi["nama"].as_string().label("nama"))
                                        .where(parameter.kode.in_(terpisah), parameter.aktif.is_(True)))
        pilihan = query.subquery()
        hasil = (await db.execute(select(pilihan.c.kode, pilihan.c.nama).where(
            or_(pilihan.c.kode.istartswith(istilah, autoescape=True),
                pilihan.c.nama.icontains(istilah, autoescape=True)),
        ).order_by((pilihan.c.kode == istilah.upper()).desc(), pilihan.c.nama, pilihan.c.kode)
            .limit(8))).mappings().all()
    return JSONResponse([dict(row) for row in hasil], headers={"Cache-Control": "no-store"})


async def pilih_pemeriksaan_order(db, jenis, kode, aturan_lab, lokasi_id):
    katalog = await db.get(KatalogPemeriksaan, (jenis, kode), with_for_update={"read": True})
    paket, terpisah = aturan_lab
    if jenis != "laboratorium":
        return (katalog.nama if katalog and katalog.aktif else None), None
    if katalog and not await db.scalar(select(KatalogPemeriksaan.kode).where(
        KatalogPemeriksaan.jenis == jenis, KatalogPemeriksaan.kode == kode, kode_lab_aktif(lokasi_id),
    )):
        return None, None
    if kode in paket:
        raise HTTPException(422, "Pemeriksaan ini dipesan melalui panel tarif tunggal.")
    if kode not in terpisah:
        return (katalog.nama if katalog and not katalog.identitas_komponen_lab else None), None
    parameter = await db.scalar(select(ParameterLaboratorium).where(
        ParameterLaboratorium.kode == kode, ParameterLaboratorium.aktif.is_(True),
    ).with_for_update(read=True))
    if parameter is None:
        return None, None
    tarif = terpisah[kode]
    if len(tarif) > 1:
        raise HTTPException(409, "Tarif komponen berbeda antar panel di lokasi ini. Samakan tarif di master laboratorium.")
    nama = parameter.definisi["nama"]
    if katalog is None:
        try:
            async with db.begin_nested():
                db.add(KatalogPemeriksaan(jenis=jenis, kode=kode, nama=nama, identitas_komponen_lab=True))
        except IntegrityError:
            if await db.get(KatalogPemeriksaan, (jenis, kode)) is None:
                raise
    return nama, {**parameter.definisi, "kode_master": kode, "urutan": parameter.urutan, "tarif": next(iter(tarif))}


@router.post("/kunjungan/{kunjungan_id}", dependencies=[Depends(verify_csrf)])
async def buat_permintaan(
    request: Request, kunjungan_id: int, jenis: Annotated[Jenis, Form()],
    pemeriksaan: Annotated[str, Form(min_length=1, max_length=150)],
    kode_pemeriksaan: Annotated[str | None, Form(max_length=40)] = None,
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    pemeriksaan = pemeriksaan.strip()
    if not pemeriksaan:
        raise HTTPException(422, "Isi nama pemeriksaan.")
    kode_pemeriksaan = (kode_pemeriksaan or "").strip().upper() or None
    kunjungan = await kunci_kunjungan_penunjang(db, user, kunjungan_id)
    if kunjungan.status != "diperiksa":
        raise HTTPException(409, "Mulai pemeriksaan sebelum membuat permintaan penunjang.")
    aktif = await layanan_lokasi(db, kunjungan.lokasi_id, pesanan_baru=True)
    if not aktif[jenis]:
        raise HTTPException(409, "Layanan ini nonaktif untuk permintaan baru di lokasi kunjungan.")
    pasien_id = kunjungan.pasien_id
    konfigurasi = None
    if kode_pemeriksaan:
        aturan = await aturan_order_komponen_lab(db, kunjungan.lokasi_id) if jenis == "laboratorium" else (set(), {})
        nama, konfigurasi = await pilih_pemeriksaan_order(db, jenis, kode_pemeriksaan, aturan, kunjungan.lokasi_id)
        if nama is None:
            raise HTTPException(422, "Kode pemeriksaan tidak tersedia untuk layanan ini.")
        if nama != pemeriksaan:
            raise HTTPException(409, "Nama pada katalog telah berubah. Pilih kembali pemeriksaan.")
    order = PermintaanPenunjang(kunjungan_id=kunjungan_id, peminta_id=user.id, jenis=jenis,
                                pemeriksaan=pemeriksaan, kode_pemeriksaan=kode_pemeriksaan,
                                konfigurasi_komponen_lab=konfigurasi)
    db.add(order)
    await db.flush()
    await log(db, user, "create", "permintaan_penunjang", order.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)


async def kunci_kunjungan_penunjang(db: AsyncSession, user: User, kunjungan_id: int):
    row = (await db.execute(
        update(Kunjungan).where(
            Kunjungan.id == kunjungan_id, kunjungan_untuk_order(),
            cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user),
        ).values(status=Kunjungan.status).returning(Kunjungan.pasien_id, Kunjungan.status, Kunjungan.lokasi_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    return row


class PemeriksaanSOAP(BaseModel):
    jenis: Jenis
    kode: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=40)]
    nama: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    keterangan: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    informasi_klinis: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class KirimanPenunjangSOAP(BaseModel):
    id_permintaan: UUID
    item: Annotated[list[PemeriksaanSOAP], Field(min_length=1, max_length=50)]


@router.post("/kunjungan/{kunjungan_id}/soap", dependencies=[Depends(verify_csrf)])
async def kirim_penunjang_soap(
    request: Request, kunjungan_id: int, kiriman: KirimanPenunjangSOAP,
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    if len({(item.jenis, item.kode) for item in kiriman.item}) != len(kiriman.item):
        raise HTTPException(422, "Daftar pemeriksaan memuat pilihan ganda.")
    kunjungan = await kunci_kunjungan_penunjang(db, user, kunjungan_id)
    ids = [kiriman.id_permintaan, *(uuid5(kiriman.id_permintaan, f"penunjang:{i}") for i in range(1, len(kiriman.item)))]
    tersimpan = {row.id_permintaan: row for row in await db.scalars(
        select(PermintaanPenunjang).where(PermintaanPenunjang.id_permintaan.in_(ids)),
    )}
    if tersimpan:
        if await db.scalar(select(PermintaanPenunjang.id).where(
            PermintaanPenunjang.id_permintaan == uuid5(ids[0], f"penunjang:{len(ids)}"),
        )):
            raise HTTPException(409, "Daftar berbeda dari pengiriman sebelumnya.")
        for id_item, item in zip(ids, kiriman.item, strict=True):
            row = tersimpan.get(id_item)
            if row is None or (
                row.kunjungan_id, row.peminta_id, row.jenis, row.kode_pemeriksaan, row.pemeriksaan,
                row.keterangan, row.informasi_klinis,
            ) != (kunjungan_id, user.id, item.jenis, item.kode, item.nama, item.keterangan or None,
                  item.informasi_klinis or None):
                raise HTTPException(409, "Daftar berbeda dari pengiriman sebelumnya.")
    else:
        if kunjungan.status != "diperiksa":
            raise HTTPException(409, "Permintaan penunjang hanya dapat dikirim saat kunjungan diperiksa.")
        aktif = await layanan_lokasi(db, kunjungan.lokasi_id, pesanan_baru=True)
        if any(not aktif[item.jenis] for item in kiriman.item):
            raise HTTPException(409, "Sebagian layanan nonaktif untuk permintaan baru di lokasi kunjungan.")
        aturan = (await aturan_order_komponen_lab(db, kunjungan.lokasi_id)
                  if any(item.jenis == "laboratorium" for item in kiriman.item) else (set(), {}))
        orders = []
        for id_item, item in zip(ids, kiriman.item, strict=True):
            nama, konfigurasi = await pilih_pemeriksaan_order(db, item.jenis, item.kode, aturan, kunjungan.lokasi_id)
            if nama != item.nama:
                raise HTTPException(409, "Katalog telah berubah. Pilih ulang parameter sebelum mengirim.")
            orders.append(PermintaanPenunjang(
                kunjungan_id=kunjungan_id, peminta_id=user.id, id_permintaan=id_item,
                jenis=item.jenis, kode_pemeriksaan=item.kode, pemeriksaan=item.nama,
                konfigurasi_komponen_lab=konfigurasi,
                keterangan=item.keterangan or None, informasi_klinis=item.informasi_klinis or None,
            ))
        db.add_all(orders)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            if await db.scalar(select(PermintaanPenunjang.id).where(PermintaanPenunjang.id_permintaan.in_(ids)).limit(1)):
                raise HTTPException(409, "Nomor pengiriman sudah digunakan.") from None
            raise
        for order in orders:
            await log(db, user, "create", "permintaan_penunjang", order.id, kunjungan.pasien_id,
                      request.client.host if request.client else None)
        await db.commit()
    return JSONResponse({"jumlah": len(ids), "id_permintaan_berikut": str(uuid4())},
                        status_code=200 if tersimpan else 201, headers={"Cache-Control": "no-store"})


async def transisi(
    request: Request, db: AsyncSession, user: User, order_id: int,
    asal: str, tujuan: str, jenis: Jenis | None = None, *, hasil: str | None = None,
):
    query = (select(Kunjungan.pasien_id, Kunjungan.id)
             .join(PermintaanPenunjang, PermintaanPenunjang.kunjungan_id == Kunjungan.id)
             .where(PermintaanPenunjang.id == order_id, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user)))
    if jenis is not None:
        query = query.where(PermintaanPenunjang.jenis == jenis)
    kunjungan = (await db.execute(query)).one_or_none()
    if kunjungan is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    nilai = {"status": tujuan}
    if hasil is not None:
        nilai.update(hasil=hasil, hasil_oleh_id=user.id, hasil_at=func.now())
    id_diubah = await db.scalar(
        update(PermintaanPenunjang)
        .where(PermintaanPenunjang.id == order_id, PermintaanPenunjang.status == asal,
               PermintaanPenunjang.kunjungan_id.in_(
                   select(Kunjungan.id).where(Kunjungan.id == kunjungan.id,
                                              cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))))
        .values(**nilai).returning(PermintaanPenunjang.id)
    )
    if id_diubah is None:
        raise HTTPException(409, "Status permintaan telah berubah. Muat ulang halaman.")
    await log(db, user, tujuan, "permintaan_penunjang", order_id, kunjungan.pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return kunjungan


async def data_pesanan_lab(db, user, order_id, *, kunci=False):
    pastikan_pelaksana(user, "laboratorium")
    if kunci:
        kunjungan = select(Kunjungan.id).where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        terkunci = await db.scalar(
            update(PermintaanPenunjang).where(
                PermintaanPenunjang.id == order_id, PermintaanPenunjang.jenis == "laboratorium",
                PermintaanPenunjang.kunjungan_id.in_(kunjungan),
            ).values(status=PermintaanPenunjang.status).returning(PermintaanPenunjang.id)
        )
        if terkunci is None:
            raise HTTPException(404, "Pesanan laboratorium tidak ditemukan.")
    row = (await db.execute(
        permintaan_untuk_pelaksana("laboratorium", user)
        .add_columns(Lokasi).join(Lokasi, Lokasi.id == Kunjungan.lokasi_id)
        .where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Pesanan laboratorium tidak ditemukan.")
    return row


class SaranLoinc(BaseModel):
    kode: str
    nama: str


_PADANAN_LOINC = {
    "darah lengkap": "cbc", "hitung darah lengkap": "cbc", "gula darah": "glucose blood",
    "gula darah puasa": "glucose fasting", "hemoglobin": "hemoglobin",
    "trombosit": "platelet", "leukosit": "leukocyte", "eritrosit": "erythrocyte",
    "kreatinin": "creatinine", "ureum": "urea", "urin lengkap": "urinalysis",
    "kolesterol": "cholesterol", "trigliserida": "triglyceride", "asam urat": "urate",
}


@router.get("/laboratorium/katalog-loinc", response_model=list[SaranLoinc])
async def cari_loinc_lab(
    response: Response, q: Annotated[str, Query(max_length=150)] = "",
    panel: bool = False, user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, "laboratorium")
    response.headers["Cache-Control"] = "no-store"
    istilah = " ".join(q.lower().split())
    if len(istilah) < 2:
        return []
    padanan = _PADANAN_LOINC.get(istilah, istilah)
    tabel = PemeriksaanLoinc
    kata = [tabel.pencarian.contains(token, autoescape=True) for token in padanan.split()]
    dari_nama = tabel.nama.istartswith(padanan, autoescape=True)
    dari_kode = tabel.kode.startswith(istilah, autoescape=True)
    kandidat = select(tabel.kode, tabel.nama).where(or_(dari_kode, and_(*kata)))
    kandidat = kandidat.order_by(case((tabel.kode == istilah, 0), (dari_kode, 1), else_=2),
                                  tabel.panel != panel, dari_nama.desc(), tabel.peringkat.asc().nulls_last(), func.length(tabel.nama),
                                  tabel.nama, tabel.kode).limit(10)
    return [SaranLoinc(kode=kode, nama=nama) for kode, nama in (await db.execute(kandidat)).all()]


class SaranSpesimen(BaseModel):
    system: str
    code: str
    label: str


@router.get("/laboratorium/katalog-spesimen", response_model=list[SaranSpesimen])
async def cari_spesimen_lab(
    response: Response, q: Annotated[str, Query(max_length=80)] = "",
    mode: Literal["aktual", "master"] = "aktual",
    loinc: Annotated[str, Query(max_length=10)] = "",
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, "laboratorium")
    response.headers["Cache-Control"] = "no-store"
    istilah = q.strip().casefold()
    if len(istilah) < 2:
        return []
    model = TerminologiSpesimen
    cakupan_kode = model.sistem == SISTEM_SNOMED_CT
    if mode == "master" and loinc:
        terkait = select(SistemSampelLoinc.kode).where(SistemSampelLoinc.pemeriksaan == loinc)
        cakupan_kode = or_(cakupan_kode, (model.sistem == SISTEM_LOINC) & model.kode.in_(terkait))
    rows = (await db.scalars(select(model).where(
        cakupan_kode,
        or_(model.kode.istartswith(istilah, autoescape=True),
            model.label.icontains(istilah, autoescape=True),
            model.display.icontains(istilah, autoescape=True)),
    ).order_by(case((model.kode == istilah.upper(), 0),
                    (model.label.istartswith(istilah, autoescape=True), 1), else_=2),
               model.label, model.kode).limit(12))).all()
    hasil = {
        (SISTEM_SNOMED_CT, kode): SaranSpesimen(system=SISTEM_SNOMED_CT, code=kode, label=label)
        for kode, (label, display) in SPESIMEN_SNOMED.items()
        if any(istilah in teks.casefold() for teks in (kode, label, display))
    }
    for item in rows:
        hasil.setdefault((item.sistem, item.kode), SaranSpesimen(system=item.sistem, code=item.kode, label=item.label))
    return sorted(hasil.values(), key=lambda item: (
        item.code.casefold() != istilah, not item.label.casefold().startswith(istilah), item.label.casefold(), item.code,
    ))[:12]


async def data_label_kunjungan(db, order, kunjungan, lokasi, *, semua):
    orders = [order]
    batas = 50
    if semua:
        orders.extend(await db.scalars(select(PermintaanPenunjang).where(
            PermintaanPenunjang.kunjungan_id == kunjungan.id,
            PermintaanPenunjang.jenis == "laboratorium",
            PermintaanPenunjang.id != order.id,
            PermintaanPenunjang.status.in_(("menunggu", "diproses")),
        ).order_by(PermintaanPenunjang.id).limit(batas)))
    ada_lainnya = len(orders) > batas
    orders = orders[:batas]
    kebutuhan = await persyaratan_spesimen_banyak(
        db, lokasi, [(item.kode_pemeriksaan, item.konfigurasi_komponen_lab) for item in orders],
    )
    spesimen = []
    for item, (sampel, _, _) in zip(orders, kebutuhan, strict=True):
        terkini = (item.riwayat_spesimen or [{}])[-1]
        if item.spesimen_status in ("diambil", "diterima"):
            identitas, jenis = terkini.get("identitas", ""), terkini.get("jenis", "")
        elif item.status == "menunggu" and item.spesimen_status in (None, "ulang"):
            identitas, jenis = identitas_spesimen_baru(item), sampel
        else:
            identitas, jenis = "", ""
        spesimen.append({"order_id": item.id, "pemeriksaan": item.pemeriksaan, "identitas": identitas,
                         "jenis": jenis, "status": item.spesimen_status})
    return spesimen, ada_lainnya


@router.get("/laboratorium/{order_id}/spesimen", response_class=HTMLResponse)
async def spesimen_lab(request: Request, order_id: int, user: User = Depends(pelaksana),
                       db: AsyncSession = Depends(get_db)):
    order, pasien, kunjungan, lokasi = await data_pesanan_lab(db, user, order_id)
    akhir_tat = sebagai_utc(order.hasil_at) if order.hasil_at else datetime.now(UTC)
    durasi = menit_berlalu(order.spesimen_diterima_at, akhir_tat)
    sampel, target, sampel_coding = await persyaratan_spesimen(db, lokasi, order.kode_pemeriksaan, order.konfigurasi_komponen_lab)
    terkait = []
    if order.status == "menunggu" and order.spesimen_status in (None, "ulang"):
        spesimen, _ = await data_label_kunjungan(db, order, kunjungan, lokasi, semua=True)
        terkait = [item for item in spesimen if item["order_id"] != order.id and item["identitas"]]
    return templates.TemplateResponse(
        request=request, name="spesimen_laboratorium.html",
        context={"active_menu": "worklist_laboratorium", "order": order, "pasien": pasien,
                 "durasi_tat": durasi, "sampel_dibutuhkan": sampel, "sampel_coding": sampel_coding,
                 "target_pemeriksaan": target,
                 "identitas_otomatis": identitas_spesimen_baru(order), "spesimen_terkait": terkait},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/laboratorium/{order_id}/spesimen/label", response_class=HTMLResponse)
async def label_spesimen_lab(
    request: Request, order_id: int, semua: bool = False,
    ukuran: Literal["tabung", "pot", "wadah"] | None = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    order, pasien, kunjungan, lokasi = await data_pesanan_lab(db, user, order_id)
    spesimen, ada_lainnya = await data_label_kunjungan(db, order, kunjungan, lokasi, semua=semua)
    ukuran = ukuran or ukuran_stiker_bawaan(spesimen[0]["jenis"] or "")
    lebar_mm, tinggi_mm, _ = UKURAN_STIKER[ukuran]
    labels = []
    menunggu = []
    terlalu_panjang = []
    for item in spesimen:
        barcode = barcode_spesimen(item["identitas"]) if item["status"] == "diterima" and item["jenis"] else None
        if not barcode:
            menunggu.append(item)
        elif barcode[0] * 0.19 > lebar_mm - 2:
            terlalu_panjang.append(item)
        else:
            labels.append({**item, "lebar": barcode[0], "batang": barcode[1],
                           "ukuran_saran": ukuran_stiker_bawaan(item["jenis"])})
    return templates.TemplateResponse(
        request=request, name="label_spesimen.html",
        context={"order": order, "pasien": pasien, "labels": labels, "menunggu": menunggu,
                 "ada_lainnya": ada_lainnya, "semua": semua, "ukuran": ukuran,
                 "ukuran_stiker": UKURAN_STIKER, "lebar_mm": lebar_mm, "tinggi_mm": tinggi_mm,
                 "terlalu_panjang": terlalu_panjang},
        headers={"Cache-Control": "no-store"},
    )


TRANSISI_SPESIMEN = {
    "diambil": (None, "ulang"),
    "diterima": (None, "diambil"),
    "ditolak": (None, "diambil", "diterima"),
    "ulang": ("ditolak",),
}


@router.post("/laboratorium/{order_id}/spesimen", dependencies=[Depends(verify_csrf)])
async def catat_spesimen_lab(
    request: Request, order_id: int,
    aksi: Annotated[Literal["diambil", "diterima", "ditolak", "ulang"], Form()],
    versi: Annotated[int, Form(ge=0)],
    identitas: Annotated[str, Form(max_length=80)] = "",
    jenis_spesimen: Annotated[str, Form(max_length=80)] = "",
    spesimen_snomed: Annotated[str, Form(max_length=18)] = "",
    alasan: Annotated[str, Form(max_length=500)] = "",
    barcode_dipindai: Annotated[str, Form(max_length=100)] = "",
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    order, pasien, kunjungan, lokasi = await data_pesanan_lab(db, user, order_id, kunci=True)
    riwayat = order.riwayat_spesimen or []
    if order.status != "menunggu" or versi != len(riwayat) or order.spesimen_status not in TRANSISI_SPESIMEN[aksi]:
        raise HTTPException(409, "Keadaan spesimen telah berubah. Muat ulang pesanan.")
    aktif = await layanan_lokasi(db, kunjungan.lokasi_id)
    if not aktif["laboratorium"]:
        raise HTTPException(409, "Layanan laboratorium tidak aktif di lokasi ini.")
    identitas, alasan = identitas.strip(), alasan.strip()
    jenis_spesimen, coding = await spesimen_terpilih(db, spesimen_snomed, jenis_spesimen)
    if aksi != "ulang" and order.spesimen_status in (None, "ulang"):
        otomatis = identitas_spesimen_baru(order)
        if identitas.startswith("SP-") and identitas != otomatis:
            raise HTTPException(422, "ID spesimen otomatis tidak sesuai dengan pesanan atau percobaan pengambilan ini.")
        identitas = identitas or otomatis
        if not jenis_spesimen:
            jenis_spesimen, _, referensi = await persyaratan_spesimen(
                db, lokasi, order.kode_pemeriksaan, order.konfigurasi_komponen_lab,
            )
            if referensi and referensi["system"] == SISTEM_SNOMED_CT:
                coding = referensi
    if aksi in ("diterima", "ditolak") and order.spesimen_status in ("diambil", "diterima"):
        identitas = riwayat[-1]["identitas"]
        jenis_spesimen = riwayat[-1]["jenis"]
        coding = riwayat[-1].get("coding")
    if aksi != "ulang" and not (identitas and jenis_spesimen):
        raise HTTPException(422, "Isi identitas dan jenis spesimen.")
    hasil_pindai = barcode_dipindai.strip()
    if aksi == "diterima" and hasil_pindai and hasil_pindai != identitas:
        raise HTTPException(422, "Hasil pindai berbeda dari ID spesimen pada pesanan ini.")
    if aksi == "ditolak" and not alasan:
        raise HTTPException(422, "Isi alasan penolakan spesimen.")
    if aksi in ("diambil", "diterima") and order.spesimen_status in (None, "ulang") and any(
        entri["identitas"] == identitas for entri in riwayat
    ):
        raise HTTPException(422, "Gunakan identitas baru untuk spesimen pengganti.")
    waktu = datetime.now(UTC)
    order.spesimen_status = aksi
    order.riwayat_spesimen = [*riwayat, {
        "aksi": aksi, "identitas": identitas, "jenis": jenis_spesimen, "coding": coding, "alasan": alasan,
        "waktu": waktu.isoformat(), "petugas_id": user.id, "petugas": user.nama_lengkap,
    }]
    if aksi == "diterima":
        if hasil_pindai:
            order.riwayat_spesimen[-1]["barcode_terverifikasi"] = True
        order.spesimen_diterima_at = waktu
        _, order.tat_target_menit, _ = await persyaratan_spesimen(db, lokasi, order.kode_pemeriksaan, order.konfigurasi_komponen_lab)
    elif aksi == "ditolak":
        order.spesimen_diterima_at = None
        order.tat_target_menit = None
    await log(db, user, f"spesimen_{aksi}", "permintaan_penunjang", order_id, pasien.id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)


@router.post("/laboratorium/{order_id}/notifikasi-kritis", dependencies=[Depends(verify_csrf)])
async def catat_notifikasi_kritis(
    request: Request, order_id: int, aksi: Annotated[Literal["hubungi", "konfirmasi"], Form()],
    penerima: Annotated[str, Form(max_length=150)] = "",
    catatan: Annotated[str, Form(max_length=500)] = "",
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    order, pasien, _, _ = await data_pesanan_lab(db, user, order_id, kunci=True)
    notifikasi = dict(order.notifikasi_kritis or {})
    if not order.kritis_terbuka or (aksi == "konfirmasi") != bool(notifikasi.get("hubungi")):
        raise HTTPException(409, "Tahap tindak lanjut sudah berubah.")
    penerima = penerima.strip()
    if aksi == "hubungi" and not penerima:
        raise HTTPException(422, "Isi nama tenaga klinis yang dihubungi.")
    notifikasi[aksi] = {
        "waktu": datetime.now(UTC).isoformat(), "petugas": user.nama_lengkap, "petugas_id": user.id,
        "penerima": penerima or notifikasi.get("hubungi", {}).get("penerima"), "catatan": catatan.strip(),
    }
    order.notifikasi_kritis = notifikasi
    if aksi == "konfirmasi":
        order.kritis_terbuka = False
    await log(db, user, f"kritis_{aksi}", "permintaan_penunjang", order_id, pasien.id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)


def tanggal_spesimen(order):
    for entri in reversed(order.riwayat_spesimen or []):
        if entri["aksi"] == "diambil":
            return datetime.fromisoformat(entri["waktu"]).date()
        if entri["aksi"] in ("ulang", "ditolak"):
            break
    waktu = order.spesimen_diterima_at or order.dibuat_at
    return sebagai_utc(waktu).date()


@router.get("/{jenis}/{order_id}/hasil", response_class=HTMLResponse)
async def formulir_hasil(
    request: Request, jenis: Jenis, order_id: int,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    row = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user).where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    if row.PermintaanPenunjang.status != "diproses":
        raise HTTPException(409, "Hasil dapat diisi saat pemeriksaan diproses.")
    panel = []
    tanggal_acuan = None
    pakai_usia_jam = False
    if jenis == "laboratorium":
        lokasi = await db.get(Lokasi, row.Kunjungan.lokasi_id)
        panel = await panel_pesanan(db, lokasi, row.PermintaanPenunjang.kode_pemeriksaan,
                                    row.PermintaanPenunjang.konfigurasi_komponen_lab)
        if any(item.get("variasi_rujukan") for item in panel):
            tanggal_acuan = tanggal_spesimen(row.PermintaanPenunjang)
            pakai_usia_jam = any(
                aturan["satuan"] == "jam" for item in panel if item.get("variasi_rujukan")
                for aturan in item.get("aturan_rujukan", [])
            )
            panel = panel_dengan_rujukan(panel, row.Pasien, tanggal_acuan)
    return tampilkan_formulir_hasil(
        request, jenis, row.PermintaanPenunjang, row.Pasien, panel, tanggal_acuan, pakai_usia_jam,
    )


def tampilkan_formulir_hasil(request, jenis, order, pasien, panel, tanggal_acuan, pakai_usia_jam,
                            *, form=None, pesan=None, baris_salah=None, status_code=200):
    isian = {}
    if form is not None:
        for nama in ("parameter_hasil", "nilai_hasil", "satuan_hasil", "rujukan_hasil", "catatan_hasil",
                     "tipe_hasil", "tampilan_hasil"):
            isian[nama] = [nilai if isinstance(nilai, str) else "" for nilai in form.getlist(nama)]
        for nama in ("hasil", "hasil_kritis", "usia_jam_lab"):
            nilai = form.get(nama)
            isian[nama] = nilai if isinstance(nilai, str) else ""
    return templates.TemplateResponse(
        request=request, name="hasil_penunjang.html", status_code=status_code,
        context={"active_menu": jenis, "jenis": jenis, "order": order, "pasien": pasien, "panel_lab": panel,
                 "tanggal_acuan_lab": tanggal_acuan, "pakai_usia_jam": pakai_usia_jam,
                 "isian": isian, "pesan_validasi": pesan, "baris_salah": baris_salah},
        headers={"Cache-Control": "no-store"},
    )


def kueri_amendemen():
    return (
        select(AmendemenHasilPenunjang, User.nama_lengkap)
        .join(User, User.id == AmendemenHasilPenunjang.petugas_id)
        .order_by(AmendemenHasilPenunjang.id.desc())
    )


@router.get("/{jenis}/{order_id}/amendemen", response_class=HTMLResponse)
async def formulir_amendemen(
    request: Request, jenis: Jenis, order_id: int,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    row = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user).where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    order, pasien, kunjungan = row
    if order.status != "selesai" or order.hasil is None:
        raise HTTPException(409, "Amendemen memerlukan hasil yang sudah diterbitkan.")
    riwayat = (await db.execute(kueri_amendemen()
                               .where(AmendemenHasilPenunjang.permintaan_id == order_id))).all()
    penerbit = await db.scalar(select(User.nama_lengkap).where(User.id == order.hasil_oleh_id))
    await log(db, user, "view_result", "permintaan_penunjang", order.id, kunjungan.pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="amendemen_hasil_penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "order": order, "pasien": pasien,
                 "penerbit": penerbit, "riwayat": riwayat},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{jenis}/{order_id}/amendemen", dependencies=[Depends(verify_csrf)])
async def terbitkan_amendemen(
    request: Request, jenis: Jenis, order_id: int,
    hasil: Annotated[str, Form(min_length=1, max_length=5000)],
    alasan: Annotated[str, Form(min_length=1, max_length=500)],
    versi_awal: Annotated[int, Form(ge=0)],
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    hasil, alasan = hasil.strip(), alasan.strip()
    if not hasil or not alasan:
        raise HTTPException(422, "Isi hasil lengkap dan alasan amendemen.")
    cakupan_order = PermintaanPenunjang.kunjungan_id.in_(
        select(Kunjungan.id).where(cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )
    cocok = (PermintaanPenunjang.id == order_id, PermintaanPenunjang.jenis == jenis, cakupan_order)
    # Lock the request before checking the current version and appending a replacement.
    order = (await db.execute(
        update(PermintaanPenunjang).where(*cocok, PermintaanPenunjang.status == "selesai",
                                         PermintaanPenunjang.hasil.is_not(None))
        .values(status=PermintaanPenunjang.status)
        .returning(PermintaanPenunjang.kunjungan_id, PermintaanPenunjang.hasil)
    )).one_or_none()
    if order is None:
        if await db.scalar(select(PermintaanPenunjang.id).where(*cocok)) is None:
            raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
        raise HTTPException(409, "Amendemen memerlukan hasil yang sudah diterbitkan.")
    terakhir = await db.scalar(
        select(AmendemenHasilPenunjang).where(AmendemenHasilPenunjang.permintaan_id == order_id)
        .order_by(AmendemenHasilPenunjang.id.desc()).limit(1)
    )
    if (terakhir.id if terakhir else 0) != versi_awal:
        raise HTTPException(409, "Hasil telah diperbarui. Buka versi terbaru sebelum menerbitkan amendemen.")
    if hasil == (terakhir.hasil if terakhir else order.hasil):
        raise HTTPException(422, "Isi amendemen harus berbeda dari hasil yang berlaku.")
    amendemen = AmendemenHasilPenunjang(permintaan_id=order_id, petugas_id=user.id, hasil=hasil, alasan=alasan)
    db.add(amendemen)
    await db.flush()
    pasien_id = await db.scalar(select(Kunjungan.pasien_id).where(Kunjungan.id == order.kunjungan_id))
    await log(db, user, "amend", "amendemen_hasil_penunjang", amendemen.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/penunjang/{jenis}/{order_id}/amendemen", status_code=303)


@router.post("/{jenis}/{order_id}/status", dependencies=[Depends(verify_csrf)])
async def ubah_status(
    request: Request, jenis: Jenis, order_id: int, status: Annotated[Literal["diproses", "selesai"], Form()],
    hasil: Annotated[str | None, Form(max_length=5000)] = None,
    tanggal_acuan_lab: Annotated[date | None, Form()] = None,
    usia_jam_lab: Annotated[int | None, Form(ge=0, le=1000000)] = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    isi = hasil.strip() if hasil else None
    if jenis == "laboratorium":
        order, pasien, _, lokasi = await data_pesanan_lab(db, user, order_id, kunci=True)
        asal_diperlukan = "diproses" if status == "selesai" else "menunggu"
        if order.status != asal_diperlukan:
            raise HTTPException(409, "Status permintaan telah berubah. Muat ulang halaman.")
        if order.spesimen_status not in (None, "diterima"):
            raise HTTPException(409, "Terima spesimen sebelum memproses atau menerbitkan hasil.")
        if status == "selesai":
            form = await request.form()
            panel = await panel_pesanan(db, lokasi, order.kode_pemeriksaan, order.konfigurasi_komponen_lab)
            variasi = [item for item in panel if item.get("variasi_rujukan")]
            tanggal_acuan = (tanggal_acuan_lab or tanggal_spesimen(order)) if variasi else None
            pakai_usia_jam = any(aturan["satuan"] == "jam" for item in variasi
                                 for aturan in item.get("aturan_rujukan", []))
            try:
                if tanggal_acuan is not None:
                    if tanggal_acuan > datetime.now(UTC).date() + timedelta(days=1):
                        raise HTTPException(422, "Tanggal acuan usia tidak boleh di masa depan.")
                    if pasien.tanggal_lahir and tanggal_acuan < pasien.tanggal_lahir:
                        raise HTTPException(422, "Tanggal acuan usia mendahului tanggal lahir pasien.")
                    panel = panel_dengan_rujukan(panel, pasien, tanggal_acuan, usia_jam_lab)
                parameter = hasil_parameter(form, panel)
                kritis = form.get("hasil_kritis") == "true" or any(item["kritis"] for item in parameter)
                if parameter or kritis:
                    isi = "\n\n".join(filter(None, (
                        LABEL_HASIL_KRITIS if kritis else "",
                        ringkas_parameter(parameter), isi,
                    )))
                    if len(isi) > 5000:
                        raise HTTPException(422, "Ringkas isian hasil hingga maksimal 5000 karakter.")
                if not isi:
                    raise HTTPException(422, "Isi hasil pemeriksaan sebelum menerbitkan.")
            except HTTPException as galat:
                if galat.status_code != 422 or "text/html" not in request.headers.get("accept", ""):
                    raise
                return tampilkan_formulir_hasil(
                    request, jenis, order, pasien, panel, tanggal_acuan, pakai_usia_jam, form=form,
                    pesan=galat.detail, baris_salah=galat.baris if isinstance(galat, NilaiKuantitatifTidakValid) else None,
                    status_code=422,
                )
            if parameter or kritis:
                order.hasil_terstruktur = parameter
                order.kritis_terbuka = kritis
    if status == "selesai" and not isi:
        raise HTTPException(422, "Isi hasil pemeriksaan sebelum menerbitkan.")
    if status == "diproses" and isi:
        raise HTTPException(422, "Hasil hanya dapat diterbitkan saat pemeriksaan selesai.")
    asal = "menunggu" if status == "diproses" else "diproses"
    await transisi(request, db, user, order_id, asal, status, jenis, hasil=isi or None)
    if jenis == "laboratorium" and order.kritis_terbuka:
        return RedirectResponse(f"/penunjang/laboratorium/{order_id}/spesimen", status_code=303)
    if jenis == "laboratorium" and order.spesimen_status:
        return RedirectResponse(f"/penunjang/laboratorium/{order_id}/hasil" if status == "diproses"
                                else "/rawat-jalan?tampilan=laboratorium", status_code=303)
    return RedirectResponse(f"/penunjang/{jenis}", status_code=303)


@router.post("/{order_id}/batal", dependencies=[Depends(verify_csrf)])
async def batalkan(
    request: Request, order_id: int, user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    pasien_id, kunjungan_id = await transisi(request, db, user, order_id, "menunggu", "dibatalkan")
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)
