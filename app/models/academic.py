"""Academic layer: rotations, student practice records, rubrics, grading, feedback.

Design rules
- A student NEVER writes into the real medical record (`catatan_soap`). Student work lives in
  its own table (`karya_mahasiswa`): a practice copy of the chart that exists for learning and
  grading, and is invisible to the clinical record.
- A student can only work on patients assigned to their placement (`PenugasanPasien`).
- Grading is attached to an immutable snapshot (`KaryaVersi`) so a later edit never changes
  what was graded.
- Students see only their own work; teachers see the work of students they supervise.
"""
import enum
from datetime import date, datetime
from sqlalchemy import (
    String, Text, Date, DateTime, ForeignKey, Enum, Numeric, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.models.emr import JsonType


def _enum(cls):
    """Store enum *values* (e.g. 'draft') as plain strings; portable across SQLite/PostgreSQL."""
    return Enum(cls, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e])


class BagianRekam(str, enum.Enum):
    """Sections of the clinical record. Availability is configured in BAGIAN_TERSEDIA."""
    CATATAN_SOAP = "catatan_soap"   # treating doctors' notes
    TANDA_VITAL = "tanda_vital"
    DIAGNOSIS = "diagnosis"
    LAB = "lab"
    RADIOLOGI = "radiologi"
    RESEP = "resep"


BAGIAN_TERSEDIA = {BagianRekam.CATATAN_SOAP, BagianRekam.TANDA_VITAL, BagianRekam.DIAGNOSIS}
LABEL_BAGIAN = {
    BagianRekam.CATATAN_SOAP: "Catatan dokter (SOAP)",
    BagianRekam.TANDA_VITAL: "Tanda vital",
    BagianRekam.DIAGNOSIS: "Diagnosis",
    BagianRekam.LAB: "Laboratorium",
    BagianRekam.RADIOLOGI: "Radiologi",
    BagianRekam.RESEP: "Resep",
}


class StatusKarya(str, enum.Enum):
    DRAFT = "draft"                    # student editing
    SUBMITTED = "submitted"            # waiting for teacher
    REVISION = "revision_requested"    # teacher sent back with feedback
    GRADED = "graded"                  # final, countersigned


class JenisKarya(str, enum.Enum):
    SOAP = "soap"
    ANAMNESIS = "anamnesis"
    LAPORAN_KASUS = "laporan_kasus"
    REFLEKSI = "refleksi"


class Stase(Base):
    """Clinical rotation, e.g. 'Ilmu Penyakit Dalam'."""
    __tablename__ = "stase"

    id: Mapped[int] = mapped_column(primary_key=True)
    nama: Mapped[str] = mapped_column(String(100), unique=True)
    departemen: Mapped[str | None] = mapped_column(String(100))


