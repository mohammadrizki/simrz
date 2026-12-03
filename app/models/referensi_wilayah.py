from sqlalchemy import Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ReferensiWilayah(Base):
    __tablename__ = "referensi_wilayah"
    __table_args__ = (
        Index(
            "ix_referensi_wilayah_pencarian",
            "kelurahan_cari",
            "kecamatan_cari",
            postgresql_ops={
                "kelurahan_cari": "varchar_pattern_ops",
                "kecamatan_cari": "varchar_pattern_ops",
            },
        ),
    )

    kode: Mapped[str] = mapped_column(String(13), primary_key=True)
    kelurahan: Mapped[str] = mapped_column(String(100))
    kecamatan: Mapped[str] = mapped_column(String(100))
    kabupaten: Mapped[str] = mapped_column(String(100))
    provinsi: Mapped[str] = mapped_column(String(100))
    kode_pos: Mapped[str] = mapped_column(String(5))
    kelurahan_cari: Mapped[str] = mapped_column(String(200))
    kecamatan_cari: Mapped[str] = mapped_column(String(200))
