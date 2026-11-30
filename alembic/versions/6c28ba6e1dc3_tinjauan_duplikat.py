"""Simpan pengajuan dan hasil tinjauan rekam pasien duplikat."""

from alembic import op
import sqlalchemy as sa

revision = "6c28ba6e1dc3"
down_revision = "4c194f1b8a73"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tinjauan_duplikat",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("sementara_id", sa.Integer, sa.ForeignKey("pasien.id"), nullable=False),
        sa.Column("kandidat_id", sa.Integer, sa.ForeignKey("pasien.id"), nullable=False),
        sa.Column("diajukan_oleh_id", sa.Integer, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("diajukan_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("ditinjau_oleh_id", sa.Integer, sa.ForeignKey("user.id")),
        sa.Column("ditinjau_at", sa.DateTime(timezone=True)),
        sa.Column("alasan", sa.String(250)),
        sa.UniqueConstraint("sementara_id", "kandidat_id", name="uq_tinjauan_duplikat_pasangan"),
        sa.CheckConstraint("sementara_id <> kandidat_id", name="ck_tinjauan_duplikat_pasangan"),
        sa.CheckConstraint("status IN ('menunggu', 'orang_sama', 'orang_berbeda')", name="ck_tinjauan_duplikat_status"),
    )


def downgrade():
    op.drop_table("tinjauan_duplikat")
