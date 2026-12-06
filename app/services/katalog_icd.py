import re

from sqlalchemy import case, or_, select

from app.models import KatalogICD

# Padanan istilah keluhan untuk katalog berbahasa Inggris. Kode selalu dibaca dari katalog.
PADANAN_KELUHAN = {
    "nyeri dada": ("chest pain",),
    "dada sakit": ("chest pain",),
    "sesak": ("dyspnea", "dyspnoea", "shortness of breath"),
    "sesak napas": ("dyspnea", "dyspnoea", "shortness of breath"),
    "sesak nafas": ("dyspnea", "dyspnoea", "shortness of breath"),
    "sakit kepala": ("headache",),
    "nyeri kepala": ("headache",),
    "nyeri perut": ("abdominal pain",),
    "sakit perut": ("abdominal pain",),
    "demam": ("fever",),
    "batuk": ("cough",),
    "mual": ("nausea",),
    "muntah": ("vomiting",),
    "pusing": ("dizziness",),
}
KATA_KONTEKS = {
    "ada", "atau", "dan", "dengan", "dari", "hari", "jam", "keluhan",
    "mengeluh", "menit", "minggu", "pasien", "sejak", "selama", "sudah",
    "tadi", "tahun", "yang",
}
PEMISAH = re.compile(r"[,;!?.\n]+|\b(?:tetapi|namun)\b")
NEGASI = re.compile(r"\b(?:tidak|tanpa|menyangkal|bukan)\b")
KODE = re.compile(r"[a-z]\d{2}(?:\.[a-z\d]{1,4})?")


async def saran_keluhan(db, keluhan):
    teks = keluhan.strip().casefold()
    nama = KatalogICD.nama
    kode = KatalogICD.kode
    query = select(KatalogICD.kode, KatalogICD.nama).where(KatalogICD.versi == "10")
    if KODE.fullmatch(teks):
        return (await db.execute(
            query.where(kode.istartswith(teks, autoescape=True))
            .order_by((kode == teks.upper()).desc(), kode).limit(8)
        )).mappings().all()

    frasa = []
    for bagian in PEMISAH.split(teks):
        afirmatif = NEGASI.split(bagian, maxsplit=1)[0]
        kata = [kata for kata in re.findall(r"[^\W\d_]+", afirmatif)
                if len(kata) >= 3 and kata not in KATA_KONTEKS]
        frasa.extend(" ".join(kata[i:i+2]) for i in range(len(kata) - 1))
        frasa.extend(kata)
    istilah = list(dict.fromkeys(
        padanan for kandidat in frasa for padanan in (kandidat, *PADANAN_KELUHAN.get(kandidat, ()))
    ))[:24]
    if not istilah:
        return []
    cocok = [nama.icontains(term, autoescape=True) for term in istilah]
    bobot = [case((kondisi, 4 if " " in term else 1), else_=0)
             for term, kondisi in zip(istilah, cocok, strict=True)]
    awalan = [nama.istartswith(term, autoescape=True) for term in istilah]
    # Keluhan bebas menampilkan kandidat gejala. Entri lainnya hanya jika nama katalog cocok utuh.
    return (await db.execute(
        query.where(or_(*cocok))
        .where(or_(kode.istartswith("R"), *[nama.ilike(term) for term in istilah]))
        .order_by(sum(bobot).desc(), case((or_(*awalan), 1), else_=0).desc(), kode).limit(8)
    )).mappings().all()
