"""Command line helpers.

  uv run python -m app.cli create-user --username dosen1 --name "dr. Ahmad" --role teacher
  uv run python -m app.cli seed-demo        # demo users + placement, for local trials only
"""
import argparse
import asyncio
import getpass
import secrets
from datetime import date

from sqlalchemy import select

from app.auth import hash_password
from app.database import AsyncSessionLocal
from app.models import Pasien, Penempatan, Role, Stase, User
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


def main() -> None:
    ap = argparse.ArgumentParser(prog="app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("--username", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--role", required=True, choices=[r.value for r in Role])
    c.add_argument("--nomor-induk")
    sub.add_parser("seed-demo")
    a = ap.parse_args()
    if a.cmd == "create-user":
        pw = getpass.getpass("Password (min 10 chars): ")
        if len(pw) < 10 or pw != getpass.getpass("Repeat: "):
            raise SystemExit("Password too short or not matching.")
        asyncio.run(create_user(a.username, a.name, Role(a.role), a.nomor_induk, pw))
    else:
        asyncio.run(seed_demo())


if __name__ == "__main__":
    main()
