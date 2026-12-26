"""Command line helpers.

  uv run python -m app.cli create-user --username dosen1 --name "dr. Ahmad" --role teacher
  uv run python -m app.cli seed-demo        # demo users + placement, for local trials only
"""
import argparse
import asyncio
import csv
import re
import getpass
import secrets
from datetime import date
from pathlib import Path

from sqlalchemy import insert, select

from app.auth import hash_password
from app.database import AsyncSessionLocal, settings
from app.models import (
    JenisKarya, KatalogICD, KatalogObat, KatalogPemeriksaan, Pasien, Penempatan, Role, ReferensiKFA, Rubrik, RubrikKriteria, Stase, User,
)
from app.services.kfa import KODE_OBAT, ambil_katalog_obat, baca_ekspor_mlite
from app.services.workflow import tugaskan_pasien


async def create_user(username: str, name: str, role: Role, nomor_induk: str | None, password: str) -> None:
    async with AsyncSessionLocal() as db:
        if (await db.execute(select(User).where(User.username == username))).scalar_one_or_none():
            raise SystemExit(f"User '{username}' already exists.")
        db.add(User(username=username, password_hash=hash_password(password), nama_lengkap=name,
                    role=role, nomor_induk=nomor_induk))
        await db.commit()
    print(f"Created {role.value} '{username}'.")


async def seed_demo() -> None:
    """Local trial data. Passwords are random and printed once."""
    async with AsyncSessionLocal() as db:
        if (await db.execute(select(User).where(User.username == "demo-dosen"))).scalar_one_or_none():
            raise SystemExit("Demo data already present.")
        pw = {u: secrets.token_urlsafe(9) for u in ("demo-admin", "demo-dosen", "demo-mhs", "demo-loket")}
        spec = [("demo-admin", "Admin Demo", Role.ADMIN), ("demo-dosen", "dr. Demo, Sp.PD", Role.TEACHER),
                ("demo-mhs", "Mahasiswa Demo", Role.STUDENT), ("demo-loket", "Petugas Loket Demo", Role.REGISTRAR)]
        users = {u: User(username=u, password_hash=hash_password(pw[u]), nama_lengkap=n, role=r) for u, n, r in spec}
        stase = Stase(nama="Ilmu Penyakit Dalam")
        pasien = Pasien(no_rm="RM-900001", nama_lengkap="Pasien Demo")
        db.add_all([*users.values(), stase, pasien])
        await db.flush()
        pen = Penempatan(mahasiswa_id=users["demo-mhs"].id, pembimbing_id=users["demo-dosen"].id,
                         stase_id=stase.id, mulai=date.today())
        db.add(pen)
        await db.flush()
        await tugaskan_pasien(db, users["demo-dosen"], pen, pasien.id, mulai=date.today())
        await db.commit()
    print("Demo accounts (shown once):")
    for u, p in pw.items():
        print(f"  {u:12} {p}")
    print("The student can see patient RM-900001 but NOT its real chart until the teacher enables it.")


async def impor_icd(path: str, versi: str) -> None:
    entri = {}
    with open(path, encoding="utf-8-sig", newline="") as sumber:
        reader = csv.DictReader(sumber)
        if not {"kode", "nama"}.issubset(reader.fieldnames or ()):
            raise SystemExit("CSV harus memiliki kolom kode dan nama.")
        for row in reader:
            kode = (row["kode"] or "").strip().upper()
            nama = (row["nama"] or "").strip()
            if (len(kode) > 15 or not re.fullmatch(r"[A-Z0-9]+(?:[.][A-Z0-9]+)?", kode)
                    or not 1 <= len(nama) <= 250 or kode in entri):
                raise SystemExit(f"Kode, nama, atau duplikasi tidak valid pada baris {reader.line_num}.")
            entri[kode] = nama
    if not entri:
        raise SystemExit("CSV tidak berisi entri ICD.")
    async with AsyncSessionLocal() as db:
        katalog = {item.kode: item for item in await db.scalars(
            select(KatalogICD).where(KatalogICD.versi == versi),
        )}
        for kode, nama in entri.items():
            if kode in katalog:
                katalog[kode].nama = nama
            else:
                db.add(KatalogICD(versi=versi, kode=kode, nama=nama))
        await db.commit()
    print(f"{len(entri)} entri ICD-{versi} diproses.")


