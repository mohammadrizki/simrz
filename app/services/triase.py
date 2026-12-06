from app.models import Organisasi
from app.services.kunjungan import sebagai_utc


def format_waktu_respons(awal, akhir):
    if awal is None or akhir is None:
        return None
    detik = int((sebagai_utc(akhir) - sebagai_utc(awal)).total_seconds())
    if detik < 0:
        return None
    menit, detik = divmod(detik, 60)
    jam, menit = divmod(menit, 60)
    if jam:
        return f"{jam} jam {menit} mnt"
    return f"{menit} mnt {detik} dtk" if menit else f"{detik} dtk"


def jejak_waktu(kunjungan, mulai_triase, selesai_triase, prioritas):
    tahap = [
        ("Datang", kunjungan.masuk_at, None, ""),
        ("Mulai triase", mulai_triase, kunjungan.masuk_at, "sejak datang"),
        ("Triase pertama selesai", selesai_triase, mulai_triase, "sejak mulai triase"),
    ]
    if prioritas != "hitam" or kunjungan.dokter_melihat_at:
        tahap.append(("Dokter pertama", kunjungan.dokter_melihat_at, kunjungan.masuk_at, "sejak datang"))
    return [(label, waktu, format_waktu_respons(awal, waktu), acuan)
            for label, waktu, awal, acuan in tahap]


WARNA_IITT = ("merah", "kuning", "hijau")
ARAH_IITT = {
    "merah": "Tangani segera",
    "kuning": "Nilai secepatnya",
    "hijau": "Dapat menunggu",
}
ALUR_IITT = {"dewasa": "Usia 12 tahun ke atas", "anak": "Usia di bawah 12 tahun"}
TEMUAN_IITT = {
    "merah": "Ada kriteria merah",
    "kuning": "Ada kriteria kuning tanpa kriteria merah",
    "risiko": "Tanda vital berisiko tinggi atau kekhawatiran klinis",
    "tidak_ada": "Tidak ada kriteria prioritas tinggi setelah telaah",
}
SARAN_IITT = {"merah": "merah", "kuning": "kuning", "tidak_ada": "hijau"}

WARNA = ("merah", "oranye", "kuning", "hijau", "biru")
ATS_MENIT = {1: 0, 2: 10, 3: 30, 4: 60, 5: 120}
ESI_LABEL = {
    1: "Resusitasi segera", 2: "Emergensi / risiko tinggi",
    3: "Urgensi / ≥2 sumber daya", 4: "Kurang urgen / 1 sumber daya",
    5: "Tidak urgen / tanpa sumber daya",
}
CARA_DATANG = {
    "sendiri": "Datang sendiri", "keluarga": "Diantar keluarga",
    "ambulans": "Ambulans RS/Puskesmas", "kepolisian_bencana": "Kepolisian/Bencana",
}
KASUS = {"trauma": "Trauma", "non_trauma": "Non-trauma", "obstetri": "Obstetri", "psikiatri": "Psikiatri"}
KONDISI_TIBA = {"hidup": "Hidup", "doa": "Death on Arrival (DOA)"}
# Kode observasi yang tercantum pada playbook IGD SATUSEHAT.
LOINC_TTV = {
    "nadi": "8867-4", "respirasi": "9279-1", "sistolik": "8480-6",
    "diastolik": "8462-4", "suhu": "8310-5",
}
SNOMED_AVPU = {"A": "248234008", "V": "300202002", "P": "450847001", "U": "422768004"}
LABEL_NILAI_KRITIS = {"saturasi": "SpO₂", "respirasi": "RR", "gcs": "GCS", "sistolik": "Sistolik"}