class Penempatan(Base):
    """A student placed in a rotation under a supervising teacher for a period."""
    __tablename__ = "penempatan"
    __table_args__ = (UniqueConstraint("mahasiswa_id", "stase_id", "mulai"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    mahasiswa_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    pembimbing_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    stase_id: Mapped[int] = mapped_column(ForeignKey("stase.id"))
    mulai: Mapped[date] = mapped_column(Date)
    selesai: Mapped[date | None] = mapped_column(Date)

    stase: Mapped["Stase"] = relationship()


class PenugasanPasien(Base):
    """Links a placement to a patient the student may work on (the access-control source)."""
    __tablename__ = "penugasan_pasien"
    __table_args__ = (UniqueConstraint("penempatan_id", "pasien_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    penempatan_id: Mapped[int] = mapped_column(ForeignKey("penempatan.id"), index=True)
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    mulai: Mapped[date] = mapped_column(Date)
    selesai: Mapped[date | None] = mapped_column(Date)
    ditugaskan_oleh_id: Mapped[int] = mapped_column(ForeignKey("user.id"))


class AksesBagian(Base):
    """Supervisor's per-patient, per-section switch: may this student read that part of the
    real chart? No row means NOT allowed (default deny)."""
    __tablename__ = "akses_bagian"
    __table_args__ = (UniqueConstraint("penugasan_id", "bagian"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    penugasan_id: Mapped[int] = mapped_column(ForeignKey("penugasan_pasien.id"), index=True)
    bagian: Mapped[BagianRekam] = mapped_column(_enum(BagianRekam))
    diizinkan: Mapped[bool] = mapped_column(default=False)
    diubah_oleh_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    diubah_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class KaryaMahasiswa(Base):
    """A student's own version of a patient's record (SOAP etc.). Not part of the real chart."""
    __tablename__ = "karya_mahasiswa"

    id: Mapped[int] = mapped_column(primary_key=True)
    pasien_id: Mapped[int] = mapped_column(ForeignKey("pasien.id"), index=True)
    penulis_id: Mapped[int] = mapped_column(ForeignKey("user.id"), index=True)
    penempatan_id: Mapped[int] = mapped_column(ForeignKey("penempatan.id"), index=True)
    jenis: Mapped[JenisKarya] = mapped_column(_enum(JenisKarya), default=JenisKarya.SOAP)
    status: Mapped[StatusKarya] = mapped_column(
        _enum(StatusKarya), default=StatusKarya.DRAFT, index=True
    )
    versi: Mapped[int] = mapped_column(default=1)   # increments on each resubmission
    konten_tiptap: Mapped[dict] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class KaryaVersi(Base):
    """Immutable snapshot taken at every submission."""
    __tablename__ = "karya_versi"
    __table_args__ = (UniqueConstraint("karya_id", "versi"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    karya_id: Mapped[int] = mapped_column(ForeignKey("karya_mahasiswa.id"), index=True)
    versi: Mapped[int]
    konten_tiptap: Mapped[dict] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Rubrik(Base):
    __tablename__ = "rubrik"

    id: Mapped[int] = mapped_column(primary_key=True)
    nama: Mapped[str] = mapped_column(String(120))
    jenis: Mapped[JenisKarya] = mapped_column(_enum(JenisKarya))
    aktif: Mapped[bool] = mapped_column(default=True)

    kriteria: Mapped[list["RubrikKriteria"]] = relationship(
        back_populates="rubrik", cascade="all, delete-orphan", order_by="RubrikKriteria.urutan"
    )


class RubrikKriteria(Base):
    __tablename__ = "rubrik_kriteria"

    id: Mapped[int] = mapped_column(primary_key=True)
    rubrik_id: Mapped[int] = mapped_column(ForeignKey("rubrik.id"), index=True)
    urutan: Mapped[int] = mapped_column(default=0)
    nama: Mapped[str] = mapped_column(String(120))        # e.g. "Subjective completeness"
    deskripsi: Mapped[str | None] = mapped_column(Text)
    bobot: Mapped[float] = mapped_column(Numeric(5, 2), default=1)
    skor_maks: Mapped[int] = mapped_column(default=4)

    rubrik: Mapped["Rubrik"] = relationship(back_populates="kriteria")


class Penilaian(Base):
    """One grading of one snapshot by one teacher."""
    __tablename__ = "penilaian"

    id: Mapped[int] = mapped_column(primary_key=True)
    karya_id: Mapped[int] = mapped_column(ForeignKey("karya_mahasiswa.id"), index=True)
    versi: Mapped[int]
    penilai_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    rubrik_id: Mapped[int] = mapped_column(ForeignKey("rubrik.id"))
    nilai_akhir: Mapped[float | None] = mapped_column(Numeric(5, 2))  # computed 0-100
    umpan_balik_tiptap: Mapped[dict | None] = mapped_column(JsonType)  # overall feedback
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    skor: Mapped[list["PenilaianSkor"]] = relationship(back_populates="penilaian", cascade="all, delete-orphan")


class PenilaianSkor(Base):
    __tablename__ = "penilaian_skor"
    __table_args__ = (UniqueConstraint("penilaian_id", "kriteria_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    penilaian_id: Mapped[int] = mapped_column(ForeignKey("penilaian.id"), index=True)
    kriteria_id: Mapped[int] = mapped_column(ForeignKey("rubrik_kriteria.id"))
    skor: Mapped[int]
    komentar: Mapped[str | None] = mapped_column(Text)

    penilaian: Mapped["Penilaian"] = relationship(back_populates="skor")


class Komentar(Base):
    """Inline feedback anchored to a section (S/O/A/P) and optional quoted text."""
    __tablename__ = "komentar"

    id: Mapped[int] = mapped_column(primary_key=True)
    karya_id: Mapped[int] = mapped_column(ForeignKey("karya_mahasiswa.id"), index=True)
    versi: Mapped[int]
    penulis_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    bagian: Mapped[str | None] = mapped_column(String(20))   # "S", "O", "A", "P"
    kutipan: Mapped[str | None] = mapped_column(Text)
    isi: Mapped[str] = mapped_column(Text)
    selesai: Mapped[bool] = mapped_column(default=False)      # student marks addressed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
