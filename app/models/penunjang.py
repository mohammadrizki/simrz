from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PermintaanPenunjang(Base):
    __tablename__ = "permintaan_penunjang"
    __table_args__ = (
        CheckConstraint("jenis IN ('laboratorium', 'radiologi')", name="ck_penunjang_jenis"),
        CheckConstraint("status IN ('menunggu', 'diproses', 'selesai', 'dibatalkan')", name="ck_penunjang_status"),
        CheckConstraint(
            "(hasil IS NULL AND hasil_oleh_id IS NULL AND hasil_at IS NULL) OR "
            "(status = 'selesai' AND hasil IS NOT NULL AND hasil_oleh_id IS NOT NULL AND hasil_at IS NOT NULL)",
            name="ck_penunjang_hasil",
        ),
        Index("ix_penunjang_kunjungan", "kunjungan_id"),
        Index("ix_penunjang_antrean", "jenis", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"))
    peminta_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    jenis: Mapped[str] = mapped_column(String(12))
    pemeriksaan: Mapped[str] = mapped_column(String(150))
    status: Mapped[str] = mapped_column(String(12), server_default="menunggu")
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    hasil: Mapped[str | None] = mapped_column(Text)
    hasil_oleh_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", name="fk_penunjang_hasil_oleh"))
    hasil_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
