import re
from calendar import monthrange
from decimal import Decimal, InvalidOperation
from itertools import groupby

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select

from app.models import KatalogPemeriksaan, Lokasi, PanelLaboratorium, ParameterLaboratorium, SistemSampelLoinc, TerminologiSpesimen

# Pilihan terverifikasi dari SNOMED International, HL7, dan lampiran SATUSEHAT.
SISTEM_SNOMED_CT = "http://snomed.info/sct"
SISTEM_LOINC = "http://loinc.org"
SPESIMEN_SNOMED = {
    "119364003": ("Serum", "Serum specimen"),
    "119361006": ("Plasma", "Plasma specimen"),
    "258580003": ("Darah utuh", "Whole blood sample"),
    "122554006": ("Darah kapiler", "Capillary blood specimen"),
    "122575003": ("Urine", "Urine specimen"),
    "119339001": ("Feses", "Stool specimen"),
    "119334006": ("Sputum", "Sputum specimen"),
    "258500001": ("Usap nasofaring", "Nasopharyngeal swab"),
    "119342007": ("Saliva", "Saliva specimen"),
    "418564007": ("Cairan pleura", "Pleural fluid specimen"),
    "446952006": ("Kerokan kulit", "Specimen from skin obtained by scraping"),
    "258415003": ("Sampel biopsi", "Biopsy sample"),
    "309066003": ("Sampel biopsi kulit", "Skin biopsy sample"),
    "119376003": ("Jaringan tubuh", "Tissue specimen"),
    "119359002": ("Sumsum tulang", "Bone marrow specimen"),
    "119327009": ("Kuku", "Nail specimen"),
    "119326000": ("Rambut", "Hair specimen"),
    "119323008": ("Nanah", "Pus specimen"),
}


async def spesimen_terpilih(db, kode, teks, sistem=SISTEM_SNOMED_CT, loinc=""):
    if not kode:
        return teks.strip(), None
    if sistem == SISTEM_LOINC and (not loinc or await db.get(SistemSampelLoinc, (loinc, kode)) is None):
        raise HTTPException(422, "Pilih referensi sampel yang terkait dengan kode pemeriksaan LOINC.")
    jenis = SPESIMEN_SNOMED.get(kode) if sistem == SISTEM_SNOMED_CT else None
    if jenis is None:
        item = await db.get(TerminologiSpesimen, (sistem, kode))
        if item is None:
            raise HTTPException(422, "Pilih jenis spesimen dari katalog.")
        jenis = item.label, item.display
    nama, display = jenis
    return nama, {"system": sistem, "code": kode, "display": display}


MAKS_PARAMETER = 12
TIPE_HASIL = ("kuantitatif", "kualitatif", "deskriptif")
TAMPILAN_HASIL = ("ringkas", "narasi")
LABEL_HASIL_KRITIS = "Hasil kritis · perlu komunikasi klinis"


def angka_opsional(teks: str):
    if not teks:
        return None
    try:
        nilai = Decimal(teks.replace(",", "."))
    except InvalidOperation:
        return None
    return nilai if nilai.is_finite() else None


def konfigurasi_panel(kode: str, teks: str):
    if not kode and not teks:
        return None
    if not kode or not teks:
        raise HTTPException(422, "Isi kode pemeriksaan dan definisi parameter panel.")
    parameter = []
    for baris in teks.splitlines():
        if not baris.strip():
            continue
        kolom = [isi.strip() for isi in baris.split("|")]
        if kolom[0].startswith("@"):
            kode_master = kolom[0][1:].upper()
            if len(kolom) > 2 or not re.fullmatch(r"[A-Z0-9_-]{1,40}", kode_master):
                raise HTTPException(422, "Gunakan @KODE atau @KODE|nomor untuk parameter dari master.")
            item = {"kode_master": kode_master}
            if len(kolom) == 2:
                if not re.fullmatch(r"[0-9]{1,5}", kolom[1]) or int(kolom[1]) == 0:
                    raise HTTPException(422, "Nomor urut panel harus antara 1 dan 99999.")
                item["urutan"] = int(kolom[1])
            parameter.append(item)
        else:
            if len(kolom) > 7:
                raise HTTPException(422, "Format parameter panel tidak valid.")
            parameter.append(definisi_parameter(*(kolom + [""] * 7)[:7]))
    if not parameter or len(parameter) > MAKS_PARAMETER or len({p.get("nama", p.get("kode_master", "")).casefold() for p in parameter}) != len(parameter):
        raise HTTPException(422, "Isi maksimal 12 parameter panel dengan nama yang berbeda.")
    return {"kode": kode, "parameter": parameter}