def baca_katalog_csv(path: str, *, panjang_nama: int = 150) -> dict[str, str]:
    entri = {}
    with open(path, encoding="utf-8-sig", newline="") as sumber:
        reader = csv.DictReader(sumber)
        if not {"kode", "nama"}.issubset(reader.fieldnames or ()):
            raise SystemExit("CSV harus memiliki kolom kode dan nama.")
        for row in reader:
            kode = (row["kode"] or "").strip().upper()
            nama = (row["nama"] or "").strip()
            if not 1 <= len(kode) <= 40 or not 1 <= len(nama) <= panjang_nama or kode in entri:
                raise SystemExit(f"Kode, nama, atau duplikasi tidak valid pada baris {reader.line_num}.")
            entri[kode] = nama
    if not entri:
        raise SystemExit("CSV tidak berisi entri katalog.")
    return entri


async def impor_obat(path: str) -> None:
    entri = baca_katalog_csv(path, panjang_nama=500)
    async with AsyncSessionLocal() as db:
        katalog = {obat.kode: obat for obat in await db.scalars(select(KatalogObat))}
        for kode, nama in entri.items():
            if kode in katalog:
                katalog[kode].nama = nama
            else:
                db.add(KatalogObat(kode=kode, nama=nama))
        await db.commit()
    print(f"{len(entri)} entri obat diproses.")


