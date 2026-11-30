from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import Kunjungan, Pasien, PermintaanPenunjang, Role, User
from app.models.auth import PERAN_DOKTER, PERAN_PENUNJANG
from app.services import cakupan_petugas as cakupan
from app.services.workflow import log
from app.templating import templates

router = APIRouter(prefix="/penunjang")
Jenis = Literal["laboratorium", "radiologi"]
PERAN_PEMINTA = (*PERAN_DOKTER, Role.ADMIN)
peminta = require_user(*PERAN_PEMINTA)
pelaksana = require_user(Role.ADMIN, *PERAN_PENUNJANG)


def pastikan_pelaksana(user: User, jenis: Jenis) -> None:
    if user.role != Role.ADMIN and user.role.value != jenis:
        raise HTTPException(403, "Layanan penunjang ini di luar peran Anda.")


def permintaan_untuk_pelaksana(jenis: Jenis, user: User):
    return (
        select(PermintaanPenunjang, Pasien, Kunjungan)
        .join(Kunjungan, Kunjungan.id == PermintaanPenunjang.kunjungan_id)
        .join(Pasien, Pasien.id == Kunjungan.pasien_id)
        .where(PermintaanPenunjang.jenis == jenis, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
    )


@router.get("/{jenis}", response_class=HTMLResponse)
async def antrean(
    request: Request, jenis: Jenis, user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    rows = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user)
        .where(PermintaanPenunjang.status.in_(("menunggu", "diproses")))
        .order_by(PermintaanPenunjang.dibuat_at, PermintaanPenunjang.id)
    )).all()
    return templates.TemplateResponse(request=request, name="penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "antrean": rows}, headers={"Cache-Control": "no-store"})


@router.post("/kunjungan/{kunjungan_id}", dependencies=[Depends(verify_csrf)])
async def buat_permintaan(
    request: Request, kunjungan_id: int, jenis: Annotated[Jenis, Form()],
    pemeriksaan: Annotated[str, Form(min_length=1, max_length=150)],
    user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    if not pemeriksaan.strip():
        raise HTTPException(422, "Isi nama pemeriksaan.")
    if not await cakupan.kunjungan_diizinkan(db, user, kunjungan_id):
        raise HTTPException(404, "Kunjungan tidak ditemukan.")
    pasien_id = await db.scalar(
        update(Kunjungan)
        .where(Kunjungan.id == kunjungan_id, Kunjungan.jenis == "rawat_jalan", Kunjungan.status == "diperiksa",
               cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))
        .values(status=Kunjungan.status).returning(Kunjungan.pasien_id)
    )
    if pasien_id is None:
        raise HTTPException(409, "Mulai pemeriksaan sebelum membuat permintaan penunjang.")
    order = PermintaanPenunjang(kunjungan_id=kunjungan_id, peminta_id=user.id,
                                jenis=jenis, pemeriksaan=pemeriksaan.strip())
    db.add(order)
    await db.flush()
    await log(db, user, "create", "permintaan_penunjang", order.id, pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)


async def transisi(
    request: Request, db: AsyncSession, user: User, order_id: int,
    asal: str, tujuan: str, jenis: Jenis | None = None, *, hasil: str | None = None,
):
    query = (select(Kunjungan.pasien_id, Kunjungan.id)
             .join(PermintaanPenunjang, PermintaanPenunjang.kunjungan_id == Kunjungan.id)
             .where(PermintaanPenunjang.id == order_id, cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user)))
    if jenis is not None:
        query = query.where(PermintaanPenunjang.jenis == jenis)
    kunjungan = (await db.execute(query)).one_or_none()
    if kunjungan is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    nilai = {"status": tujuan}
    if hasil is not None:
        nilai.update(hasil=hasil, hasil_oleh_id=user.id, hasil_at=func.now())
    id_diubah = await db.scalar(
        update(PermintaanPenunjang)
        .where(PermintaanPenunjang.id == order_id, PermintaanPenunjang.status == asal,
               PermintaanPenunjang.kunjungan_id.in_(
                   select(Kunjungan.id).where(Kunjungan.id == kunjungan.id,
                                              cakupan.unit_diizinkan(Kunjungan.unit_layanan_id, user))))
        .values(**nilai).returning(PermintaanPenunjang.id)
    )
    if id_diubah is None:
        raise HTTPException(409, "Status permintaan telah berubah. Muat ulang halaman.")
    await log(db, user, tujuan, "permintaan_penunjang", order_id, kunjungan.pasien_id,
              request.client.host if request.client else None)
    await db.commit()
    return kunjungan


@router.get("/{jenis}/{order_id}/hasil", response_class=HTMLResponse)
async def formulir_hasil(
    request: Request, jenis: Jenis, order_id: int,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    row = (await db.execute(
        permintaan_untuk_pelaksana(jenis, user).where(PermintaanPenunjang.id == order_id)
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Permintaan penunjang tidak ditemukan.")
    if row.PermintaanPenunjang.status != "diproses":
        raise HTTPException(409, "Hasil dapat diisi saat pemeriksaan diproses.")
    return templates.TemplateResponse(
        request=request, name="hasil_penunjang.html",
        context={"active_menu": jenis, "jenis": jenis, "order": row.PermintaanPenunjang, "pasien": row.Pasien},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/{jenis}/{order_id}/status", dependencies=[Depends(verify_csrf)])
async def ubah_status(
    request: Request, jenis: Jenis, order_id: int, status: Annotated[Literal["diproses", "selesai"], Form()],
    hasil: Annotated[str | None, Form(max_length=5000)] = None,
    user: User = Depends(pelaksana), db: AsyncSession = Depends(get_db),
):
    pastikan_pelaksana(user, jenis)
    isi = hasil.strip() if hasil else None
    if status == "selesai" and not isi:
        raise HTTPException(422, "Isi hasil pemeriksaan sebelum menerbitkan.")
    if status == "diproses" and isi:
        raise HTTPException(422, "Hasil hanya dapat diterbitkan saat pemeriksaan selesai.")
    asal = "menunggu" if status == "diproses" else "diproses"
    await transisi(request, db, user, order_id, asal, status, jenis, hasil=isi or None)
    return RedirectResponse(f"/penunjang/{jenis}", status_code=303)


@router.post("/{order_id}/batal", dependencies=[Depends(verify_csrf)])
async def batalkan(
    request: Request, order_id: int, user: User = Depends(peminta), db: AsyncSession = Depends(get_db),
):
    pasien_id, kunjungan_id = await transisi(request, db, user, order_id, "menunggu", "dibatalkan")
    return RedirectResponse(f"/pasien/{pasien_id}?kunjungan_id={kunjungan_id}#penunjang", status_code=303)
