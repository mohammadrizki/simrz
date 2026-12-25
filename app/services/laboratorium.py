from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

MAKS_PARAMETER = 12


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
        if not 1 <= len(kolom) <= 5 or not kolom[0] or any(len(isi) > 120 for isi in kolom):
            raise HTTPException(422, "Format parameter panel tidak valid.")
        nama, satuan, rujukan, bawah, atas = (kolom + [""] * 5)[:5]
        batas_bawah, batas_atas = angka_opsional(bawah), angka_opsional(atas)
        if (bawah and batas_bawah is None or atas and batas_atas is None
                or batas_bawah is not None and batas_atas is not None and batas_bawah >= batas_atas):
            raise HTTPException(422, f"Batas kritis parameter {nama} tidak valid.")
        parameter.append(dict(nama=nama, satuan=satuan, rujukan=rujukan, bawah=bawah, atas=atas))
    if not parameter or len(parameter) > MAKS_PARAMETER or len({p["nama"].casefold() for p in parameter}) != len(parameter):
        raise HTTPException(422, "Isi maksimal 12 parameter panel dengan nama yang berbeda.")
    return {"kode": kode, "parameter": parameter}


def panel_pesanan(lokasi, kode):
    panel = lokasi.panel_laboratorium or {}
    return panel.get("parameter", []) if kode and panel.get("kode") == kode else []


def hasil_parameter(form, panel):
    kolom = [form.getlist(key) for key in ("parameter_hasil", "nilai_hasil", "satuan_hasil", "rujukan_hasil", "catatan_hasil")]
    if not any(kolom):
        return []
    if len({len(field) for field in kolom}) != 1 or len(kolom[0]) > MAKS_PARAMETER:
        raise HTTPException(422, "Daftar parameter hasil tidak valid.")
    if any(not isinstance(isi, str) or len(isi) > 150 for field in kolom for isi in field):
        raise HTTPException(422, "Isian parameter hasil maksimal 150 karakter.")
    konfigurasi = {item["nama"]: item for item in panel}
    if panel and [nama.strip() for nama in kolom[0]] != list(konfigurasi):
        raise HTTPException(409, "Konfigurasi panel berubah. Buka kembali formulir hasil.")
    hasil = []
    for nama, nilai, satuan, rujukan, catatan in zip(*kolom, strict=True):
        nama, nilai, satuan, rujukan, catatan = (isi.strip() for isi in (nama, nilai, satuan, rujukan, catatan))
        if not any((nilai, catatan)) and (not nama or nama in konfigurasi):
            continue
        if not nama or not nilai:
            raise HTTPException(422, "Isi nama dan nilai setiap parameter yang dilaporkan.")
        konfigurasi_item = konfigurasi.get(nama)
        kritis = False
        if konfigurasi_item:
            satuan, rujukan = konfigurasi_item["satuan"], konfigurasi_item["rujukan"]
            bawah, atas = (angka_opsional(konfigurasi_item[key]) for key in ("bawah", "atas"))
            angka = angka_opsional(nilai)
            if (bawah is not None or atas is not None) and angka is None:
                raise HTTPException(422, f"Isi nilai numerik untuk parameter {nama} yang memiliki batas kritis.")
            kritis = angka is not None and (bawah is not None and angka < bawah or atas is not None and angka > atas)
        hasil.append(dict(nama=nama, nilai=nilai, satuan=satuan, rujukan=rujukan, catatan=catatan, kritis=kritis))
    return hasil


def ringkas_parameter(hasil):
    return "\n".join(
        f'{item["nama"]}: {item["nilai"]} {item["satuan"]}'.rstrip()
        + (f' (rujukan {item["rujukan"]})' if item["rujukan"] else "")
        + (" · Kritis" if item["kritis"] else "")
        + (f' · {item["catatan"]}' if item["catatan"] else "")
        for item in hasil
    )
