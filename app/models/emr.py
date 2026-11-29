from datetime import datetime
from sqlalchemy import String, DateTime, ForeignKey, JSON, func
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    catatan_soap: Mapped[list["CatatanSOAP"]] = relationship(back_populates="pasien", cascade="all, delete-orphan")

class CatatanSOAP(Base):
    __tablename__ = "catatan_soap"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    dokter_nama: Mapped[str] = mapped_column(String(150), default="dr. Umum")
    konten_tiptap: Mapped[dict] = mapped_column(JsonType)  # Menyimpan JSON mentah dari Tiptap
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    pasien: Mapped["Pasien"] = relationship(back_populates="catatan_soap")
