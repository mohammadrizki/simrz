from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint, false, func, true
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
        ForeignKeyConstraint(
            ["jenis", "kode_pemeriksaan"], ["katalog_pemeriksaan.jenis", "katalog_pemeriksaan.kode"],
            name="fk_permintaan_penunjang_katalog",
        ),
        UniqueConstraint("id_permintaan", name="uq_penunjang_id_permintaan"),
        Index("ix_penunjang_kunjungan", "kunjungan_id"),
        Index("ix_penunjang_antrean", "jenis", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kunjungan_id: Mapped[int] = mapped_column(ForeignKey("kunjungan.id"))
    peminta_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    jenis: Mapped[str] = mapped_column(String(12))
    kode_pemeriksaan: Mapped[str | None] = mapped_column(String(40))
    pemeriksaan: Mapped[str] = mapped_column(String(150))
    id_permintaan: Mapped[UUID | None]
    keterangan: Mapped[str | None] = mapped_column(String(500))
    informasi_klinis: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(12), server_default="menunggu")
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    hasil: Mapped[str | None] = mapped_column(Text)
    hasil_oleh_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", name="fk_penunjang_hasil_oleh"))
    hasil_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    spesimen_status: Mapped[str | None] = mapped_column(String(12))
    riwayat_spesimen: Mapped[list | None] = mapped_column(JSON)
    spesimen_diterima_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tat_target_menit: Mapped[int | None]
    konfigurasi_komponen_lab: Mapped[dict | None] = mapped_column(JSON)
    hasil_terstruktur: Mapped[list | None] = mapped_column(JSON)
    kritis_terbuka: Mapped[bool | None]
    notifikasi_kritis: Mapped[dict | None] = mapped_column(JSON)


class AmendemenHasilPenunjang(Base):
    __tablename__ = "amendemen_hasil_penunjang"
    __table_args__ = (Index("ix_amendemen_hasil_penunjang_permintaan", "permintaan_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    permintaan_id: Mapped[int] = mapped_column(ForeignKey("permintaan_penunjang.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    hasil: Mapped[str] = mapped_column(Text)
    alasan: Mapped[str] = mapped_column(String(500))
    diterbitkan_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KatalogPemeriksaan(Base):
    __tablename__ = "katalog_pemeriksaan"
    __table_args__ = (
        CheckConstraint("jenis IN ('laboratorium', 'radiologi')", name="ck_katalog_pemeriksaan_jenis"),
    )

    jenis: Mapped[str] = mapped_column(String(12), primary_key=True)
    kode: Mapped[str] = mapped_column(String(40), primary_key=True)
    nama: Mapped[str] = mapped_column(String(150))
    identitas_komponen_lab: Mapped[bool] = mapped_column(server_default=false())
    aktif: Mapped[bool] = mapped_column(server_default=true())


class ParameterLaboratorium(Base):
    __tablename__ = "parameter_laboratorium"
    __table_args__ = (
        CheckConstraint("urutan BETWEEN 1 AND 99999", name="ck_parameter_laboratorium_urutan"),
        Index("ix_parameter_laboratorium_urutan", "urutan", "kode"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kode: Mapped[str] = mapped_column(String(40), unique=True)
    definisi: Mapped[dict] = mapped_column(JSON, nullable=False)
    urutan: Mapped[int]
    aktif: Mapped[bool] = mapped_column(server_default=true())


class PanelLaboratorium(Base):
    __tablename__ = "panel_laboratorium"
    __table_args__ = (
        UniqueConstraint("lokasi_id", "kode", name="uq_panel_lab_lokasi_kode"),
        ForeignKeyConstraint(["jenis", "kode"], ["katalog_pemeriksaan.jenis", "katalog_pemeriksaan.kode"]),
        CheckConstraint("jenis = 'laboratorium'", name="ck_panel_lab_jenis"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lokasi_id: Mapped[int] = mapped_column(ForeignKey("lokasi.id"))
    jenis: Mapped[str] = mapped_column(String(12), server_default="laboratorium")
    kode: Mapped[str] = mapped_column(String(40))
    parameter: Mapped[list] = mapped_column(JSON)
    pengaturan: Mapped[dict | None] = mapped_column(JSON)
    aktif: Mapped[bool] = mapped_column(server_default=true())


class TerminologiSpesimen(Base):
    __tablename__ = "terminologi_spesimen"

    sistem: Mapped[str] = mapped_column(String(32), primary_key=True)
    kode: Mapped[str] = mapped_column(String(24), primary_key=True)
    label: Mapped[str] = mapped_column(String(255))
    display: Mapped[str] = mapped_column(String(255))
    versi: Mapped[str] = mapped_column(String(80))


class SistemSampelLoinc(Base):
    __tablename__ = "sistem_sampel_loinc"

    pemeriksaan: Mapped[str] = mapped_column(String(24), primary_key=True)
    kode: Mapped[str] = mapped_column(String(24), primary_key=True)


class PemeriksaanLoinc(Base):
    __tablename__ = "pemeriksaan_loinc"

    kode: Mapped[str] = mapped_column(String(24), primary_key=True)
    nama: Mapped[str] = mapped_column(Text)
    pencarian: Mapped[str] = mapped_column(Text)
    panel: Mapped[bool]
    peringkat: Mapped[int | None]