def batas_rujukan_lab(ll, ul, tipe, lcl="", ucl=""):
    if not (ll or ul):
        return {}
    if tipe != "kuantitatif":
        raise HTTPException(422, "LL dan UL hanya berlaku untuk hasil kuantitatif.")
    bawah, atas, kritis_bawah, kritis_atas = map(angka_opsional, (ll, ul, lcl, ucl))
    if (ll and bawah is None or ul and atas is None
            or bawah is not None and atas is not None and bawah >= atas):
        raise HTTPException(422, "Masukkan LL atau UL sebagai angka. Jika keduanya diisi, LL harus lebih kecil dari UL.")
    if (bawah is not None and kritis_bawah is not None and kritis_bawah > bawah
            or atas is not None and kritis_atas is not None and kritis_atas < atas):
        raise HTTPException(422, "LCL harus di bawah atau sama dengan LL, dan UCL harus di atas atau sama dengan UL.")
    return {"ll": ll, "ul": ul}


def teks_rujukan_lab(item):
    ll, ul = item.get("ll"), item.get("ul")
    if ll and ul:
        return f"{ll}–{ul}"
    if ll:
        return f"≥ {ll}"
    if ul:
        return f"≤ {ul}"
    return item.get("rujukan", "")


def definisi_parameter(nama, satuan="", rujukan="", bawah="", atas="", tipe="", tampilan="", metode="",
                       *, ll="", ul=""):
    if not nama or any(len(isi) > 120 for isi in (nama, satuan, rujukan, bawah, atas, metode)):
        raise HTTPException(422, "Isi nama parameter dan batasi tiap isian hingga 120 karakter.")
    tipe = tipe.casefold() or ("kuantitatif" if bawah or atas else "")
    tampilan = tampilan.casefold()
    if tampilan and tampilan not in TAMPILAN_HASIL:
        raise HTTPException(422, f"Tampilan parameter {nama} tidak valid.")
    if tipe and tipe not in TIPE_HASIL:
        raise HTTPException(422, f"Tipe hasil parameter {nama} tidak valid.")
    if tipe != "kuantitatif" and (bawah or atas):
        raise HTTPException(422, f"Batas kritis angka hanya berlaku pada parameter kuantitatif ({nama}).")
    batas_bawah, batas_atas = angka_opsional(bawah), angka_opsional(atas)
    if (bawah and batas_bawah is None or atas and batas_atas is None
            or batas_bawah is not None and batas_atas is not None and batas_bawah >= batas_atas):
        raise HTTPException(422, f"Batas kritis parameter {nama} tidak valid.")
    return dict(nama=nama, satuan=satuan, rujukan=rujukan, bawah=bawah, atas=atas,
                tipe=tipe, tampilan=tampilan, metode=metode, **batas_rujukan_lab(ll, ul, tipe, bawah, atas))


def kode_lab_aktif(lokasi_id):
    katalog = KatalogPemeriksaan
    if lokasi_id is None:
        return katalog.aktif.is_(True)
    panel = PanelLaboratorium
    panel_terdaftar = select(panel.id).where(panel.kode == katalog.kode).exists()
    panel_di_lokasi = select(panel.id).where(
        panel.kode == katalog.kode, panel.lokasi_id == lokasi_id, panel.aktif.is_(True),
    ).exists()
    panel_lama_di_lokasi = select(Lokasi.id).where(
        Lokasi.id == lokasi_id, Lokasi.panel_laboratorium["kode"].as_string() == katalog.kode,
    ).exists()
    parameter_nonaktif = select(ParameterLaboratorium.id).where(
        ParameterLaboratorium.kode == katalog.kode, ParameterLaboratorium.aktif.is_(False),
    ).exists()
    return and_(katalog.aktif.is_(True), ~parameter_nonaktif,
                or_(~panel_terdaftar, panel_di_lokasi, panel_lama_di_lokasi))


async def validasi_anggota_panel_aktif(db, anggota):
    kode = sorted({item["kode_master"] for item in anggota if item.get("kode_master")})
    if not kode:
        return
    master = (await db.scalars(select(ParameterLaboratorium).where(
        ParameterLaboratorium.kode.in_(kode),
    ).order_by(ParameterLaboratorium.kode).with_for_update(read=True))).all()
    if any(not item.aktif for item in master):
        raise HTTPException(409, "Panel memuat parameter yang sudah dinonaktifkan.")


