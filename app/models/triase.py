from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Triase(Base):
    __tablename__ = "triase"
    __table_args__ = (
        CheckConstraint("prioritas IN ('merah', 'oranye', 'kuning', 'hijau', 'biru', 'putih', 'hitam')", name="ck_triase_prioritas"),
        Index("ix_triase_kunjungan_id_id", "kunjungan_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    prioritas: Mapped[str] = mapped_column(String(6))
    catatan: Mapped[str] = mapped_column(String(250))
    dicatat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    mulai_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    asesmen: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    saran_prioritas: Mapped[str | None] = mapped_column(String(6))
    alasan_override: Mapped[str | None] = mapped_column(String(250))
