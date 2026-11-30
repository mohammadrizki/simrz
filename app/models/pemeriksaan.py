from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Index, Numeric, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TandaVital(Base):
    __tablename__ = "tanda_vital"
    __table_args__ = (
        UniqueConstraint("id", "kunjungan_id", name="uq_tanda_vital_id_kunjungan"),
        UniqueConstraint("mengoreksi_id", name="uq_tanda_vital_mengoreksi"),
        ForeignKeyConstraint(
            ["mengoreksi_id", "kunjungan_id"], ["tanda_vital.id", "tanda_vital.kunjungan_id"],
            name="fk_tanda_vital_koreksi_kunjungan",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"), index=True)
    dicatat_oleh_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    dicatat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    digantikan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mengoreksi_id: Mapped[int | None]
    alasan_koreksi: Mapped[str | None] = mapped_column(String(250))
    sistolik: Mapped[int | None]
    diastolik: Mapped[int | None]
    nadi: Mapped[int | None]
    respirasi: Mapped[int | None]
    suhu: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    saturasi: Mapped[int | None]
    berat: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))


class Diagnosis(Base):
    __tablename__ = "diagnosis"
    __table_args__ = (
        UniqueConstraint("id", "kunjungan_id", name="uq_diagnosis_id_kunjungan"),
        UniqueConstraint("mengoreksi_id", name="uq_diagnosis_mengoreksi"),
        ForeignKeyConstraint(
            ["mengoreksi_id", "kunjungan_id"], ["diagnosis.id", "diagnosis.kunjungan_id"],
            name="fk_diagnosis_koreksi_kunjungan",
        ),
        Index(
            "uq_diagnosis_utama_kunjungan", "kunjungan_id", unique=True,
            sqlite_where=text("utama IS TRUE AND digantikan_at IS NULL"),
            postgresql_where=text("utama IS TRUE AND digantikan_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"), index=True)
    dicatat_oleh_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    dicatat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    digantikan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mengoreksi_id: Mapped[int | None]
    alasan_koreksi: Mapped[str | None] = mapped_column(String(250))
    versi_icd: Mapped[str] = mapped_column(String(2))
    kode_icd: Mapped[str] = mapped_column(String(15))
    keterangan: Mapped[str] = mapped_column(String(150))
    utama: Mapped[bool] = mapped_column(Boolean, default=False)