def array_memuat_parameter(db, array, kode):
    if db.get_bind().dialect.name == "postgresql":
        dari = func.json_array_elements(case((func.json_typeof(array) == "array", array))).table_valued("value")
        ekspresi = func.json_extract_path_text(dari.c.value, "kode_master")
    else:
        dari = func.json_each(array).table_valued("value")
        ekspresi = func.json_extract(dari.c.value, "$.kode_master")
    return select(1).select_from(dari).where(ekspresi == kode).exists()


async def aturan_order_komponen_lab(db, lokasi_id):
    panel = PanelLaboratorium
    query = select(panel.parameter, panel.pengaturan).where(
        panel.aktif.is_(True),
        panel.pengaturan["tipe_tagihan"].as_string().in_(("panel_tarif_tunggal", "panel_tarif_per_parameter")),
    )
    if lokasi_id is not None:
        query = query.where(panel.lokasi_id == lokasi_id)
    paket = set()
    terpisah = {}
    for anggota, pengaturan in await db.execute(query):
        for item in anggota:
            kode = item.get("kode_master")
            if not kode:
                continue
            if pengaturan["tipe_tagihan"] == "panel_tarif_tunggal":
                paket.add(kode)
            elif lokasi_id is not None and item.get("tarif") is not None:
                terpisah.setdefault(kode, set()).add(item["tarif"])
    return paket.difference(terpisah), terpisah


async def parameter_panel_terurut(db, parameter):
    kode = {item["kode_master"] for item in parameter if "kode_master" in item}
    master = {item.kode: item for item in await db.scalars(
        select(ParameterLaboratorium).where(ParameterLaboratorium.kode.in_(kode))
    )} if kode else {}
    if kode - master.keys():
        raise HTTPException(422, "Kode master parameter tidak ditemukan.")
    hasil = []
    for posisi, item in enumerate(parameter, start=1):
        if "kode_master" in item:
            definisi = master[item["kode_master"]]
            hasil.append({**definisi.definisi, "kode_master": definisi.kode,
                          "urutan": item.get("urutan", definisi.urutan)})
        else:
            hasil.append({**item, "urutan": posisi * 10})
    if len({item["nama"].casefold() for item in hasil}) != len(hasil):
        raise HTTPException(422, "Panel memuat nama parameter ganda.")
    return sorted(hasil, key=lambda item: item["urutan"])


async def persyaratan_spesimen_banyak(db, lokasi, pesanan):
    kode = {kode for kode, komponen in pesanan if kode and komponen is None}
    panel = {}
    tunggal = {}
    if kode:
        panel = {item.kode: item.pengaturan or {} for item in await db.scalars(
            select(PanelLaboratorium).where(PanelLaboratorium.lokasi_id == lokasi.id, PanelLaboratorium.kode.in_(kode))
        )}
        kode_tunggal = kode - panel.keys() - {(lokasi.panel_laboratorium or {}).get("kode")}
        if kode_tunggal:
            tunggal = {item.kode: item.definisi for item in await db.scalars(
                select(ParameterLaboratorium).where(ParameterLaboratorium.kode.in_(kode_tunggal))
            ) if item.definisi.get("pemeriksaan_tunggal")}

    hasil = []
    for kode, komponen in pesanan:
        pengaturan = komponen if komponen is not None else panel.get(kode, tunggal.get(kode, {}))
        hasil.append((
            pengaturan.get("sampel", ""),
            pengaturan.get("tat_menit") or lokasi.tat_laboratorium_menit,
            pengaturan.get("sampel_coding"),
        ))
    return hasil


async def persyaratan_spesimen(db, lokasi, kode, komponen=None):
    hasil, = await persyaratan_spesimen_banyak(db, lokasi, [(kode, komponen)])
    return hasil


async def panel_pesanan(db, lokasi, kode, komponen=None):
    if komponen is not None:
        return [komponen]
    if not kode:
        return []
    panel = await db.scalar(select(PanelLaboratorium).where(
        PanelLaboratorium.lokasi_id == lokasi.id, PanelLaboratorium.kode == kode,
    ))
    if panel is not None:
        return await parameter_panel_terurut(db, panel.parameter)
    lama = lokasi.panel_laboratorium or {}
    if lama.get("kode") == kode:
        return await parameter_panel_terurut(db, lama.get("parameter", []))
    tunggal = await db.scalar(select(ParameterLaboratorium).where(ParameterLaboratorium.kode == kode))
    if tunggal and tunggal.definisi.get("pemeriksaan_tunggal"):
        return [{**tunggal.definisi, "kode_master": tunggal.kode, "urutan": tunggal.urutan}]
    return []


