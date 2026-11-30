"""Supervisor screens: which parts of the real chart each student may read."""
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import (
    BAGIAN_TERSEDIA, BagianRekam, Pasien, Penempatan, PenugasanPasien, Role, Stase, User,
)
from app.models.academic import LABEL_BAGIAN
from app.services import akses
from app.services.workflow import WorkflowError, tugaskan_pasien
from app.templating import templates

router = APIRouter(prefix="/pembimbing")
pembimbing = require_user(Role.TEACHER, Role.ADMIN)


async def _baris_context(db: AsyncSession, png: PenugasanPasien, error: str | None = None) -> dict:
    pasien = await db.get(Pasien, png.pasien_id)
    aktif = (await akses.peta_akses(db, [png.id]))[png.id]
    return dict(png=png, pasien=pasien, aktif=aktif, bagian_list=list(BagianRekam),
                tersedia=BAGIAN_TERSEDIA, label=LABEL_BAGIAN, error=error)


async def _muat_penugasan(db: AsyncSession, penugasan_id: int) -> PenugasanPasien:
    png = await db.get(PenugasanPasien, penugasan_id)
    if png is None:
        raise WorkflowError("Assignment not found.")
    return png


@router.get("/akses", response_class=HTMLResponse)
async def halaman_akses(
    request: Request, ok: str | None = None, galat: str | None = None,
    user: User = Depends(pembimbing), db: AsyncSession = Depends(get_db),
):
    stmt = select(Penempatan).order_by(Penempatan.mulai.desc())
    if user.role == Role.TEACHER:
        stmt = stmt.where(Penempatan.pembimbing_id == user.id)
    placements = (await db.execute(stmt)).scalars().all()
    daftar = []
    for pen in placements:
        mhs = await db.get(User, pen.mahasiswa_id)
        stase = await db.get(Stase, pen.stase_id)
        pngs = (await db.execute(
            select(PenugasanPasien).where(PenugasanPasien.penempatan_id == pen.id).order_by(PenugasanPasien.id.desc())
        )).scalars().all()
        daftar.append(dict(pen=pen, mhs=mhs, stase=stase,
                           baris=[await _baris_context(db, p) for p in pngs]))
    return templates.TemplateResponse(request=request, name="pembimbing_akses.html", context={
        "active_menu": "akses", "daftar": daftar, "bagian_list": list(BagianRekam),
        "tersedia": BAGIAN_TERSEDIA, "label": LABEL_BAGIAN, "ok": ok, "galat": galat,
        "hari_ini": date.today().isoformat(),
    })


@router.post("/akses/{penugasan_id}/bagian/{bagian}", response_class=HTMLResponse, dependencies=[Depends(verify_csrf)])
async def ubah_bagian(
    request: Request, penugasan_id: int, bagian: BagianRekam, diizinkan: bool = Form(...),
    user: User = Depends(pembimbing), db: AsyncSession = Depends(get_db),
):
    png = await _muat_penugasan(db, penugasan_id)
    error = None
    try:
        await akses.atur_akses_bagian(db, user, png, bagian, diizinkan)
        await db.commit()
    except WorkflowError as e:
        await db.rollback()
        error = e.pesan
    png = await _muat_penugasan(db, penugasan_id)     # re-load: rollback expires loaded objects
    return templates.TemplateResponse(request=request, name="partials/akses_baris.html",
                                      context=await _baris_context(db, png, error))


@router.post("/akses/{penugasan_id}/semua", response_class=HTMLResponse, dependencies=[Depends(verify_csrf)])
async def ubah_semua(
    request: Request, penugasan_id: int, diizinkan: bool = Form(...),
    user: User = Depends(pembimbing), db: AsyncSession = Depends(get_db),
):
    png = await _muat_penugasan(db, penugasan_id)
    error = None
    try:
        await akses.atur_akses_semua(db, user, png, diizinkan)
        await db.commit()
    except WorkflowError as e:
        await db.rollback()
        error = e.pesan
    png = await _muat_penugasan(db, penugasan_id)     # re-load: rollback expires loaded objects
    return templates.TemplateResponse(request=request, name="partials/akses_baris.html",
                                      context=await _baris_context(db, png, error))


@router.post("/penugasan", dependencies=[Depends(verify_csrf)])
async def tambah_penugasan(
    penempatan_id: int = Form(...), no_rm: str = Form(...), selesai: str = Form(""),
    user: User = Depends(pembimbing), db: AsyncSession = Depends(get_db),
):
    base = "/pembimbing/akses"
    pen = await db.get(Penempatan, penempatan_id)
    pasien = (await db.execute(select(Pasien).where(Pasien.no_rm == no_rm.strip().upper()))).scalar_one_or_none()
    if pen is None or pasien is None:
        return RedirectResponse(f"{base}?galat=Penempatan atau No. RM tidak ditemukan", status_code=303)
    try:
        akhir = date.fromisoformat(selesai) if selesai else None
        await tugaskan_pasien(db, user, pen, pasien.id, mulai=date.today(), selesai=akhir)
        await db.commit()
    except WorkflowError as e:
        await db.rollback()
        return RedirectResponse(f"{base}?galat={e.pesan}", status_code=303)
    except ValueError:
        await db.rollback()
        return RedirectResponse(f"{base}?galat=Format tanggal tidak valid", status_code=303)
    except IntegrityError:
        await db.rollback()
        return RedirectResponse(f"{base}?galat=Pasien sudah ditugaskan pada penempatan ini", status_code=303)
    return RedirectResponse(f"{base}?ok=Pasien {pasien.no_rm} ditugaskan. Akses chart asli masih nonaktif.", status_code=303)
