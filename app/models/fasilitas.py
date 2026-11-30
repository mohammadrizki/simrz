from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Organisasi(Base):
    __tablename__ = "organisasi"
    __table_args__ = (CheckConstraint("id = 1", name="ck_organisasi_tunggal"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    nama: Mapped[str] = mapped_column(String(100))


class Lokasi(Base):
    __tablename__ = "lokasi"
    __table_args__ = (UniqueConstraint("kode", name="uq_lokasi_kode"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organisasi_id: Mapped[int] = mapped_column(ForeignKey("organisasi.id"))
    kode: Mapped[str] = mapped_column(String(30))
    nama: Mapped[str] = mapped_column(String(100))


class UnitLayanan(Base):
    __tablename__ = "unit_layanan"
    __table_args__ = (
        UniqueConstraint("lokasi_id", "kode", name="uq_unit_layanan_lokasi_kode"),
        UniqueConstraint("id", "lokasi_id", name="uq_unit_layanan_id_lokasi"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lokasi_id: Mapped[int] = mapped_column(ForeignKey("lokasi.id"), index=True)
    kode: Mapped[str] = mapped_column(String(30))
    nama: Mapped[str] = mapped_column(String(100))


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