class NilaiKuantitatifTidakValid(HTTPException):
    def __init__(self, nama, baris):
        super().__init__(422, f"{nama} harus diisi dengan angka, misalnya 12 atau 12,5.")
        self.baris = baris


def hasil_parameter(form, panel):
    kolom = [form.getlist(key) for key in ("parameter_hasil", "nilai_hasil", "satuan_hasil", "rujukan_hasil", "catatan_hasil")]
    if not any(kolom):
        return []
    if len({len(field) for field in kolom}) != 1 or len(kolom[0]) > MAKS_PARAMETER:
        raise HTTPException(422, "Daftar parameter hasil tidak valid.")
    tipe_form = form.getlist("tipe_hasil") or [""] * len(kolom[0])
    if len(tipe_form) != len(kolom[0]) or any(tipe not in ("", *TIPE_HASIL) for tipe in tipe_form):
        raise HTTPException(422, "Tipe hasil laboratorium tidak valid.")
    tampilan_form = form.getlist("tampilan_hasil") or [""] * len(kolom[0])
    if len(tampilan_form) != len(kolom[0]) or any(item not in ("", *TAMPILAN_HASIL) for item in tampilan_form):
        raise HTTPException(422, "Tampilan hasil laboratorium tidak valid.")
    for field, batas in zip(kolom, (150, 4000, 150, 150, 150), strict=True):
        if any(not isinstance(isi, str) or len(isi) > batas for isi in field):
            raise HTTPException(422, "Isian parameter hasil melebihi batas panjang.")
    konfigurasi = {item["nama"]: item for item in panel}
    if panel and [nama.strip() for nama in kolom[0]] != list(konfigurasi):
        raise HTTPException(409, "Konfigurasi panel berubah. Buka kembali formulir hasil.")
    hasil = []
    for baris, (nama, nilai, satuan, rujukan, catatan, tipe, tampilan) in enumerate(
        zip(*kolom, tipe_form, tampilan_form, strict=True),
    ):
        nama, nilai, satuan, rujukan, catatan = (isi.strip() for isi in (nama, nilai, satuan, rujukan, catatan))
        if not any((nilai, catatan)) and (not nama or nama in konfigurasi):
            continue
        if not nama or not nilai:
            raise HTTPException(422, "Isi nama dan nilai setiap parameter yang dilaporkan.")
        konfigurasi_item = konfigurasi.get(nama, {})
        bawah, atas = (angka_opsional(konfigurasi_item.get(key, "")) for key in ("bawah", "atas"))
        tipe_panel = konfigurasi_item.get("tipe") or ("kuantitatif" if bawah is not None or atas is not None else "")
        if tipe_panel and tipe and tipe != tipe_panel:
            raise HTTPException(409, "Tipe parameter panel berubah. Buka kembali formulir hasil.")
        tipe = tipe_panel or tipe
        angka = angka_opsional(nilai) if tipe == "kuantitatif" else None
        tipe = tipe or "kualitatif"
        if tipe == "kuantitatif" and angka is None:
            raise NilaiKuantitatifTidakValid(nama, baris)
        if tipe != "deskriptif" and len(nilai) > 150:
            raise HTTPException(422, f"Nilai parameter {nama} maksimal 150 karakter.")
        if konfigurasi_item:
            satuan, rujukan = konfigurasi_item["satuan"], teks_rujukan_lab(konfigurasi_item)
        kritis = angka is not None and (bawah is not None and angka < bawah or atas is not None and angka > atas)
        item = dict(nama=nama, nilai=nilai, satuan=satuan, rujukan=rujukan, catatan=catatan, kritis=kritis, tipe=tipe)
        if konfigurasi_item:
            item["urutan"] = konfigurasi_item["urutan"]
            item["metode"] = konfigurasi_item.get("metode", "")
            if konfigurasi_item.get("kode_master"):
                item["kode_master"] = konfigurasi_item["kode_master"]
        if "sumber_rujukan" in konfigurasi_item:
            item["sumber_rujukan"] = konfigurasi_item["sumber_rujukan"]
        if konfigurasi_item.get("tampilan") or tampilan:
            item["tampilan"] = konfigurasi_item.get("tampilan") or tampilan
        if angka is not None:
            item["nilai_numerik"] = str(angka)
            batas = {key: konfigurasi_item[key] for key in ("ll", "ul", "bawah", "atas") if konfigurasi_item.get(key)}
            if batas:
                item["batas"] = batas
            ll, ul = (angka_opsional(batas.get(key, "")) for key in ("ll", "ul"))
            if ll is not None and angka < ll:
                item["di_luar_rujukan"] = "rendah"
            elif ul is not None and angka > ul:
                item["di_luar_rujukan"] = "tinggi"
        if konfigurasi_item.get("rujukan_kategori") and rujukan:
            normal = lambda teks: " ".join(teks.casefold().split())
            if normal(nilai) != normal(rujukan):
                item["di_luar_rujukan"] = "di luar nilai normal"
        hasil.append(item)
    return hasil


