from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class KatalogICD(Base):
    __tablename__ = "katalog_icd"

    versi: Mapped[str] = mapped_column(String(2), primary_key=True)
    kode: Mapped[str] = mapped_column(String(15), primary_key=True)
    nama: Mapped[str] = mapped_column(String(250))
