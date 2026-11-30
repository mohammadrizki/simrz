from datetime import datetime
from sqlalchemy import String, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class AuditLog(Base):
    """Append-only access log. Patient views are recorded, not just writes."""
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    aksi: Mapped[str] = mapped_column(String(30))            # view / create / update / submit / grade / denied
    entitas: Mapped[str] = mapped_column(String(50))         # "pasien", "karya_mahasiswa", ...
    entitas_id: Mapped[int | None]
    pasien_id: Mapped[int | None] = mapped_column(ForeignKey("pasien.id"), index=True)
    ip: Mapped[str | None] = mapped_column(String(45))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