def ringkas_parameter(hasil):
    return "\n".join(
        f'{item["nama"]}: {item["nilai"]} {item["satuan"]}'.rstrip()
        + (f' (rujukan {item["rujukan"]})' if item["rujukan"] else "")
        + (" · Kritis" if item["kritis"] else "")
        + (f' · {item["catatan"]}' if item["catatan"] else "")
        for item in hasil
    )



def tampilan_parameter(item):
    if item.get("tipe") != "deskriptif":
        return "ringkas"
    if item.get("tampilan"):
        return item["tampilan"]
    nilai = item.get("nilai", "")
    return "narasi" if "\n" in nilai or len(nilai) > 120 else "ringkas"


def bagian_hasil_lab(parameter):
    return [(mode, list(item)) for mode, item in groupby(parameter, key=tampilan_parameter)]


def catatan_hasil_lab(hasil, parameter):
    bagian = hasil.split("\n\n", 1)
    if bagian[0] == LABEL_HASIL_KRITIS and len(bagian) == 2:
        hasil = bagian[1]
    ringkasan = ringkas_parameter(parameter)
    if hasil == ringkasan:
        return ""
    awalan = ringkasan + "\n\n"
    return hasil.removeprefix(awalan)


SATUAN_USIA = ("jam", "hari", "bulan", "tahun")


def aturan_rujukan(teks):
    return validasi_aturan_rujukan(baris.split("|", 4) for baris in teks.splitlines() if baris.strip())


def aturan_rujukan_form(form, tipe="", lcl="", ucl="", *, mode=""):
    kolom = [form.getlist(f"variasi_{nama}") for nama in ("kelamin", "satuan", "minimum", "maksimum", "nilai")]
    batas = [form.getlist(f"variasi_{nama}") for nama in ("ll", "ul")]
    kritis = [form.getlist(f"variasi_{nama}") for nama in ("bawah", "atas")] if mode else []
    jumlah = len(kolom[0])
    if len({len(isi) for isi in kolom}) != 1 or (
        (mode or any(batas)) and any(len(isi) != jumlah for isi in (*batas, *kritis))
    ):
        raise HTTPException(422, "Lengkapi data tiap aturan rujukan.")
    if any(not isinstance(nilai, str) or len(nilai) > 30 for kelompok in (*batas, *kritis) for nilai in kelompok):
        raise HTTPException(422, "Batas rujukan pada variasi tidak valid.")
    if any(not isinstance(nilai, str) for nilai in kolom[-1]):
        raise HTTPException(422, "Isi nilai rujukan sebagai teks.")
    angka = []
    for indeks, (ll, ul) in enumerate(zip(*batas, strict=True)):
        if mode:
            bawah, atas = (kelompok[indeks].strip() for kelompok in kritis)
            definisi = definisi_parameter("Variasi rujukan", bawah=bawah, atas=atas, tipe=tipe, ll=ll.strip(), ul=ul.strip())
            angka.append({k: definisi[k] for k in ("ll", "ul", "bawah", "atas") if k in definisi})
        else:
            angka.append(batas_rujukan_lab(ll.strip(), ul.strip(), tipe, lcl, ucl))
    teks_asli = kolom[-1]
    if angka:
        kolom[-1] = [
            nilai.strip() or teks_rujukan_lab(rentang) or ("Tanpa rujukan" if mode else "")
            for nilai, rentang in zip(teks_asli, angka, strict=True)
        ]
    aturan = validasi_aturan_rujukan(zip(*kolom, strict=True))
    for item, rentang, nilai in zip(aturan, angka, teks_asli):
        item.update(rentang, rujukan=nilai.strip())
    if mode == "kelamin" and (len(aturan) != 2 or {item["kelamin"] for item in aturan} != {"L", "P"}
                             or any(item["satuan"] for item in aturan)):
        raise HTTPException(422, "Isi masing-masing satu aturan untuk laki-laki dan perempuan.")
    if mode == "umur" and any(not item["satuan"] or item["kelamin"] != "*" for item in aturan):
        raise HTTPException(422, "Setiap kelompok umur harus memiliki satuan dan batas umur.")
    return aturan


