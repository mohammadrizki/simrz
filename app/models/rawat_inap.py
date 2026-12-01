from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TempatTidur(Base):
    __tablename__ = "tempat_tidur"
    __table_args__ = (UniqueConstraint("unit_id", "kode", name="uq_tempat_tidur_unit_kode"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("unit_layanan.id"))
    kode: Mapped[str] = mapped_column(String(30))


class AdmisiRawatInap(Base):
    __tablename__ = "admisi_rawat_inap"
    __table_args__ = (
        ForeignKeyConstraint(
            ["kunjungan_id", "pasien_id"], ["kunjungan.id", "kunjungan.pasien_id"],
            name="fk_admisi_kunjungan_pasien",
        ),
        ForeignKeyConstraint(
            ["kunjungan_asal_id", "pasien_id"], ["kunjungan.id", "kunjungan.pasien_id"],
            name="fk_admisi_kunjungan_asal_pasien",
        ),
        UniqueConstraint("kunjungan_asal_id", name="uq_admisi_kunjungan_asal"),
        Index("uq_admisi_bed_aktif", "tempat_tidur_id", unique=True,
              postgresql_where=text("selesai_at IS NULL"), sqlite_where=text("selesai_at IS NULL")),
        Index("uq_admisi_pasien_aktif", "pasien_id", unique=True,
              postgresql_where=text("selesai_at IS NULL"), sqlite_where=text("selesai_at IS NULL")),
        Index("ix_admisi_pasien", "pasien_id", "kunjungan_id"),
    )

    kunjungan_id: Mapped[int] = mapped_column(primary_key=True)
    pasien_id: Mapped[int]
    kunjungan_asal_id: Mapped[int | None]
    alasan_admisi: Mapped[str | None] = mapped_column(String(250))
    tempat_tidur_id: Mapped[int] = mapped_column(ForeignKey("tempat_tidur.id"))
    selesai_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PerpindahanRawatInap(Base):
    __tablename__ = "perpindahan_rawat_inap"
    __table_args__ = (
        CheckConstraint("dari_tempat_tidur_id <> ke_tempat_tidur_id", name="ck_perpindahan_bed_berbeda"),
        Index("ix_perpindahan_rawat_inap_kunjungan", "kunjungan_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("admisi_rawat_inap.kunjungan_id"))
    dari_tempat_tidur_id: Mapped[int] = mapped_column(ForeignKey("tempat_tidur.id"))
    ke_tempat_tidur_id: Mapped[int] = mapped_column(ForeignKey("tempat_tidur.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    alasan: Mapped[str] = mapped_column(String(250))
    dipindah_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
