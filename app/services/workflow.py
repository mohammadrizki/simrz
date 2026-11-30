"""Access control, submission and grading for student practice records.

draft --submit--> submitted --grade--------> graded   (final)
                      |
                      +--request_revision--> revision_requested --submit--> submitted

Student work (`KaryaMahasiswa`) is a practice copy of the chart. Nothing here reads or writes
the real medical record (`CatatanSOAP`).
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import (
    StatusKarya, JenisKarya, KaryaMahasiswa, KaryaVersi, Penempatan, PenugasanPasien,
    Rubrik, Penilaian, PenilaianSkor, Komentar,
)
from app.models.audit import AuditLog
from app.models.auth import Role, User
from app.models.emr import Pasien


class WorkflowError(Exception):
    """Raised when an action is not allowed in the current state or for this user.

    `str(e)` is the English message (logs, tests); `e.pesan` is the text shown to users
    (Indonesian when provided).
    """

    def __init__(self, message: str, pesan_id: str | None = None):
        super().__init__(message)
        self.pesan = pesan_id or message


# ---------------------------------------------------------------- audit

async def log(
    db: AsyncSession, user: User, aksi: str, entitas: str,
    entitas_id: int | None = None, pasien_id: int | None = None, ip: str | None = None,
) -> None:
    db.add(AuditLog(user_id=user.id, aksi=aksi, entitas=entitas,
                    entitas_id=entitas_id, pasien_id=pasien_id, ip=ip))
    await db.flush()


# ---------------------------------------------------------------- patient access

def _aktif(mulai: date, selesai: date | None, hari: date) -> bool:
    return mulai <= hari and (selesai is None or selesai >= hari)


async def penempatan_aktif_mahasiswa(db: AsyncSession, user: User, hari: date | None = None) -> list[Penempatan]:
    hari = hari or date.today()
    rows = (await db.execute(select(Penempatan).where(Penempatan.mahasiswa_id == user.id))).scalars().all()
    return [p for p in rows if _aktif(p.mulai, p.selesai, hari)]


async def pasien_boleh_diakses(db: AsyncSession, user: User, hari: date | None = None) -> list[int]:
    """Patient ids a student may work on: assigned to one of their active placements."""
    hari = hari or date.today()
    ids = [p.id for p in await penempatan_aktif_mahasiswa(db, user, hari)]
    if not ids:
        return []
    rows = (await db.execute(
        select(PenugasanPasien).where(
            PenugasanPasien.penempatan_id.in_(ids),
            PenugasanPasien.mulai <= hari,
            or_(PenugasanPasien.selesai.is_(None), PenugasanPasien.selesai >= hari),
        )
    )).scalars().all()
    return sorted({r.pasien_id for r in rows})


async def periksa_akses_pasien(db: AsyncSession, user: User, pasien_id: int, ip: str | None = None) -> None:
    """Gate + audit for opening a patient. Denied attempts are logged too."""
    if user.role == Role.STUDENT and pasien_id not in await pasien_boleh_diakses(db, user):
        pasien_ditemukan = await db.get(Pasien, pasien_id)
        await log(db, user, "denied", "pasien", pasien_id, pasien_id if pasien_ditemukan else None, ip)
        await db.commit()  # persist the denial: the request's session is rolled back when we raise
        raise WorkflowError("This patient is not assigned to your placement.", "Pasien ini tidak ditugaskan pada penempatan Anda.")
    await log(db, user, "view", "pasien", pasien_id, pasien_id, ip)


async def tugaskan_pasien(
    db: AsyncSession, actor: User, penempatan: Penempatan, pasien_id: int,
    mulai: date, selesai: date | None = None,
) -> PenugasanPasien:
    """The supervising teacher (or an admin) links a patient to a student's placement."""
    if not (actor.role == Role.ADMIN or (actor.role == Role.TEACHER and actor.id == penempatan.pembimbing_id)):
        raise WorkflowError("Only the supervising teacher or an admin can assign patients.")
    row = PenugasanPasien(penempatan_id=penempatan.id, pasien_id=pasien_id, mulai=mulai,
                          selesai=selesai, ditugaskan_oleh_id=actor.id)
    db.add(row)
    await db.flush()
    await log(db, actor, "create", "penugasan_pasien", row.id, pasien_id)
    return row


# ---------------------------------------------------------------- student work