def validasi_aturan_rujukan(baris_aturan):
    aturan = []
    for kolom in baris_aturan:
        if len(kolom) != 5 or any(not isinstance(isi, str) for isi in kolom):
            raise HTTPException(422, "Lengkapi data tiap aturan rujukan.")
        kolom = [isi.strip() for isi in kolom]
        kelamin, satuan, minimum, maksimum, rujukan = kolom
        kelamin, satuan = kelamin.upper(), satuan.lower()
        if kelamin not in ("L", "P", "*"):
            raise HTTPException(422, "Jenis kelamin aturan harus L, P, atau *.")
        if satuan not in ("", *SATUAN_USIA) or bool(satuan) != bool(minimum or maksimum):
            raise HTTPException(422, "Satuan usia harus disertai batas minimal atau maksimal.")
        if not satuan and kelamin == "*":
            raise HTTPException(422, "Gunakan nilai rujukan umum untuk aturan tanpa kriteria.")
        if any(teks and not re.fullmatch(r"[0-9]{1,7}", teks) for teks in (minimum, maksimum)):
            raise HTTPException(422, "Batas usia harus berupa bilangan bulat nonnegatif.")
        bawah = int(minimum) if minimum else 0
        atas = int(maksimum) if maksimum else None
        if (atas is not None and atas <= bawah) or not rujukan or len(rujukan) > 120:
            raise HTTPException(422, "Batas usia atau teks nilai rujukan tidak valid.")
        aturan.append(dict(kelamin=kelamin, satuan=satuan, minimum=minimum, maksimum=maksimum, rujukan=rujukan))
    if not 1 <= len(aturan) <= 30:
        raise HTTPException(422, "Isi satu hingga 30 aturan variasi nilai rujukan.")
    return aturan


def usia_rujukan(tanggal_lahir, tanggal_acuan, usia_jam):
    usia = {"jam": usia_jam}
    if tanggal_lahir and tanggal_acuan >= tanggal_lahir:
        hari = (tanggal_acuan - tanggal_lahir).days
        bulan = (tanggal_acuan.year - tanggal_lahir.year) * 12 + tanggal_acuan.month - tanggal_lahir.month
        hari_acuan = min(tanggal_lahir.day, monthrange(tanggal_acuan.year, tanggal_acuan.month)[1])
        bulan -= tanggal_acuan.day < hari_acuan
        usia.update(hari=hari, bulan=bulan, tahun=bulan // 12)
    if usia_jam is not None:
        usia["hari"] = usia_jam // 24
    return usia


def panel_dengan_rujukan(panel, pasien, tanggal_acuan, usia_jam=None):
    usia = usia_rujukan(pasien.tanggal_lahir, tanggal_acuan, usia_jam)
    hasil = []
    for item in panel:
        item = dict(item)
        if item.get("variasi_rujukan"):
            item["sumber_rujukan"] = {"jenis": "umum", "tanggal_acuan": tanggal_acuan.isoformat()}
            for aturan in item.get("aturan_rujukan", []):
                kelamin = aturan["kelamin"]
                satuan = aturan["satuan"]
                if kelamin != "*" and kelamin != pasien.jenis_kelamin:
                    if pasien.jenis_kelamin not in ("L", "P"):
                        item["sumber_rujukan"]["data_terbatas"] = True
                    continue
                nilai = usia.get(satuan)
                if satuan and nilai is None:
                    item["sumber_rujukan"]["data_terbatas"] = True
                    continue
                if satuan and (nilai < int(aturan["minimum"] or 0)
                               or aturan["maksimum"] and nilai >= int(aturan["maksimum"])):
                    continue
                item["rujukan"] = aturan["rujukan"]
                for batas in ("ll", "ul"):
                    item.pop(batas, None)
                    if aturan.get(batas):
                        item[batas] = aturan[batas]
                for batas in ("bawah", "atas"):
                    if aturan.get(batas):
                        item[batas] = aturan[batas]
                item["sumber_rujukan"] = {
                    "jenis": "variasi", "aturan": aturan, "usia": nilai, "tanggal_acuan": tanggal_acuan.isoformat(),
                }
                break
        hasil.append(item)
    return hasil
