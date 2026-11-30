from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Resep(Base):
    __tablename__ = "resep"
    __table_args__ = (
        CheckConstraint("jumlah > 0", name="ck_resep_jumlah"),
        CheckConstraint("status IN ('menunggu', 'disiapkan', 'diserahkan', 'dibatalkan')", name="ck_resep_status"),
        CheckConstraint("keputusan_telaah IN ('disetujui', 'ditahan')", name="ck_resep_keputusan_telaah"),
        UniqueConstraint("id_permintaan", name="uq_resep_id_permintaan"),
        Index("ix_resep_kunjungan", "kunjungan_id"),
        Index("ix_resep_antrean", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    id_permintaan: Mapped[UUID]
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"))
    penulis_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    obat: Mapped[str] = mapped_column(String(150))
    aturan_pakai: Mapped[str] = mapped_column(String(250))
    jumlah: Mapped[int]
    satuan: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12), server_default="menunggu")
    keputusan_telaah: Mapped[str | None] = mapped_column(String(12))
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TelaahResep(Base):
    __tablename__ = "telaah_resep"
    __table_args__ = (
        CheckConstraint("keputusan IN ('disetujui', 'ditahan')", name="ck_telaah_resep_keputusan"),
        Index("ix_telaah_resep_resep_id", "resep_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resep_id: Mapped[int] = mapped_column(ForeignKey("resep.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    keputusan: Mapped[str] = mapped_column(String(12))
    catatan: Mapped[str | None] = mapped_column(String(500))
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
