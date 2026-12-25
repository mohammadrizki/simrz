from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Organisasi(Base):
    __tablename__ = "organisasi"
    __table_args__ = (
        CheckConstraint("skala_triase IN (3, 5)", name="ck_organisasi_skala_triase"),
        CheckConstraint("id = 1", name="ck_organisasi_tunggal"),
        CheckConstraint("profil IN ('umum', 'praktik_mandiri', 'klinik')", name="ck_organisasi_profil"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    nama: Mapped[str] = mapped_column(String(100))
    profil: Mapped[str] = mapped_column(String(20), server_default="umum")

    skala_triase: Mapped[int] = mapped_column(server_default="3")
    sop_triase: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class Lokasi(Base):
    __tablename__ = "lokasi"
    __table_args__ = (UniqueConstraint("kode", name="uq_lokasi_kode"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organisasi_id: Mapped[int] = mapped_column(ForeignKey("organisasi.id"))
    kode: Mapped[str] = mapped_column(String(30))
    nama: Mapped[str] = mapped_column(String(100))
    aktif_laboratorium: Mapped[bool | None]
    tat_laboratorium_menit: Mapped[int | None]
    panel_laboratorium: Mapped[dict | None] = mapped_column(JSON)
    aktif_radiologi: Mapped[bool | None]
    aktif_farmasi: Mapped[bool | None]


class UnitLayanan(Base):
    __tablename__ = "unit_layanan"
    __table_args__ = (
        UniqueConstraint("lokasi_id", "kode", name="uq_unit_layanan_lokasi_kode"),
        UniqueConstraint("id", "lokasi_id", name="uq_unit_layanan_id_lokasi"),
        CheckConstraint("jenis IN ('rawat_jalan', 'rawat_inap', 'igd')", name="ck_unit_layanan_jenis"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lokasi_id: Mapped[int] = mapped_column(ForeignKey("lokasi.id"), index=True)
    kode: Mapped[str] = mapped_column(String(30))
    nama: Mapped[str] = mapped_column(String(100))
    jenis: Mapped[str] = mapped_column(String(20), server_default="rawat_jalan")


class Penjamin(Base):
    __tablename__ = "penjamin"
    __table_args__ = (UniqueConstraint("kode", name="uq_penjamin_kode"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kode: Mapped[str] = mapped_column(String(30))
    nama: Mapped[str] = mapped_column(String(100))


class PenempatanDokter(Base):
    __tablename__ = "penempatan_dokter"
    __table_args__ = (
        UniqueConstraint("unit_layanan_id", "dokter_id", name="uq_penempatan_dokter_unit_dokter"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    unit_layanan_id: Mapped[int] = mapped_column(ForeignKey("unit_layanan.id"))
    dokter_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    aktif: Mapped[bool] = mapped_column(default=True)


class AksesUnitPetugas(Base):
    __tablename__ = "akses_unit_petugas"

    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), primary_key=True)
    unit_layanan_id: Mapped[int] = mapped_column(ForeignKey("unit_layanan.id"), primary_key=True)
