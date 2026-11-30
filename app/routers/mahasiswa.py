"""Student screens. Everything here is read-only access to the real chart."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_user
from app.database import get_db
from app.models import BAGIAN_TERSEDIA, BagianRekam, Pasien, Role, User
from app.models.academic import LABEL_BAGIAN
from app.services import akses, workflow
from app.services.workflow import WorkflowError
from app.templating import templates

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
