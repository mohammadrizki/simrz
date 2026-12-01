from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class StokObat(Base):
    __tablename__ = "stok_obat"
    __table_args__ = (
        UniqueConstraint("unit_id", "kode_obat", name="uq_stok_obat_unit_kode"),
        CheckConstraint("saldo >= 0", name="ck_stok_obat_saldo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("unit_layanan.id"))
    kode_obat: Mapped[str] = mapped_column(ForeignKey("katalog_obat.kode"))
    satuan: Mapped[str] = mapped_column(String(40))
    saldo: Mapped[int] = mapped_column(server_default="0")


class MutasiStokObat(Base):
    __tablename__ = "mutasi_stok_obat"
    __table_args__ = (
        CheckConstraint(
            "(saldo_hitung IS NULL AND ((resep_id IS NULL AND perubahan > 0) OR "
            "(resep_id IS NOT NULL AND perubahan < 0))) OR "
            "(saldo_hitung IS NOT NULL AND saldo_hitung >= 0 AND saldo_hitung - perubahan >= 0 "
            "AND resep_id IS NULL AND batch_id IS NOT NULL AND id_permintaan IS NOT NULL AND catatan IS NOT NULL)",
            name="ck_mutasi_stok_obat_perubahan",
        ),
        UniqueConstraint("resep_id", "batch_id", name="uq_mutasi_stok_obat_resep_batch"),
        UniqueConstraint("id_permintaan", name="uq_mutasi_stok_obat_permintaan"),
        ForeignKeyConstraint(
            ["batch_id", "stok_id"], ["batch_stok_obat.id", "batch_stok_obat.stok_id"],
            name="fk_mutasi_stok_obat_batch",
        ),
        Index("ix_mutasi_stok_obat_stok", "stok_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stok_id: Mapped[int] = mapped_column(ForeignKey("stok_obat.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    batch_id: Mapped[int | None]
    resep_id: Mapped[int | None] = mapped_column(ForeignKey("resep.id"))
    id_permintaan: Mapped[UUID | None]
    perubahan: Mapped[int]
    saldo_hitung: Mapped[int | None]
    catatan: Mapped[str | None] = mapped_column(String(200))
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BatchStokObat(Base):
    __tablename__ = "batch_stok_obat"
    __table_args__ = (
        UniqueConstraint("stok_id", "nomor_batch", name="uq_batch_stok_obat_nomor"),
        UniqueConstraint("id", "stok_id", name="uq_batch_stok_obat_id_stok"),
        CheckConstraint("saldo >= 0", name="ck_batch_stok_obat_saldo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stok_id: Mapped[int] = mapped_column(ForeignKey("stok_obat.id"))
    nomor_batch: Mapped[str] = mapped_column(String(80))
    kedaluwarsa: Mapped[date]
    saldo: Mapped[int] = mapped_column(server_default="0")


class ReturObat(Base):
    __tablename__ = "retur_obat"
    __table_args__ = (
        CheckConstraint("jumlah > 0", name="ck_retur_obat_jumlah"),
        UniqueConstraint("id_permintaan", name="uq_retur_obat_permintaan"),
        Index("ix_retur_obat_penyerahan", "mutasi_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mutasi_id: Mapped[int] = mapped_column(ForeignKey("mutasi_stok_obat.id"))
    petugas_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    id_permintaan: Mapped[UUID]
    jumlah: Mapped[int]
    alasan: Mapped[str] = mapped_column(String(200))
    dibuat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
