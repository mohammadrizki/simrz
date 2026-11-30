from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TinjauanDuplikat(Base):
    __tablename__ = "tinjauan_duplikat"
    __table_args__ = (
        UniqueConstraint("sementara_id", "kandidat_id", name="uq_tinjauan_duplikat_pasangan"),
        CheckConstraint("sementara_id <> kandidat_id", name="ck_tinjauan_duplikat_pasangan"),
        CheckConstraint("status IN ('menunggu', 'orang_sama', 'orang_berbeda')", name="ck_tinjauan_duplikat_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sementara_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"))
    kandidat_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"))
    diajukan_oleh_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    diajukan_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(20), default="menunggu")
    ditinjau_oleh_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    ditinjau_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    alasan: Mapped[str | None] = mapped_column(String(250))


class TautanIdentitas(Base):
    __tablename__ = "tautan_identitas"

    sementara_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), primary_key=True)
    tinjauan_id: Mapped[int] = mapped_column(ForeignKey("tinjauan_duplikat.id"))
    aktif: Mapped[bool]
