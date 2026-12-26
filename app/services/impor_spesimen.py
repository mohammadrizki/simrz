import csv
import io
import re
from collections import defaultdict, deque
from pathlib import PurePosixPath
from zipfile import ZipFile

from sqlalchemy import delete, insert

from app.database import AsyncSessionLocal
from app.models import PemeriksaanLoinc, SistemSampelLoinc, TerminologiSpesimen
from app.services.laboratorium import SISTEM_LOINC, SISTEM_SNOMED_CT

AKAR_SPESIMEN = "123038009"
IS_A = "116680003"
INFERRED = "900000000000011006"
FSN = "900000000000003001"


def baca_snomed_snapshot(path):
    with ZipFile(path) as arsip:
        def rows(awalan):
            anggota = [
                nama for nama in arsip.namelist()
                if PurePosixPath(nama).name.startswith(awalan) and nama.endswith(".txt")
            ]
            if not anggota:
                raise ValueError(f"Paket RF2 Snapshot tidak memuat {awalan}.")
            for nama in anggota:
                with arsip.open(nama) as stream:
                    yield from csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"), delimiter="\t")

        aktif = {item["id"] for item in rows("sct2_Concept_Snapshot_") if item["active"] == "1"}
        anak = defaultdict(list)
        for item in rows("sct2_Relationship_Snapshot_"):
            if item["active"] == "1" and item["typeId"] == IS_A and item["characteristicTypeId"] == INFERRED:
                if item["sourceId"] in aktif and item["destinationId"] in aktif:
                    anak[item["destinationId"]].append(item["sourceId"])
        keturunan = {AKAR_SPESIMEN}
        antrean = deque([AKAR_SPESIMEN])
        while antrean:
            for kode in anak[antrean.popleft()]:
                if kode not in keturunan:
                    antrean.append(kode)
                    keturunan.add(kode)
        keturunan.remove(AKAR_SPESIMEN)
        nama = {}
        for item in rows("sct2_Description_Snapshot-"):
            if (item["active"] == "1" and item["typeId"] == FSN
                    and item["languageCode"] == "en" and item["conceptId"] in keturunan):
                nama[item["conceptId"]] = item["term"].removesuffix(" (specimen)")
        if not keturunan or keturunan - nama.keys():
            raise ValueError("Snapshot spesimen atau deskripsi bahasa Inggris tidak lengkap.")
        return nama


def baca_loinc_system(path):
    with ZipFile(path) as arsip:
        def rows(lokasi, kolom):
            anggota = [nama for nama in arsip.namelist() if PurePosixPath(nama).parts[-2:] == lokasi]
            if len(anggota) != 1:
                raise ValueError(f"Paket rilis LOINC harus memuat satu {'/'.join(lokasi)}.")
            with arsip.open(anggota[0]) as stream:
                reader = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"))
                if not kolom.issubset(reader.fieldnames or ()):
                    raise ValueError(f"Kolom {lokasi[-1]} tidak lengkap.")
                yield from reader

        kolom_pemeriksaan = {"LOINC_NUM", "CLASSTYPE", "STATUS", "LONG_COMMON_NAME", "COMPONENT", "SHORTNAME", "RELATEDNAMES2", "PanelType"}
        laboratorium = {
            item["LOINC_NUM"]: dict(
                kode=item["LOINC_NUM"], nama=item["LONG_COMMON_NAME"],
                pencarian=" ".join(item[k] for k in ("LONG_COMMON_NAME", "COMPONENT", "SHORTNAME", "RELATEDNAMES2")).lower(),
                panel=bool(item["PanelType"]),
                peringkat=int(item["COMMON_TEST_RANK"]) or None if item.get("COMMON_TEST_RANK") else None,
            )
            for item in rows(("LoincTable", "Loinc.csv"), kolom_pemeriksaan)
            if item["CLASSTYPE"] == "1" and item["STATUS"] == "ACTIVE"
        }
        bagian_system = {
            item["PartNumber"]: (item["PartDisplayName"] or item["PartName"]).strip()
            for item in rows(("PartFile", "Part.csv"), {"PartNumber", "PartTypeName", "PartName", "PartDisplayName", "Status"})
            if item["PartTypeName"].strip().upper() == "SYSTEM" and item["Status"].strip().upper() == "ACTIVE"
        }
        kaitan = {
            (item["LoincNumber"], item["PartNumber"])
            for item in rows(("PartFile", "LoincPartLink_Primary.csv"), {"LoincNumber", "PartNumber", "PartTypeName"})
            if item["PartTypeName"] == "SYSTEM" and item["LoincNumber"] in laboratorium
            and item["PartNumber"] in bagian_system
        }
        return {kode: bagian_system[kode] for _, kode in kaitan}, kaitan, list(laboratorium.values())


async def impor_spesimen(path, sumber, versi):
    if len(versi) > 80 or not versi.strip():
        raise ValueError("Versi terminologi harus diisi.")
    kaitan = set()
    if sumber == "snomed":
        entri = baca_snomed_snapshot(path)
        sistem, pola = SISTEM_SNOMED_CT, r"[0-9]{6,18}"
    else:
        entri, kaitan, pemeriksaan = baca_loinc_system(path)
        sistem, pola = SISTEM_LOINC, r"LP[0-9]+-[0-9]"
    if not entri or any(not re.fullmatch(pola, kode) or not 1 <= len(nama) <= 255 for kode, nama in entri.items()):
        raise ValueError("Katalog kosong atau berisi kode atau deskripsi yang tidak valid.")
    data = [dict(sistem=sistem, kode=kode, label=nama, display=nama, versi=versi.strip())
            for kode, nama in entri.items()]
    async with AsyncSessionLocal() as db:
        await db.execute(delete(TerminologiSpesimen).where(TerminologiSpesimen.sistem == sistem))
        for index in range(0, len(data), 500):
            await db.execute(insert(TerminologiSpesimen), data[index:index + 500])
        if sumber == "loinc":
            await db.execute(delete(PemeriksaanLoinc))
            for index in range(0, len(pemeriksaan), 500):
                await db.execute(insert(PemeriksaanLoinc), pemeriksaan[index:index + 500])
            await db.execute(delete(SistemSampelLoinc))
            relasi = [dict(pemeriksaan=pemeriksaan, kode=kode) for pemeriksaan, kode in sorted(kaitan)]
            for index in range(0, len(relasi), 500):
                await db.execute(insert(SistemSampelLoinc), relasi[index:index + 500])
        await db.commit()
    print(f"{len(data)} entri {sumber} versi {versi} diimpor.")
