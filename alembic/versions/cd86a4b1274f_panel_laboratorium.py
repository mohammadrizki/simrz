"""Tambah panel laboratorium per pemeriksaan dan lokasi."""

from alembic import op
import sqlalchemy as sa

revision = "cd86a4b1274f"
down_revision = "b5ac32d4fe70"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "panel_laboratorium",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("lokasi_id", sa.Integer(), sa.ForeignKey("lokasi.id"), nullable=False),
        sa.Column("jenis", sa.String(12), nullable=False, server_default="laboratorium"),
        sa.Column("kode", sa.String(40), nullable=False),
        sa.Column("parameter", sa.JSON(), nullable=False),
        sa.UniqueConstraint("lokasi_id", "kode", name="uq_panel_lab_lokasi_kode"),
        sa.ForeignKeyConstraint(["jenis", "kode"], ["katalog_pemeriksaan.jenis", "katalog_pemeriksaan.kode"]),
        sa.CheckConstraint("jenis = 'laboratorium'", name="ck_panel_lab_jenis"),
    )


def downgrade():
    op.drop_table("panel_laboratorium")