# (nama, label, opsi, pilihan jamak)
SURVEI = {
    "a": (
        ("jalan_napas", "Status jalan napas", {"bebas": "Bebas", "parsial": "Sumbatan parsial", "total": "Sumbatan total"}, False),
        ("jenis_sumbatan", "Jenis sumbatan", {"cairan": "Cairan (darah/muntah)", "lidah": "Lidah jatuh", "benda_asing": "Benda asing", "edema": "Edema"}, True),
        ("servikal", "Kontrol servikal (trauma)", {"tidak_perlu": "Tidak perlu", "collar": "Terpasang Neck Collar"}, False),
    ),
    "b": (
        ("pola_napas", "Pola dan upaya napas", {"normal": "Spontan normal", "sesak": "Sesak (Dyspnea)", "apnea": "Henti napas (Apnea)"}, False),
        ("dukungan_o2", "Saat pengukuran SpO₂", {"udara_ruang": "Udara ruang", "o2": "Dengan O₂"}, False),
        ("suara_napas", "Suara napas", {"normal": "Vesikuler normal", "wheezing": "Wheezing", "ronchi": "Ronchi", "stridor": "Stridor", "menurun": "Menurun/Hilang"}, True),
    ),
    "c": (
        ("kekuatan_nadi", "Kekuatan nadi", {"kuat": "Kuat", "lemah": "Lemah", "tidak_teraba": "Tidak teraba"}, False),
        ("perfusi", "Akral dan perfusi", {"hangat": "Hangat-Merah", "dingin": "Dingin-Pucat-Basah"}, False),
        ("crt", "CRT", {"kurang_2": "< 2 detik", "tepat_2": "2 detik", "lebih_2": "> 2 detik"}, False),
        ("perdarahan_aktif", "Perdarahan aktif", {"tidak_ada": "Tidak ada", "terkontrol": "Terkontrol", "masif": "Masif (tidak terkontrol)"}, False),
    ),
    "d": (
        ("avpu", "Kesadaran (AVPU)", {"A": "Alert (sadar)", "V": "Voice (respons suara)", "P": "Pain (respons nyeri)", "U": "Unresponsive"}, False),
        ("pupil", "Pupil", {"isokor": "Isokor", "anisokor": "Anisokor"}, False),
        ("refleks_pupil", "Refleks cahaya kanan/kiri", {"pp": "+/+", "pn": "+/−", "np": "−/+", "nn": "−/−"}, False),
    ),
    "e": (
        ("jejas", "Temuan cedera / jejas", {"luka_terbuka": "Luka terbuka", "fraktur": "Fraktur", "luka_bakar": "Luka bakar", "ruam_edema": "Ruam/Edema"}, True),
    ),
}


def ringkasan_asesmen(asesmen, waktu):
    ukuran = (
        ("sistolik", "Sistolik", "mmHg"), ("diastolik", "Diastolik", "mmHg"),
        ("nadi", "Nadi", "/mnt"), ("respirasi", "RR", "/mnt"),
        ("suhu", "Suhu", "°C"), ("saturasi", "SpO₂", "%"),
        ("gcs", "GCS", ""), ("avpu", "AVPU", ""), ("nyeri", "Nyeri", "/10"),
    )
    peringatan = [
        LABEL_NILAI_KRITIS[nama] for nama in asesmen.get("peringatan_kritis", [])
        if nama in LABEL_NILAI_KRITIS
    ]
    peringatan.extend(label for nama, label in (
        ("sumbatan_jalan_napas", "Sumbatan jalan napas"),
        ("perdarahan", "Perdarahan tidak terkendali"),
        ("nyeri_dada", "Nyeri dada"),
    ) if asesmen.get(nama))
    return {
        "waktu": waktu, "keluhan": asesmen.get("keluhan"), "kode_gejala": asesmen.get("kode_gejala"),
        "ukuran": [(label, asesmen[nama], satuan) for nama, label, satuan in ukuran if asesmen.get(nama) is not None],
        "peringatan": peringatan,
    }


def zona_level(sop):
    if sop.get("protokol") == "ats":
        return {1: "merah", 2: sop.get("ats_zona_2", "oranye"), 3: "kuning",
                4: "hijau", 5: sop.get("ats_zona_5", "hijau")}
    return {1: "merah", 2: sop.get("esi_zona_2", "merah"), 3: "kuning", 4: "hijau", 5: "hijau"}


def peringatan_kritis(asesmen):
    aturan = (
        ("saturasi", lambda nilai: nilai < 90),
        ("respirasi", lambda nilai: nilai < 10 or nilai > 30),
        ("gcs", lambda nilai: nilai <= 8),
        ("sistolik", lambda nilai: nilai < 90),
    )
    return [nama for nama, kritis in aturan if nama in asesmen and kritis(asesmen[nama])]

ABCDE = {
    "a": "A · Jalan napas / servikal",
    "b": "B · Pernapasan",
    "c": "C · Sirkulasi / perdarahan",
    "d": "D · Status neurologis",
    "e": "E · Paparan / kendali lingkungan",
}
PRIORITAS = {warna: 10 - i for i, warna in enumerate((*WARNA, "putih"))}
DISPOSISI = {
    "rawat_inap": "Admisi rawat inap", "pulang": "Pulang", "rujuk": "Dirujuk",
    "doa": "Meninggal saat tiba (DOA)", "meninggal": "Meninggal di IGD",
}


def saran_merah(asesmen, sop):
    for nilai, ambang in (("saturasi", "spo2_bawah"), ("gcs", "gcs_bawah")):
        if nilai in asesmen and sop.get(ambang) is not None and asesmen[nilai] < sop[ambang]:
            return "merah"
    return None


async def konfigurasi(db):
    organisasi = await db.get(Organisasi, 1)
    sop = organisasi.sop_triase or {} if organisasi else {}
    if organisasi and organisasi.skala_triase == 5:
        return (*WARNA, "putih", "hitam"), sop
    return WARNA_IITT, {"sla": sop.get("sla", {})}



def urutan(baris):
    if baris["prioritas"]:
        return PRIORITAS.get(baris["prioritas"], -1)
    return PRIORITAS["merah"] if baris["emergensi"] else 0
