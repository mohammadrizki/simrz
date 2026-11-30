from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    beranda, catat_gagal, current_user_optional, mulai_sesi, require_user, reset_gagal,
    terkunci, verify_csrf, verify_password,
)
from app.database import get_db
from app.models.auth import User
from app.services.workflow import log
from app.templating import templates

router = APIRouter()
GALAT = "Username atau password salah."


def _ip(request: Request) -> str:
    return request.client.host if request.client else "-"


@router.get("/login", response_class=HTMLResponse)
async def halaman_login(request: Request, db: AsyncSession = Depends(get_db)):
    user = await current_user_optional(request, db)
    if user:
        return RedirectResponse(beranda(user), status_code=303)
    return templates.TemplateResponse(request=request, name="login.html", context={"galat": None})


@router.post("/login", response_class=HTMLResponse)
async def proses_login(
    request: Request, username: str = Form(...), password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    ip = _ip(request)
    if terkunci(username, ip):
        return templates.TemplateResponse(
            request=request, name="login.html", status_code=429,
            context={"galat": "Terlalu banyak percobaan. Coba lagi dalam beberapa menit."})
    user = (await db.execute(select(User).where(User.username == username.strip()))).scalar_one_or_none()
    ok = verify_password(user.password_hash if user else None, password) and bool(user and user.is_active)
    if not ok:
        catat_gagal(username, ip)
        if user:
            await log(db, user, "login_failed", "user", user.id, None, ip)
            await db.commit()
        return templates.TemplateResponse(request=request, name="login.html", status_code=400,
                                          context={"galat": GALAT})
    reset_gagal(username, ip)
    mulai_sesi(request, user)
    await log(db, user, "login", "user", user.id, None, ip)
    await db.commit()
    return RedirectResponse(beranda(user), status_code=303)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
async def logout(request: Request, user: User = Depends(require_user()), db: AsyncSession = Depends(get_db)):
    await log(db, user, "logout", "user", user.id, None, _ip(request))
    await db.commit()
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
