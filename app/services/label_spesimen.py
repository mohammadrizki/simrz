import re

# Standard Code 39 width masks for the characters used by SIMRZ specimen IDs.
# Mask reference: https://github.com/zxing/zxing/blob/master/core/src/main/java/com/google/zxing/oned/Code39Reader.java
POLA_CODE39 = dict(zip(
    "0123456789SP-*",
    (0x034, 0x121, 0x061, 0x160, 0x031, 0x130, 0x070, 0x025, 0x124, 0x064,
     0x046, 0x052, 0x085, 0x094),
    strict=True,
))
POLA_ID = re.compile(r"SP-[1-9][0-9]{0,15}-[1-9][0-9]{0,8}")


def identitas_spesimen_baru(order):
    return f"SP-{order.id}-{len(order.riwayat_spesimen or []) + 1}"


def barcode_spesimen(identitas):
    if not identitas or not POLA_ID.fullmatch(identitas):
        return None
    posisi = 10
    batang = []
    for karakter in f"*{identitas}*":
        pola = POLA_CODE39[karakter]
        for indeks in range(9):
            lebar = 2 if pola & (1 << (8 - indeks)) else 1
            if indeks % 2 == 0:
                batang.append((posisi, lebar))
            posisi += lebar
        posisi += 1
    return posisi + 9, batang


UKURAN_STIKER = {
    "tabung": (40, 20, "Tabung darah"),
    "pot": (50, 25, "Pot urine atau feses"),
    "wadah": (60, 30, "Wadah spesimen lebih lebar"),
}


def ukuran_stiker_bawaan(jenis):
    kata = set(re.findall(r"\w+", jenis.casefold()))
    if kata & {"urine", "urin", "feses", "stool"}:
        return "pot"
    if kata & {"darah", "serum", "plasma", "blood"}:
        return "tabung"
    return "wadah"
