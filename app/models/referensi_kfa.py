from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ReferensiKFA(Base):
    __tablename__ = "referensi_kfa"

    kode: Mapped[str] = mapped_column(String(8), primary_key=True)
    nama: Mapped[str] = mapped_column(String(500))
    jenis: Mapped[str] = mapped_column(String(30))
    sumber: Mapped[str] = mapped_column(String(255))
    rincian: Mapped[list[dict[str, str]]] = mapped_column(JSON)