async def buat_karya(
    db: AsyncSession, student: User, pasien_id: int, penempatan: Penempatan,
    jenis: JenisKarya = JenisKarya.SOAP, konten: dict | None = None,
) -> KaryaMahasiswa:
    """Start a practice record for an assigned patient. Never touches the real chart."""
    if student.role != Role.STUDENT or penempatan.mahasiswa_id != student.id:
        raise WorkflowError("Only the placed student can create work for this placement.")
    await periksa_akses_pasien(db, student, pasien_id)  # raises if not assigned
    karya = KaryaMahasiswa(
        pasien_id=pasien_id, penulis_id=student.id, penempatan_id=penempatan.id,
        jenis=jenis, konten_tiptap=konten or {"type": "doc", "content": []},
    )
    db.add(karya)
    await db.flush()
    await log(db, student, "create", "karya_mahasiswa", karya.id, pasien_id)
    return karya


def can_edit(k: KaryaMahasiswa, user: User) -> bool:
    return (
        user.role == Role.STUDENT
        and k.penulis_id == user.id
        and k.status in (StatusKarya.DRAFT, StatusKarya.REVISION)
    )


async def submit(db: AsyncSession, k: KaryaMahasiswa, user: User) -> KaryaVersi:
    """Student submits (or resubmits). Takes an immutable snapshot."""
    if not can_edit(k, user):
        raise WorkflowError("Only the author can submit, and only a draft or work sent back for revision.")
    if k.status == StatusKarya.REVISION:
        k.versi += 1
    snap = KaryaVersi(karya_id=k.id, versi=k.versi, konten_tiptap=k.konten_tiptap)
    k.status = StatusKarya.SUBMITTED
    db.add(snap)
    await db.flush()
    await log(db, user, "submit", "karya_mahasiswa", k.id, k.pasien_id)
    return snap


# ---------------------------------------------------------------- teacher review

async def _require_supervisor(db: AsyncSession, k: KaryaMahasiswa, user: User) -> None:
    if user.role != Role.TEACHER:
        raise WorkflowError("Only teachers can review student work.")
    if k.status != StatusKarya.SUBMITTED:
        raise WorkflowError("Only submitted work can be reviewed.")
    pen = await db.get(Penempatan, k.penempatan_id)
    if pen is None or pen.pembimbing_id != user.id:
        raise WorkflowError("You are not the supervisor for this student's placement.")


def hitung_nilai(rubrik: Rubrik, skor_by_kriteria: dict[int, int]) -> Decimal:
    """Weighted score normalised to 0-100. Every criterion must be scored."""
    total = Decimal(0)
    maks = Decimal(0)
    for kr in rubrik.kriteria:
        if kr.id not in skor_by_kriteria:
            raise WorkflowError(f"Missing score for criterion '{kr.nama}'.")
        s = skor_by_kriteria[kr.id]
        if not 0 <= s <= kr.skor_maks:
            raise WorkflowError(f"Score for '{kr.nama}' must be between 0 and {kr.skor_maks}.")
        total += Decimal(s) * Decimal(kr.bobot)
        maks += Decimal(kr.skor_maks) * Decimal(kr.bobot)
    if maks == 0:
        raise WorkflowError("Rubric has no criteria.")
    return (total / maks * 100).quantize(Decimal("0.01"))


async def grade(
    db: AsyncSession, k: KaryaMahasiswa, teacher: User, rubrik: Rubrik,
    skor: dict[int, int], komentar_skor: dict[int, str] | None = None,
    umpan_balik: dict | None = None,
) -> Penilaian:
    """Teacher grades the submitted snapshot; work becomes final."""
    await _require_supervisor(db, k, teacher)
    nilai = hitung_nilai(rubrik, skor)
    p = Penilaian(karya_id=k.id, versi=k.versi, penilai_id=teacher.id, rubrik_id=rubrik.id,
                  nilai_akhir=nilai, umpan_balik_tiptap=umpan_balik)
    for kid, s in skor.items():
        p.skor.append(PenilaianSkor(kriteria_id=kid, skor=s, komentar=(komentar_skor or {}).get(kid)))
    db.add(p)
    k.status = StatusKarya.GRADED
    await db.flush()
    await log(db, teacher, "grade", "karya_mahasiswa", k.id, k.pasien_id)
    return p


async def request_revision(
    db: AsyncSession, k: KaryaMahasiswa, teacher: User, komentar: list[dict],
) -> list[Komentar]:
    """Send work back. At least one comment is required so feedback is never empty."""
    await _require_supervisor(db, k, teacher)
    if not komentar:
        raise WorkflowError("Provide at least one comment when requesting a revision.")
    rows = [Komentar(karya_id=k.id, versi=k.versi, penulis_id=teacher.id,
                     bagian=c.get("bagian"), kutipan=c.get("kutipan"), isi=c["isi"]) for c in komentar]
    db.add_all(rows)
    k.status = StatusKarya.REVISION
    await db.flush()
    await log(db, teacher, "revision", "karya_mahasiswa", k.id, k.pasien_id)
    return rows
