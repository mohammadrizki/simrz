import re
from datetime import date

from starlette.datastructures import FormData

from app.models.emr import Pasien
from app.services.demografi_dukcapil import PILIHAN as PILIHAN_SOSIAL

# Keys and limits are shared by validation and both registration screens.
SOSIAL = (
    ("agama", "Agama", 80),
    ("pekerjaan", "Pekerjaan", 100),
    ("pendidikan", "Pendidikan", 100),
    ("status_perkawinan", "Status perkawinan", 50),
)
KONTAK = (
    ("telepon", "Telepon pasien", 30),
    ("nama_kontak", "Nama keluarga atau kontak terdekat", 150),
    ("hubungan_kontak", "Hubungan dengan pasien", 50),
    ("telepon_kontak", "Telepon kontak terdekat", 30),
)
SURAT = (
    ("instansi_pengantar", "Instansi penerbit", 150),
    ("nomor_surat_pengantar", "Nomor surat pengantar", 100),
)
JENIS_KELAMIN = {"L": "Laki-laki", "P": "Perempuan", "tidak_diketahui": "Tidak diketahui"}

_FORM_FIELDS = {
    nama: (label, panjang)
    for nama, label, panjang in (
        ("nama_lengkap", "Nama pasien", 150), ("nik", "NIK", 16),
        ("dasar_identitas", "Dasar identitas", 20), ("tanggal_lahir", "Tanggal lahir", 10),
        ("jenis_kelamin", "Jenis kelamin", 20), ("alamat", "Alamat", 250),
        *SOSIAL, *KONTAK, *SURAT,
    )
}


def baca_form(form: FormData) -> dict[str, str]:
    hasil = {}
    for nama in _FORM_FIELDS:
        nilai = form.get(nama, "")
        hasil[nama] = nilai.strip() if isinstance(nilai, str) else ""
    if hasil["pekerjaan"] == "Lainnya":
        rincian = form.get("pekerjaan_lainnya", "")
        if isinstance(rincian, str) and rincian.strip():
            hasil["pekerjaan"] = f"Lainnya: {rincian.strip()}"
    hasil["dasar_identitas"] = hasil["dasar_identitas"] or "nik"
    return hasil


def nilai_pemutakhiran(pasien: Pasien) -> dict[str, str]:
    return {
        nama: str(getattr(pasien, nama) or "")
        for nama in _FORM_FIELDS
        if nama not in ("nama_lengkap", "dasar_identitas")
    }


def validasi(form: dict[str, str], *, boleh_sementara: bool = True) -> dict:
    for nama, (label, panjang) in _FORM_FIELDS.items():
        if len(form[nama]) > panjang:
            raise ValueError(f"{label} maksimal {panjang} karakter.")
    dasar = form["dasar_identitas"]
    if dasar not in ("nik", "surat_pengantar", "tidak_dikenal"):
        raise ValueError("Pilih dasar identitas pasien.")
    if dasar == "tidak_dikenal" and not boleh_sementara:
        raise ValueError("Gunakan NIK atau surat pengantar untuk memperbarui identitas sementara.")
    if dasar != "tidak_dikenal" and not form["nama_lengkap"]:
        raise ValueError("Isi nama pasien sesuai dasar identitas.")

    nik = form["nik"]
    if dasar != "tidak_dikenal" and (nik or dasar == "nik") and not re.fullmatch(r"[0-9]{16}", nik):
        raise ValueError("NIK harus terdiri dari 16 digit.")
    if dasar == "surat_pengantar" and any(not form[nama] for nama, _, _ in SURAT):
        raise ValueError("Isi instansi penerbit dan nomor surat pengantar.")
    if dasar == "nik" and any(not form[nama] for nama, _, _ in SOSIAL):
        raise ValueError("Isi agama, pekerjaan, pendidikan, dan status perkawinan.")

    if form["pekerjaan"] == "Lainnya":
        raise ValueError("Sebutkan pekerjaan lainnya.")

    jenis_kelamin = form["jenis_kelamin"]
    if jenis_kelamin and jenis_kelamin not in JENIS_KELAMIN:
        raise ValueError("Pilih jenis kelamin yang tersedia.")
    try:
        tanggal = date.fromisoformat(form["tanggal_lahir"]) if form["tanggal_lahir"] else None
    except ValueError:
        raise ValueError("Tanggal lahir tidak valid.") from None
    if tanggal and tanggal > date.today():
        raise ValueError("Tanggal lahir tidak boleh di masa depan.")

    data = {nama: nilai or None for nama, nilai in form.items()}
    data["tanggal_lahir"] = tanggal
    if dasar != "surat_pengantar":
        for nama, _, _ in SURAT:
            data[nama] = None
    if dasar == "tidak_dikenal":
        data["nik"] = None
        data["nama_lengkap"] = None
    return data
