"""Student practice records and supervisor-controlled reads of the real chart."""
import json
import re
from datetime import date
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user, verify_csrf
from app.database import get_db
from app.models import (
    BAGIAN_TERSEDIA, BagianRekam, JenisKarya, KaryaMahasiswa, KaryaVersi, Komentar,
    Pasien, Penempatan, PenugasanPasien, Role, Stase, User,
)
from app.models.academic import LABEL_BAGIAN
from app.services import akses, workflow
from app.services.telaah_karya import baca_penilaian
from app.services.workflow import WorkflowError
from app.templating import templates
from app.utils.tiptap_renderer import render_tiptap_node

router = APIRouter(prefix="/mahasiswa")
mahasiswa = require_user(Role.STUDENT)


@router.get("", response_class=HTMLResponse)
async def beranda_mahasiswa(request: Request, user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db)):
    ids = await workflow.pasien_boleh_diakses(db, user)
    pasien = (await db.execute(select(Pasien).where(Pasien.id.in_(ids)).order_by(Pasien.nama_lengkap))).scalars().all() if ids else []
    rows = [dict(p=p, chart=bool(BAGIAN_TERSEDIA & await akses.bagian_diizinkan(db, user, p.id))) for p in pasien]
    return templates.TemplateResponse(request=request, name="mahasiswa_beranda.html",
                                      context={"active_menu": "mahasiswa", "rows": rows})


@router.get("/pasien/{pasien_id}/chart", response_class=HTMLResponse)
async def chart_asli(
    request: Request, pasien_id: int, bagian: BagianRekam | None = None,
    user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db),
):
    ip = request.client.host if request.client else None
    headers = {"Cache-Control": "no-store"}
    try:
        terpilih, tersedia, catatan = await akses.baca_chart_mahasiswa(db, user, pasien_id, bagian, ip)
    except WorkflowError as error:
        return templates.TemplateResponse(
            request=request, name="mahasiswa_chart.html", status_code=403, headers=headers,
            context={"active_menu": "mahasiswa", "galat": error.pesan},
        )
    pasien = await db.get(Pasien, pasien_id)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="mahasiswa_chart.html", headers=headers,
        context={"active_menu": "mahasiswa", "pasien": pasien, "catatan": catatan,
                 "bagian": terpilih, "bagian_tersedia": tersedia, "label": LABEL_BAGIAN},
    )


SOAP_LATIHAN = {
    "type": "doc",
    "content": [{"type": "paragraph", "content": [{"type": "text", "text": label}]} for label in
                ("S (Subjektif):", "O (Objektif):", "A (Asesmen):", "P (Rencana):")],
}
STATUS_KARYA = {
    "draft": "Draf", "submitted": "Terkirim", "revision_requested": "Perlu revisi", "graded": "Dinilai",
}


def penugasan_aktif(user: User, pasien_id: int):
    hari = date.today()
    return (
        select(Penempatan, Stase.nama)
        .join(Stase, Stase.id == Penempatan.stase_id)
        .join(PenugasanPasien, PenugasanPasien.penempatan_id == Penempatan.id)
        .where(
            Penempatan.mahasiswa_id == user.id, PenugasanPasien.pasien_id == pasien_id,
            Penempatan.mulai <= hari, or_(Penempatan.selesai.is_(None), Penempatan.selesai >= hari),
            PenugasanPasien.mulai <= hari, or_(PenugasanPasien.selesai.is_(None), PenugasanPasien.selesai >= hari),
        )
    )


async def tolak_karya(
    db: AsyncSession, request: Request, user: User, pasien_id: int, karya_id: int | None = None,
):
    pasien = await db.get(Pasien, pasien_id)
    await workflow.log(db, user, "denied", "karya_mahasiswa", karya_id, pasien.id if pasien else None,
                       request.client.host if request.client else None)
    await db.commit()
    raise HTTPException(403, "Karya hanya dapat diakses pada penugasan aktif Anda.")


@router.get("/pasien/{pasien_id}/karya", response_class=HTMLResponse)
async def daftar_karya(
    request: Request, pasien_id: int, user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db),
):
    penempatan = (await db.execute(penugasan_aktif(user, pasien_id).order_by(Penempatan.id))).all()
    if not penempatan:
        await tolak_karya(db, request, user, pasien_id)
    pasien = await db.get(Pasien, pasien_id)
    karya = (await db.scalars(
        select(KaryaMahasiswa)
        .where(KaryaMahasiswa.pasien_id == pasien_id, KaryaMahasiswa.penulis_id == user.id,
               KaryaMahasiswa.jenis == JenisKarya.SOAP,
               KaryaMahasiswa.penempatan_id.in_([item.id for item, _ in penempatan]))
        .order_by(KaryaMahasiswa.id.desc())
    )).all()
    await workflow.log(db, user, "view", "karya_mahasiswa", pasien_id=pasien_id,
                       ip=request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="mahasiswa_daftar_karya.html",
        context={"active_menu": "mahasiswa", "pasien": pasien, "penempatan": penempatan,
                 "karya": karya, "status_karya": STATUS_KARYA},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/pasien/{pasien_id}/karya", dependencies=[Depends(verify_csrf)])
async def mulai_karya(
    request: Request, pasien_id: int, penempatan_id: Annotated[int, Form(gt=0)],
    user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db),
):
    # Prevent two clicks from creating two drafts for the same placement and patient.
    kunci = await db.scalar(
        update(Penempatan).where(Penempatan.id == penempatan_id, Penempatan.mahasiswa_id == user.id)
        .values(mulai=Penempatan.mulai).returning(Penempatan.id)
    )
    penempatan = await db.scalar(penugasan_aktif(user, pasien_id).where(Penempatan.id == kunci)) if kunci else None
    if penempatan is None:
        await tolak_karya(db, request, user, pasien_id)
    karya = await db.scalar(
        select(KaryaMahasiswa)
        .where(KaryaMahasiswa.pasien_id == pasien_id, KaryaMahasiswa.penulis_id == user.id,
               KaryaMahasiswa.penempatan_id == penempatan_id, KaryaMahasiswa.jenis == JenisKarya.SOAP)
        .order_by(KaryaMahasiswa.id.desc()).limit(1)
    )
    if karya is None:
        karya = await workflow.buat_karya(db, user, pasien_id, penempatan, konten=SOAP_LATIHAN)
    await db.commit()
    return RedirectResponse(f"/mahasiswa/pasien/{pasien_id}/karya/{karya.id}", status_code=303)


