"""Tambahkan penanda emergensi per kunjungan."""

from alembic import op
import sqlalchemy as sa

revision = "e4f73ad901ec"
down_revision = "bb6d1014d182"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "kunjungan", sa.Column("emergensi", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade():
    op.drop_column("kunjungan", "emergensi")
