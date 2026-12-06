from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, JSON, String,
    UniqueConstraint, false, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base

# Otomatis pakai JSONB di PostgreSQL dan JSON standar di SQLite
JsonType = JSON().with_variant(JSONB(), "postgresql")

class Pasien(Base):
    __tablename__ = "pasien"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    no_rm: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # Nomor Rekam Medis
    nama_lengkap: Mapped[str] = mapped_column(String(150))
    nik: Mapped[str | None] = mapped_column(String(16), unique=True, nullable=True)
    dasar_identitas: Mapped[str | None] = mapped_column(String(20))
    instansi_pengantar: Mapped[str | None] = mapped_column(String(150))
    nomor_surat_pengantar: Mapped[str | None] = mapped_column(String(100))
    tanggal_lahir: Mapped[date | None]
    jenis_kelamin: Mapped[str | None] = mapped_column(String(20))
    alamat: Mapped[str | None] = mapped_column(String(250))
    telepon: Mapped[str | None] = mapped_column(String(30))
    nama_kontak: Mapped[str | None] = mapped_column(String(150))
    hubungan_kontak: Mapped[str | None] = mapped_column(String(50))
    telepon_kontak: Mapped[str | None] = mapped_column(String(30))
    agama: Mapped[str | None] = mapped_column(String(80))
    pekerjaan: Mapped[str | None] = mapped_column(String(100))
    pendidikan: Mapped[str | None] = mapped_column(String(100))
    status_perkawinan: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    catatan_soap: Mapped[list["CatatanSOAP"]] = relationship(back_populates="pasien", cascade="all, delete-orphan")

class CatatanSOAP(Base):
    __tablename__ = "catatan_soap"
    __table_args__ = (
        ForeignKeyConstraint(
            ["kunjungan_id", "pasien_id"], ["kunjungan.id", "kunjungan.pasien_id"],
            name="fk_catatan_soap_kunjungan_pasien",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    kunjungan_id: Mapped[int] = mapped_column(index=True)
    dokter_nama: Mapped[str] = mapped_column(String(150), default="dr. Umum")
    konten_tiptap: Mapped[dict] = mapped_column(JsonType)  # Menyimpan JSON mentah dari Tiptap
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    pasien: Mapped["Pasien"] = relationship(back_populates="catatan_soap")


class Kunjungan(Base):
    __tablename__ = "kunjungan"
    __table_args__ = (
        CheckConstraint(
            "status IN ('terdaftar', 'diperiksa', 'selesai', 'batal')",
            name="ck_kunjungan_status",
        ),
        CheckConstraint(
            "(jenis = 'rawat_jalan' AND kelas_encounter IN ('AMB', 'VR', 'HH')) OR "
            "(jenis = 'igd' AND kelas_encounter = 'EMER') OR (jenis = 'rawat_inap' AND kelas_encounter = 'IMP')",
            name="ck_kunjungan_kelas_encounter",
        ),
        UniqueConstraint("id", "pasien_id", name="uq_kunjungan_id_pasien"),
        UniqueConstraint("no_kunjungan", name="uq_kunjungan_no_kunjungan"),
        ForeignKeyConstraint(
            ["unit_layanan_id", "lokasi_id"], ["unit_layanan.id", "unit_layanan.lokasi_id"],
            name="fk_kunjungan_unit_lokasi",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    no_kunjungan: Mapped[str] = mapped_column(String(36), default=lambda: str(uuid4()))
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    lokasi_id: Mapped[int] = mapped_column(
        ForeignKey("lokasi.id", name="fk_kunjungan_lokasi"), index=True,
    )
    unit_layanan_id: Mapped[int | None]
    penjamin_id: Mapped[int | None] = mapped_column(
        ForeignKey("penjamin.id", name="fk_kunjungan_penjamin"),
    )
    jenis: Mapped[str] = mapped_column(String(20), default="rawat_jalan")
    poli: Mapped[str | None] = mapped_column(String(100))
    dokter_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    penjamin: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="terdaftar", index=True)
    emergensi: Mapped[bool] = mapped_column(server_default=false())
    masuk_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kelas_encounter: Mapped[str | None] = mapped_column(String(4))

    @property
    def kode_encounter(self) -> str | None:
        return self.kelas_encounter or {"rawat_jalan": "AMB", "igd": "EMER", "rawat_inap": "IMP"}.get(self.jenis)

    dokter_melihat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disposisi_igd: Mapped[str | None] = mapped_column(String(15))
    keluar_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