def revisi_karya(karya: KaryaMahasiswa) -> str:
    data = [karya.status.value, karya.versi, karya.konten_tiptap]
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@router.get("/pasien/{pasien_id}/karya/{karya_id}", response_class=HTMLResponse)
async def buka_karya(
    request: Request, pasien_id: int, karya_id: int,
    user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db),
):
    karya = await db.scalar(select(KaryaMahasiswa).where(
        KaryaMahasiswa.id == karya_id, KaryaMahasiswa.pasien_id == pasien_id,
        KaryaMahasiswa.penulis_id == user.id, KaryaMahasiswa.jenis == JenisKarya.SOAP,
    ))
    if karya is None or not await db.scalar(penugasan_aktif(user, pasien_id).where(Penempatan.id == karya.penempatan_id)):
        await tolak_karya(db, request, user, pasien_id, karya_id)
    pasien = await db.get(Pasien, pasien_id)
    versi = (await db.scalars(select(KaryaVersi).where(KaryaVersi.karya_id == karya_id)
                              .order_by(KaryaVersi.versi.desc()))).all()
    komentar = (await db.execute(
        select(Komentar, User.nama_lengkap).join(User, User.id == Komentar.penulis_id)
        .where(Komentar.karya_id == karya_id).order_by(Komentar.versi.desc(), Komentar.id),
    )).all()
    penilaian, rincian_nilai = await baca_penilaian(db, karya.id, karya.versi)
    await workflow.log(db, user, "view", "karya_mahasiswa", karya.id, pasien_id,
                       request.client.host if request.client else None)
    await db.commit()
    return templates.TemplateResponse(
        request=request, name="mahasiswa_karya.html",
        context={"active_menu": "mahasiswa", "pasien": pasien, "karya": karya, "versi": versi, "komentar": komentar,
                 "status": STATUS_KARYA[karya.status.value], "boleh_edit": workflow.can_edit(karya, user),
                 "revisi": revisi_karya(karya), "penilaian": penilaian, "rincian_nilai": rincian_nilai},
        headers={"Cache-Control": "no-store"},
    )


def isi_latihan(node) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("type") == "text":
        return bool(re.sub(r"^\s*[SOAP]\s*(?:\([^)]*\)\s*)?:", "", node.get("text", ""), count=1).strip())
    return any(isi_latihan(child) for child in node.get("content", []))


@router.post("/pasien/{pasien_id}/karya/{karya_id}", dependencies=[Depends(verify_csrf)])
async def simpan_karya(
    request: Request, pasien_id: int, karya_id: int,
    aksi: Annotated[Literal["simpan", "kirim"], Form()],
    konten: Annotated[str, Form(max_length=100_000)],
    revisi: Annotated[str, Form(pattern=r"^[0-9a-f]{64}$")],
    user: User = Depends(mahasiswa), db: AsyncSession = Depends(get_db),
):
    karya = await db.scalar(
        update(KaryaMahasiswa).where(
            KaryaMahasiswa.id == karya_id, KaryaMahasiswa.pasien_id == pasien_id,
            KaryaMahasiswa.penulis_id == user.id, KaryaMahasiswa.jenis == JenisKarya.SOAP,
        ).values(versi=KaryaMahasiswa.versi).returning(KaryaMahasiswa)
    )
    if karya is None or not await db.scalar(penugasan_aktif(user, pasien_id).where(Penempatan.id == karya.penempatan_id)):
        await tolak_karya(db, request, user, pasien_id, karya_id)
    if not workflow.can_edit(karya, user) or revisi != revisi_karya(karya):
        raise HTTPException(409, "Status atau isi latihan telah berubah. Buka versi terbaru sebelum melanjutkan.")
    try:
        isi = json.loads(konten)
        if not isinstance(isi, dict) or isi.get("type") != "doc":
            raise ValueError
        render_tiptap_node(isi)
        ada_isi = isi_latihan(isi)
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        raise HTTPException(422, "Isi SOAP latihan tidak valid.") from None
    if aksi == "kirim" and not ada_isi:
        raise HTTPException(422, "Isi catatan latihan sebelum mengirim.")
    karya.konten_tiptap = isi
    if aksi == "kirim":
        await workflow.submit(db, karya, user)
    else:
        await workflow.log(db, user, "update", "karya_mahasiswa", karya.id, pasien_id,
                           request.client.host if request.client else None)
    await db.commit()
    return RedirectResponse(f"/mahasiswa/pasien/{pasien_id}/karya/{karya_id}", status_code=303)