async def impor_kfa_obat(dry_run: bool) -> None:
    client_id = settings.satusehat_client_id
    client_secret = settings.satusehat_client_secret
    if not client_id or not client_secret:
        raise SystemExit("Isi SATUSEHAT_CLIENT_ID dan SATUSEHAT_CLIENT_SECRET produksi pada .env lokal.")
    try:
        entri, panjang = await asyncio.to_thread(
            ambil_katalog_obat, client_id.get_secret_value(), client_secret.get_secret_value(),
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    async with AsyncSessionLocal() as db:
        katalog = dict((await db.execute(select(KatalogObat.kode, KatalogObat.nama))).all())
        baru = {kode: nama for kode, nama in entri.items() if kode not in katalog}
        konflik = sum(kode in katalog and katalog[kode] != nama for kode, nama in entri.items())
        if not dry_run:
            db.add_all(KatalogObat(kode=kode, nama=nama) for kode, nama in baru.items())
            await db.commit()
    status = "simulasi" if dry_run else "impor"
    print(f"KFA ({status}): {len(baru)} baru, {len(entri) - len(baru) - konflik} sudah cocok, "
          f"{konflik} nama lokal dipertahankan, {panjang} nama melampaui kapasitas katalog.")


async def impor_kfa_mlite(path: Path, dry_run: bool) -> None:
    try:
        referensi = baca_ekspor_mlite(path)
    except (OSError, ValueError, csv.Error) as exc:
        raise SystemExit(str(exc)) from None
    produk = {kode: item["nama"] for kode, item in referensi.items()
              if item["jenis"] == "obat" and KODE_OBAT.fullmatch(kode)}
    async with AsyncSessionLocal() as db:
        ref_lokal = {row.kode: row for row in await db.scalars(select(ReferensiKFA))}
        katalog = dict((await db.execute(select(KatalogObat.kode, KatalogObat.nama))).all())
        ref_baru = [item for kode, item in referensi.items() if kode not in ref_lokal]
        ref_ubah = [(ref_lokal[kode], item) for kode, item in referensi.items() if kode in ref_lokal
                    and (ref_lokal[kode].nama, ref_lokal[kode].jenis, ref_lokal[kode].rincian)
                    != (item["nama"], item["jenis"], item["rincian"])]
        katalog_baru = [{"kode": kode, "nama": nama} for kode, nama in produk.items() if kode not in katalog]
        konflik = sum(kode in katalog and katalog[kode] != nama for kode, nama in produk.items())
        if not dry_run:
            if ref_baru:
                await db.execute(insert(ReferensiKFA), ref_baru)
            for row, item in ref_ubah:
                row.nama, row.jenis, row.rincian, row.sumber = (
                    item["nama"], item["jenis"], item["rincian"], item["sumber"],
                )
            if katalog_baru:
                await db.execute(insert(KatalogObat), katalog_baru)
            await db.commit()
    status = "simulasi" if dry_run else "impor"
    print(f"KFA mLITE ({status}): {len(referensi)} referensi, {len(ref_baru)} baru, {len(ref_ubah)} diperbarui. "
          f"Katalog Farmasi: {len(produk)} kode, {len(katalog_baru)} baru, {konflik} nama lokal dipertahankan. "
          f"{len(referensi) - len(produk)} kode khusus referensi.")


async def impor_pemeriksaan(path: str, jenis: str) -> None:
    entri = baca_katalog_csv(path)
    async with AsyncSessionLocal() as db:
        katalog = {item.kode: item for item in await db.scalars(
            select(KatalogPemeriksaan).where(KatalogPemeriksaan.jenis == jenis),
        )}
        for kode, nama in entri.items():
            if kode in katalog:
                katalog[kode].nama = nama
            else:
                db.add(KatalogPemeriksaan(jenis=jenis, kode=kode, nama=nama))
        await db.commit()
    print(f"{len(entri)} entri {jenis} diproses.")


async def buat_rubrik_soap_demo() -> None:
    nama = "Rubrik SOAP contoh"
    async with AsyncSessionLocal() as db:
        if await db.scalar(select(Rubrik.id).where(Rubrik.nama == nama, Rubrik.jenis == JenisKarya.SOAP).limit(1)):
            print("Rubrik SOAP contoh sudah tersedia.")
            return
        db.add(Rubrik(nama=nama, jenis=JenisKarya.SOAP, kriteria=[
            RubrikKriteria(urutan=i, nama=label, bobot=1, skor_maks=4)
            for i, label in enumerate(("Subjektif", "Objektif", "Asesmen", "Rencana"), start=1)
        ]))
        await db.commit()
    print("Rubrik SOAP contoh dibuat untuk evaluasi lokal.")


def main() -> None:
    ap = argparse.ArgumentParser(prog="app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("--username", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--role", required=True, choices=[r.value for r in Role])
    c.add_argument("--nomor-induk")
    sub.add_parser("seed-demo")
    sub.add_parser("buat-rubrik-soap-demo")
    icd = sub.add_parser("impor-icd")
    icd.add_argument("--versi", choices=["10", "11"], required=True)
    icd.add_argument("csv")
    obat = sub.add_parser("impor-obat")
    obat.add_argument("csv")
    kfa = sub.add_parser("impor-kfa-obat")
    kfa.add_argument("--dry-run", action="store_true")
    mlite = sub.add_parser("impor-kfa-mlite")
    mlite.add_argument("csv", type=Path)
    mlite.add_argument("--dry-run", action="store_true")
    pemeriksaan = sub.add_parser("impor-pemeriksaan")
    pemeriksaan.add_argument("--jenis", choices=["laboratorium", "radiologi"], required=True)
    pemeriksaan.add_argument("csv")
    spesimen = sub.add_parser("impor-spesimen")
    spesimen.add_argument("--sumber", choices=["snomed", "loinc"], required=True)
    spesimen.add_argument("--versi", required=True)
    spesimen.add_argument("berkas", type=Path)
    a = ap.parse_args()
    if a.cmd == "create-user":
        pw = getpass.getpass("Password (min 10 chars): ")
        if len(pw) < 10 or pw != getpass.getpass("Repeat: "):
            raise SystemExit("Password too short or not matching.")
        asyncio.run(create_user(a.username, a.name, Role(a.role), a.nomor_induk, pw))
    elif a.cmd == "impor-icd":
        asyncio.run(impor_icd(a.csv, a.versi))
    elif a.cmd == "impor-spesimen":
        from app.services.impor_spesimen import impor_spesimen
        try:
            asyncio.run(impor_spesimen(a.berkas, a.sumber, a.versi))
        except (ValueError, OSError) as exc:
            raise SystemExit(str(exc)) from exc
    elif a.cmd == "impor-obat":
        asyncio.run(impor_obat(a.csv))
    elif a.cmd == "impor-kfa-obat":
        asyncio.run(impor_kfa_obat(a.dry_run))
    elif a.cmd == "impor-kfa-mlite":
        asyncio.run(impor_kfa_mlite(a.csv, a.dry_run))
    elif a.cmd == "impor-pemeriksaan":
        asyncio.run(impor_pemeriksaan(a.csv, a.jenis))
    elif a.cmd == "buat-rubrik-soap-demo":
        asyncio.run(buat_rubrik_soap_demo())
    else:
        asyncio.run(seed_demo())


if __name__ == "__main__":
    main()
