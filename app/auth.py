"""Session login, role checks, CSRF and login throttling."""
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Organisasi
from app.models.auth import PERAN_PENUNJANG, Role, User

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash("timing-equaliser")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Always does one hash verification, so unknown usernames cost the same time."""
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


# ---- login throttle (in-memory: per process; use Redis/DB if you run several workers)
_MAX_GAGAL, _JENDELA = 5, 300
_gagal: dict[str, list[float]] = {}


def _kunci(username: str, ip: str) -> str:
    return f"{username.strip().lower()}|{ip}"


def terkunci(username: str, ip: str) -> bool:
    now = time.time()
    hits = [t for t in _gagal.get(_kunci(username, ip), []) if now - t < _JENDELA]
    _gagal[_kunci(username, ip)] = hits
    return len(hits) >= _MAX_GAGAL


def catat_gagal(username: str, ip: str) -> None:
    _gagal.setdefault(_kunci(username, ip), []).append(time.time())


def reset_gagal(username: str, ip: str) -> None:
    _gagal.pop(_kunci(username, ip), None)


# ---- session user
async def current_user_optional(request: Request, db: AsyncSession) -> User | None:
    uid = request.session.get("user_id")
    if not uid:
        return None
    hasil = (await db.execute(
        select(User, Organisasi.nama).outerjoin(Organisasi, Organisasi.id == 1)
        .where(User.id == uid, User.is_active.is_(True))
    )).one_or_none()
    if hasil is None:
        return None
    user, nama_fasilitas = hasil
    request.state.nama_fasilitas = nama_fasilitas
    return user


def require_user(*roles: Role):
    """Dependency: logged-in user, optionally restricted to roles."""
    async def dep(request: Request, db: AsyncSession = Depends(get_db)) -> User:
        user = await current_user_optional(request, db)
        if user is None:
            request.session.clear()
            if request.headers.get("HX-Request"):
                raise HTTPException(401, "Sesi berakhir", headers={"HX-Redirect": "/login"})
            raise HTTPException(303, "Login diperlukan", headers={"Location": "/login"})
        if roles and user.role not in roles:
            raise HTTPException(403, "Peran Anda tidak memiliki akses ke halaman ini.")
        request.state.user = user
        return user
    return dep


def mulai_sesi(request: Request, user: User) -> None:
    request.session.clear()                       # new session on login (prevents fixation)
    request.session["user_id"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(32)


async def verify_csrf(request: Request) -> None:
    """Accepts the token from the X-CSRF-Token header (HTMX) or a csrf_token form field."""
    sent = request.headers.get("X-CSRF-Token")
    if sent is None:
        sent = (await request.form()).get("csrf_token")
    expected = request.session.get("csrf")
    if not expected or not sent or not secrets.compare_digest(str(sent), expected):
        raise HTTPException(403, "CSRF token tidak valid.")


def beranda(user: User) -> str:
    if user.role == Role.STUDENT:
        return "/mahasiswa"
    if user.role == Role.REGISTRAR:
        return "/rawat-jalan"
    if user.role == Role.PHARMACIST:
        return "/farmasi"
    if user.role == Role.LABORATORIUM:
        return "/rawat-jalan?tampilan=laboratorium"
    if user.role in PERAN_PENUNJANG:
        return f"/penunjang/{user.role.value}"
    return "/"
