"""Read the SATUSEHAT production KFA product catalogue."""
import csv
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HOST = "https://api-satusehat.kemkes.go.id"
PAGE_SIZE = 100
KODE_OBAT = re.compile(r"9[23][0-9]{6}")


def baca_json(request: Request) -> dict:
    try:
        with urlopen(request, timeout=30) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise ValueError(f"SATUSEHAT menolak permintaan KFA (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, ValueError):
        raise ValueError("Respons KFA tidak dapat dibaca.") from None
    if not isinstance(data, dict):
        raise ValueError("Respons KFA tidak berbentuk objek.")
    return data


def ambil_katalog_obat(client_id: str, client_secret: str) -> tuple[dict[str, str], int]:
    kredensial = urlencode({"client_id": client_id, "client_secret": client_secret}).encode()
    auth = baca_json(Request(
        f"{HOST}/oauth2/v1/accesstoken?grant_type=client_credentials", data=kredensial,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
    ))
    token = auth.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise ValueError("SATUSEHAT tidak mengembalikan token KFA.")
    entri = {}
    nama_terlalu_panjang = set()
    halaman = 1
    dibaca = 0
    total = None
    while total is None or dibaca < total:
        query = urlencode({"page": halaman, "size": PAGE_SIZE, "product_type": "farmasi"})
        data = baca_json(Request(f"{HOST}/kfa-v2/products/all?{query}", headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json",
        }))
        metadata = data.get("items")
        rows = metadata.get("data") if isinstance(metadata, dict) else None
        jumlah = data.get("total")
        if (not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows)
                or data.get("page") != halaman or type(jumlah) is not int or jumlah < dibaca + len(rows)
                or (total is not None and total != jumlah)):
            raise ValueError(f"Paginasi KFA tidak konsisten pada halaman {halaman}.")
        total = jumlah
        dibaca += len(rows)
        for row in rows:
            kode, nama = row.get("kfa_code"), row.get("name")
            if (not isinstance(kode, str) or not KODE_OBAT.fullmatch(kode)
                    or row.get("active") is not True or str(row.get("state", "")).lower() != "valid"):
                continue
            if not isinstance(nama, str) or not nama.strip():
                raise ValueError(f"Nama produk KFA {kode} kosong.")
            nama = nama.strip()
            if len(nama) > 500:
                nama_terlalu_panjang.add(kode)
                continue
            if kode in entri and entri[kode] != nama:
                raise ValueError(f"Kode KFA {kode} memuat nama berbeda.")
            entri[kode] = nama
        halaman += 1
    if not entri:
        raise ValueError("Tidak ada produk obat KFA aktif yang dapat diimpor.")
    return entri, len(nama_terlalu_panjang)

KOLUM_MLITE = {
    "kode_kfa", "nama_kfa", "kode_bahan", "nama_bahan", "numerator", "satuan_num",
    "denominator", "satuan_den", "nama_satuan_den", "kode_sediaan", "nama_sediaan", "type",
}


def baca_ekspor_mlite(path: Path) -> dict[str, dict]:
    referensi = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if set(reader.fieldnames or ()) != KOLUM_MLITE:
            raise ValueError("Kolom CSV tidak sesuai format ekspor KFA mLITE.")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Jumlah kolom CSV tidak sesuai pada baris {reader.line_num}.")
            item = {key: value.strip() for key, value in row.items()}
            kode, nama, jenis = item["kode_kfa"], item["nama_kfa"], item["type"].lower()
            if not re.fullmatch(r"[0-9]{8}", kode) or not 1 <= len(nama) <= 500 or not 1 <= len(jenis) <= 30:
                raise ValueError(f"Kode, nama, atau jenis KFA tidak valid pada baris {reader.line_num}.")
            record = referensi.setdefault(kode, {"kode": kode, "nama": nama, "jenis": jenis,
                                                 "sumber": path.name, "rincian": []})
            if record["nama"] != nama or record["jenis"] != jenis:
                raise ValueError(f"Kode {kode} memiliki nama atau jenis yang bertentangan.")
            if item not in record["rincian"]:
                record["rincian"].append(item)
    if not referensi:
        raise ValueError("CSV tidak memuat referensi KFA.")
    return referensi
