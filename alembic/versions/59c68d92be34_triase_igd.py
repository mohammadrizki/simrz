"""Konfigurasi triase IGD dan asesmen per penilaian."""
from alembic import op
import sqlalchemy as sa

revision = "59c68d92be34"
down_revision = "39b72df104ac"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("organisasi") as batch:
        batch.add_column(sa.Column("skala_triase", sa.Integer(), server_default="3", nullable=False))
        batch.add_column(sa.Column("sop_triase", sa.JSON(), nullable=True))
        batch.create_check_constraint("ck_organisasi_skala_triase", "skala_triase IN (3, 5)")
    with op.batch_alter_table("triase") as batch:
        batch.drop_constraint("ck_triase_prioritas", type_="check")
        batch.create_check_constraint(
            "ck_triase_prioritas", "prioritas IN ('merah', 'oranye', 'kuning', 'hijau', 'biru', 'hitam')",
        )
        batch.add_column(sa.Column("mulai_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("asesmen", sa.JSON()))
        batch.add_column(sa.Column("saran_prioritas", sa.String(6)))
        batch.add_column(sa.Column("alasan_override", sa.String(250)))
    op.add_column("kunjungan", sa.Column("disposisi_igd", sa.String(15)))
    op.add_column("kunjungan", sa.Column("dokter_melihat_at", sa.DateTime(timezone=True)))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM triase WHERE prioritas NOT IN ('merah','kuning','hijau')")):
        raise RuntimeError("Downgrade akan menghilangkan dukungan warna triase yang masih digunakan.")
    op.drop_column("kunjungan", "dokter_melihat_at")
    op.drop_column("kunjungan", "disposisi_igd")
    with op.batch_alter_table("triase") as batch:
        for nama in ("mulai_at", "asesmen", "saran_prioritas", "alasan_override"):
            batch.drop_column(nama)
        batch.drop_constraint("ck_triase_prioritas", type_="check")
        batch.create_check_constraint("ck_triase_prioritas", "prioritas IN ('merah', 'kuning', 'hijau')")
    with op.batch_alter_table("organisasi") as batch:
        batch.drop_constraint("ck_organisasi_skala_triase", type_="check")
        batch.drop_column("sop_triase")
        batch.drop_column("skala_triase")
