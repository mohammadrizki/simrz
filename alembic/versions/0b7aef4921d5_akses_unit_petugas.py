"""Tetapkan cakupan akses petugas per unit pelayanan."""

from alembic import op
import sqlalchemy as sa

revision = "0b7aef4921d5"
down_revision = "2f9ac81e57d0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "akses_unit_petugas",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("user.id"), primary_key=True),
        sa.Column("unit_layanan_id", sa.Integer, sa.ForeignKey("unit_layanan.id"), primary_key=True),
    )


def downgrade():
    op.drop_table("akses_unit_petugas")
