"""Tambahkan penempatan dokter per unit layanan."""

from alembic import op
import sqlalchemy as sa

revision = "5fbd7ac8c219"
down_revision = "d8ba6d6ce712"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "penempatan_dokter",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("unit_layanan_id", sa.Integer, sa.ForeignKey("unit_layanan.id"), nullable=False),
        sa.Column("dokter_id", sa.Integer, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("aktif", sa.Boolean, nullable=False),
        sa.UniqueConstraint("unit_layanan_id", "dokter_id", name="uq_penempatan_dokter_unit_dokter"),
    )
    op.create_index("ix_penempatan_dokter_dokter_id", "penempatan_dokter", ["dokter_id"])


def downgrade():
    op.drop_table("penempatan_dokter")
