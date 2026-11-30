"""Simpan tautan yang dapat dicabut dari rekam sementara ke tinjauan identitas."""

from alembic import op
import sqlalchemy as sa

revision = "2f9ac81e57d0"
down_revision = "6c28ba6e1dc3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tautan_identitas",
        sa.Column("sementara_id", sa.Integer, sa.ForeignKey("pasien.id"), primary_key=True),
        sa.Column("tinjauan_id", sa.Integer, sa.ForeignKey("tinjauan_duplikat.id"), nullable=False),
        sa.Column("aktif", sa.Boolean, nullable=False),
    )


def downgrade():
    op.drop_table("tautan_identitas")
