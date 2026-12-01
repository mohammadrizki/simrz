"""Supervisor access settings and review of student work."""
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import (
    BAGIAN_TERSEDIA, BagianRekam, JenisKarya, KaryaMahasiswa, KaryaVersi, Komentar,
    Pasien, Penempatan, PenugasanPasien, Role, Rubrik, Stase, StatusKarya, User,
)
from app.models.academic import LABEL_BAGIAN
from app.services import akses, workflow
from app.services.progres_pendidikan import dalam_periode, progres_stase
from app.services.telaah_karya import baca_penilaian
from app.services.workflow import WorkflowError, tugaskan_pasien
from app.templating import templates

router = APIRouter(prefix="/pembimbing")
pembimbing = require_user(Role.TEACHER, Role.ADMIN)
penelaah = require_user(Role.TEACHER)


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


STATUS_TELAAH = {
    "submitted": "Menunggu telaah", "revision_requested": "Perlu revisi", "graded": "Dinilai",
}


def karya_bimbingan(user: User):
    return (
        KaryaMahasiswa.jenis == JenisKarya.SOAP,
        KaryaMahasiswa.penempatan_id.in_(
            select(Penempatan.id).where(Penempatan.pembimbing_id == user.id),
        ),
    )


@router.get("/dasbor", response_class=HTMLResponse)
async def dasbor_pendidikan(
    request: Request, periode: Literal["aktif", "semua"] = "aktif",
    user: User = Depends(pembimbing), db: AsyncSession = Depends(get_db),
):
    hari = date.today()
    rows = await progres_stase(db, user, periode == "aktif", hari)
    return templates.TemplateResponse(
        request=request, name="dasbor_pendidikan.html",
        context={"active_menu": "dasbor_pendidikan", "rows": rows, "periode": periode, "hari": hari,
                 "boleh_telaah": user.role == Role.TEACHER},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/telaah", response_class=HTMLResponse)
async def antrean_telaah(
    request: Request, status: Literal["submitted", "revision_requested", "graded"] = "submitted",
    sebelum: Annotated[int | None, Query(gt=0)] = None,
    stase_id: Annotated[int | None, Query(gt=0)] = None, aktif: bool = False,
    user: User = Depends(penelaah), db: AsyncSession = Depends(get_db),
):
    query = (
        select(KaryaMahasiswa, KaryaVersi, User.nama_lengkap, Pasien, Stase.nama)
        .join(KaryaVersi, (KaryaVersi.karya_id == KaryaMahasiswa.id) & (KaryaVersi.versi == KaryaMahasiswa.versi))
        .join(User, User.id == KaryaMahasiswa.penulis_id)
        .join(Pasien, Pasien.id == KaryaMahasiswa.pasien_id)
        .join(Penempatan, Penempatan.id == KaryaMahasiswa.penempatan_id)
        .join(Stase, Stase.id == Penempatan.stase_id)
        .where(*karya_bimbingan(user), KaryaMahasiswa.status == status)
    )
    if stase_id is not None:
        query = query.where(Penempatan.stase_id == stase_id)
    if aktif:
        query = query.where(*dalam_periode(Penempatan, date.today()))
    if sebelum is not None:
        query = query.where(KaryaMahasiswa.id < sebelum)
    rows = (await db.execute(query.order_by(KaryaMahasiswa.id.desc()).limit(51))).all()
    return templates.TemplateResponse(
        request=request, name="pembimbing_antrean_telaah.html",
        context={"active_menu": "telaah", "rows": rows[:50], "status": status, "label": STATUS_TELAAH,
                 "stase_id": stase_id, "aktif": aktif,
                 "berikut": rows[49].KaryaMahasiswa.id if len(rows) > 50 else None},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/telaah/{karya_id}", response_class=HTMLResponse)
async def buka_telaah(
    request: Request, karya_id: int, rubrik_id: Annotated[int | None, Query(gt=0)] = None,
    user: User = Depends(penelaah), db: AsyncSession = Depends(get_db),
):
    row = (await db.execute(
        select(KaryaMahasiswa, KaryaVersi, User.nama_lengkap, Pasien)
        .join(KaryaVersi, (KaryaVersi.karya_id == KaryaMahasiswa.id) & (KaryaVersi.versi == KaryaMahasiswa.versi))
        .join(User, User.id == KaryaMahasiswa.penulis_id)
        .join(Pasien, Pasien.id == KaryaMahasiswa.pasien_id)
        .where(*karya_bimbingan(user), KaryaMahasiswa.id == karya_id,
               KaryaMahasiswa.status.in_(tuple(STATUS_TELAAH)))
    )).one_or_none()
    if row is None:
        raise HTTPException(404, "Karya terkirim tidak ditemukan.")
    karya, versi, nama, pasien = row
    rubrik = []
    terpilih = None
    if karya.status == StatusKarya.SUBMITTED:
        rubrik = (await db.scalars(
            select(Rubrik).where(Rubrik.aktif.is_(True), Rubrik.jenis == karya.jenis)
            .options(selectinload(Rubrik.kriteria)).order_by(Rubrik.nama, Rubrik.id)
        )).all()
        rubrik = [item for item in rubrik if item.kriteria]
        terpilih = next((item for item in rubrik if item.id == rubrik_id), None) if rubrik_id else next(iter(rubrik), None)
        if rubrik_id and terpilih is None:
            raise HTTPException(404, "Rubrik aktif tidak ditemukan.")
    riwayat = (await db.scalars(
        select(KaryaVersi).where(KaryaVersi.karya_id == karya.id, KaryaVersi.versi < versi.versi)
        .order_by(KaryaVersi.versi.desc())
    )).all()
    komentar = (await db.scalars(select(Komentar).where(
        Komentar.karya_id == karya.id, Komentar.versi <= versi.versi,
    ).order_by(Komentar.versi.desc(), Komentar.id))).all()
    penilaian, rincian = await baca_penilaian(db, karya.id, versi.versi)
    await workflow.log(db, user, "view", "karya_versi", versi.id, karya.pasien_id,
                       request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="pembimbing_telaah.html",
        context={"active_menu": "telaah", "karya": karya, "versi": versi, "nama": nama, "pasien": pasien,
                 "rubrik": rubrik, "terpilih": terpilih, "komentar": komentar, "riwayat": riwayat, "penilaian": penilaian,
                 "rincian_nilai": rincian, "status": STATUS_TELAAH[karya.status.value]},
        headers={"Cache-Control": "no-store"},
    )


async def kunci_telaah(db: AsyncSession, karya_id: int, versi: int, user: User):
    kriteria = (*karya_bimbingan(user), KaryaMahasiswa.id == karya_id)
    karya = await db.scalar(
        update(KaryaMahasiswa).where(*kriteria, KaryaMahasiswa.versi == versi,
                                     KaryaMahasiswa.status == StatusKarya.SUBMITTED)
        .values(versi=KaryaMahasiswa.versi).returning(KaryaMahasiswa)
    )
    if karya is None:
        if await db.scalar(select(KaryaMahasiswa.id).where(*kriteria)) is None:
            raise HTTPException(404, "Karya terkirim tidak ditemukan.")
        raise HTTPException(409, "Status atau versi karya sudah berubah. Muat ulang halaman.")
    if not await db.scalar(select(KaryaVersi.id).where(KaryaVersi.karya_id == karya.id, KaryaVersi.versi == versi)):
        raise HTTPException(409, "Versi yang dikirim tidak ditemukan.")
    return karya


@router.post("/telaah/{karya_id}/revisi", dependencies=[Depends(verify_csrf)])
async def kirim_revisi(
    karya_id: int, versi: Annotated[int, Form(gt=0)],
    bagian: Annotated[Literal["", "S", "O", "A", "P"], Form()] = "",
    kutipan: Annotated[str, Form(max_length=500)] = "",
    komentar: Annotated[str, Form(max_length=2000)] = "",
    user: User = Depends(penelaah), db: AsyncSession = Depends(get_db),
):
    if not komentar.strip():
        raise HTTPException(422, "Isi catatan revisi untuk mahasiswa.")
    karya = await kunci_telaah(db, karya_id, versi, user)
    await workflow.request_revision(db, karya, user, [{
        "bagian": bagian or None, "kutipan": kutipan.strip() or None, "isi": komentar.strip(),
    }])
    await db.commit()
    return RedirectResponse(f"/pembimbing/telaah/{karya_id}", status_code=303)


@router.post("/telaah/{karya_id}/nilai", dependencies=[Depends(verify_csrf)])
async def simpan_nilai(
    request: Request, karya_id: int, versi: Annotated[int, Form(gt=0)], rubrik_id: Annotated[int, Form(gt=0)],
    umpan_balik: Annotated[str, Form(max_length=2000)] = "",
    user: User = Depends(penelaah), db: AsyncSession = Depends(get_db),
):
    karya = await kunci_telaah(db, karya_id, versi, user)
    rubrik = await db.scalar(
        select(Rubrik).where(Rubrik.id == rubrik_id, Rubrik.aktif.is_(True), Rubrik.jenis == karya.jenis)
        .options(selectinload(Rubrik.kriteria)).with_for_update(read=True, of=Rubrik)
    )
    if rubrik is None or not rubrik.kriteria:
        raise HTTPException(422, "Pilih rubrik aktif dengan kriteria yang sesuai.")
    form = await request.form()
    skor = {}
    komentar = {}
    for kriteria in rubrik.kriteria:
        try:
            nilai = int(form.get(f"skor_{kriteria.id}", ""))
        except (ValueError, TypeError):
            raise HTTPException(422, f"Isi skor untuk {kriteria.nama}.") from None
        if not 0 <= nilai <= kriteria.skor_maks:
            raise HTTPException(422, f"Skor {kriteria.nama} harus antara 0 dan {kriteria.skor_maks}.")
        catatan = form.get(f"komentar_{kriteria.id}", "")
        if not isinstance(catatan, str) or len(catatan) > 1000:
            raise HTTPException(422, "Komentar per kriteria maksimal 1.000 karakter.")
        skor[kriteria.id] = nilai
        if catatan.strip():
            komentar[kriteria.id] = catatan.strip()
    feedback = None
    if umpan_balik.strip():
        feedback = {"type": "doc", "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": baris.strip()}]}
            for baris in umpan_balik.splitlines() if baris.strip()
        ]}
    try:
        await workflow.grade(db, karya, user, rubrik, skor, komentar, feedback)
    except WorkflowError as error:
        raise HTTPException(422, error.pesan) from None
    await db.commit()
    return RedirectResponse(f"/pembimbing/telaah/{karya_id}", status_code=303)
