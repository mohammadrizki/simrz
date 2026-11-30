from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class KatalogObat(Base):
    __tablename__ = "katalog_obat"

    kode: Mapped[str] = mapped_column(String(40), primary_key=True)
    nama: Mapped[str] = mapped_column(String(150))
