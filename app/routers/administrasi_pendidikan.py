from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.auth import hash_password, require_user, verify_csrf
from app.database import get_db
from app.models import JenisKarya, Penempatan, Role, Rubrik, RubrikKriteria, Stase, User
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/pendidikan/admin")
admin = require_user(Role.ADMIN)
Nama = Annotated[str, Form(), StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Peran = Literal["student", "teacher"]


@router.get("", response_class=HTMLResponse)
async def pengaturan(
    request: Request, user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    akun = (await db.scalars(select(User).where(User.role.in_((Role.STUDENT, Role.TEACHER)))
                             .order_by(User.nama_lengkap, User.id))).all()
    stase = (await db.scalars(select(Stase).order_by(Stase.nama, Stase.id))).all()
    mahasiswa, pembimbing = aliased(User), aliased(User)
    placements = (await db.execute(
        select(Penempatan, mahasiswa.nama_lengkap, pembimbing.nama_lengkap, Stase.nama)
        .join(mahasiswa, mahasiswa.id == Penempatan.mahasiswa_id)
        .join(pembimbing, pembimbing.id == Penempatan.pembimbing_id)
        .join(Stase, Stase.id == Penempatan.stase_id)
        .order_by(Penempatan.mulai.desc(), Penempatan.id.desc())
    )).all()
    rubrik = (await db.scalars(
        select(Rubrik).where(Rubrik.jenis == JenisKarya.SOAP)
        .options(selectinload(Rubrik.kriteria)).order_by(Rubrik.aktif.desc(), Rubrik.nama, Rubrik.id),
    )).all()
    return templates.TemplateResponse(
        request=request, name="administrasi_pendidikan.html", headers={"Cache-Control": "no-store"},
        context={
            "active_menu": "administrasi_pendidikan", "akun": akun, "stase": stase,
            "mahasiswa": [item for item in akun if item.is_active and item.role == Role.STUDENT],
            "akun_pembimbing": [item for item in akun if item.is_active and item.role == Role.TEACHER],
            "penempatan": placements, "rubrik": rubrik,
        },
    )


async def simpan(
    db: AsyncSession, request: Request, user: User, item: User | Stase | Penempatan | Rubrik,
    bagian: str, aksi: str = "create",
):
    db.add(item)
    try:
        await db.flush()
        await log(db, user, aksi, item.__tablename__, item.id, ip=request.client.host if request.client else None)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Data sudah terdaftar atau referensinya telah berubah.") from None
    return RedirectResponse(f"/pendidikan/admin#{bagian}", status_code=303)


@router.post("/akun", dependencies=[Depends(verify_csrf)])
async def buat_akun(
    request: Request, nama: Nama, role: Annotated[Peran, Form()],
    username: Annotated[str, Form(pattern=r"^[a-z0-9][a-z0-9._-]{0,49}$")],
    password: Annotated[str, Form()],
    konfirmasi: Annotated[str, Form()],
    nomor_induk: Annotated[str, Form(max_length=30)] = "",
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    if not 10 <= len(password) <= 128:
        raise HTTPException(422, "Kata sandi harus berisi 10 sampai 128 karakter.")
    if password != konfirmasi:
        raise HTTPException(422, "Konfirmasi kata sandi berbeda.")
    if await db.scalar(select(User.id).where(User.username == username)):
        raise HTTPException(409, "Nama pengguna sudah digunakan.")
    akun = User(username=username, nama_lengkap=nama, role=Role(role),
                password_hash=hash_password(password), nomor_induk=nomor_induk.strip() or None)
    return await simpan(db, request, user, akun, "akun")


@router.post("/stase", dependencies=[Depends(verify_csrf)])
async def buat_stase(
    request: Request, nama: Nama, departemen: Annotated[str, Form(max_length=100)] = "",
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    return await simpan(db, request, user, Stase(nama=nama, departemen=departemen.strip() or None), "stase")


@router.post("/penempatan", dependencies=[Depends(verify_csrf)])
async def buat_penempatan(
    request: Request, mahasiswa_id: Annotated[int, Form(gt=0)], pembimbing_id: Annotated[int, Form(gt=0)],
    stase_id: Annotated[int, Form(gt=0)], mulai: Annotated[date, Form()],
    selesai: Annotated[date | None, Form()] = None,
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    if selesai is not None and selesai < mulai:
        raise HTTPException(422, "Tanggal selesai harus sama dengan atau setelah tanggal mulai.")
    mahasiswa = await db.get(User, mahasiswa_id)
    pembimbing = await db.get(User, pembimbing_id)
    if not mahasiswa or mahasiswa.role != Role.STUDENT or not mahasiswa.is_active:
        raise HTTPException(422, "Pilih akun mahasiswa aktif.")
    if not pembimbing or pembimbing.role != Role.TEACHER or not pembimbing.is_active:
        raise HTTPException(422, "Pilih akun pembimbing aktif.")
    if await db.get(Stase, stase_id) is None:
        raise HTTPException(422, "Pilih stase yang tersedia.")
    item = Penempatan(mahasiswa_id=mahasiswa_id, pembimbing_id=pembimbing_id,
                      stase_id=stase_id, mulai=mulai, selesai=selesai)
    return await simpan(db, request, user, item, "penempatan")


@router.post("/penempatan/{penempatan_id}/tanggal-selesai", dependencies=[Depends(verify_csrf)])
async def ubah_akhir_penempatan(
    request: Request, penempatan_id: int, selesai: Annotated[date | None, Form()] = None,
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    item = await db.get(Penempatan, penempatan_id)
    if item is None:
        raise HTTPException(404, "Penempatan tidak ditemukan.")
    if selesai is not None and selesai < item.mulai:
        raise HTTPException(422, "Tanggal selesai harus sama dengan atau setelah tanggal mulai.")
    item.selesai = selesai
    return await simpan(db, request, user, item, "penempatan", "update")


@router.post("/rubrik", dependencies=[Depends(verify_csrf)])
async def buat_rubrik(
    request: Request,
    nama: Annotated[str, Form(), StringConstraints(strip_whitespace=True, min_length=1, max_length=120)],
    kriteria: Annotated[list[str], Form(min_length=1, max_length=40)],
    bobot: Annotated[list[str], Form(min_length=1, max_length=40)],
    skor_maks: Annotated[list[int], Form(min_length=1, max_length=40)],
    deskripsi: Annotated[list[str], Form(min_length=1, max_length=40)],
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    if not len(kriteria) == len(bobot) == len(skor_maks) == len(deskripsi):
        raise HTTPException(422, "Lengkapi setiap baris kriteria.")
    rows = []
    nama_dipakai = set()
    for i, (label, berat, maks, catatan) in enumerate(zip(kriteria, bobot, skor_maks, deskripsi, strict=True), start=1):
        label, catatan = label.strip(), catatan.strip()
        try:
            if len(berat) > 12:
                raise InvalidOperation
            nilai = Decimal(berat)
            if not nilai.is_finite() or not Decimal("0.01") <= nilai <= Decimal("999.99"):
                raise InvalidOperation
            if nilai != nilai.quantize(Decimal("0.01")):
                raise InvalidOperation
        except InvalidOperation:
            raise HTTPException(422, f"Bobot kriteria {i} harus 0,01 sampai 999,99 dengan maksimal dua desimal.") from None
        if not 0 < len(label) <= 120 or len(catatan) > 500 or not 1 <= maks <= 100:
            raise HTTPException(422, f"Periksa nama, deskripsi, dan skor maksimum kriteria {i}.")
        if label.casefold() in nama_dipakai:
            raise HTTPException(422, "Gunakan nama berbeda untuk setiap kriteria.")
        nama_dipakai.add(label.casefold())
        rows.append(RubrikKriteria(urutan=i, nama=label, deskripsi=catatan or None, bobot=nilai, skor_maks=maks))
    return await simpan(db, request, user, Rubrik(nama=nama, jenis=JenisKarya.SOAP, aktif=True, kriteria=rows), "rubrik")


@router.post("/rubrik/{rubrik_id}/status", dependencies=[Depends(verify_csrf)])
async def ubah_status_rubrik(
    request: Request, rubrik_id: int, aktif: Annotated[bool, Form()],
    user: User = Depends(admin), db: AsyncSession = Depends(get_db),
):
    item = await db.scalar(select(Rubrik).where(Rubrik.id == rubrik_id, Rubrik.jenis == JenisKarya.SOAP)
                           .options(selectinload(Rubrik.kriteria)))
    if item is None:
        raise HTTPException(404, "Rubrik SOAP tidak ditemukan.")
    if aktif and not item.kriteria:
        raise HTTPException(409, "Rubrik memerlukan kriteria untuk diaktifkan.")
    if item.aktif == aktif:
        return RedirectResponse("/pendidikan/admin#rubrik", status_code=303)
    item.aktif = aktif
    return await simpan(db, request, user, item, "rubrik", "activate" if aktif else "deactivate")
