import enum
from datetime import datetime
from sqlalchemy import String, DateTime, Enum, func
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class Role(str, enum.Enum):
    ADMIN = "admin"
    REGISTRAR = "registrar"    # loket pendaftaran
    STUDENT = "student"        # mahasiswa / koas / residen
    TEACHER = "teacher"        # dosen / preseptor
    DOCTOR = "doctor"          # dokter pelayanan
    NURSE = "nurse"
    PHARMACIST = "pharmacist"
    LABORATORIUM = "laboratorium"
    RADIOLOGI = "radiologi"


PERAN_DOKTER = (Role.DOCTOR, Role.TEACHER)
PERAN_PENUNJANG = (Role.LABORATORIUM, Role.RADIOLOGI)


class User(Base):
    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))  # argon2id, never plaintext
    nama_lengkap: Mapped[str] = mapped_column(String(150))
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e]))
    nomor_induk: Mapped[str | None] = mapped_column(String(30))  # NIM / NIP / NIDN
    nomor_str: Mapped[str | None] = mapped_column(String(30))    # STR, teachers/clinicians
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
