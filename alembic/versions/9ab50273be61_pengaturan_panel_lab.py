"""Pengaturan pengerjaan dan tarif panel laboratorium."""

from alembic import op
import sqlalchemy as sa

revision = "9ab50273be61"
down_revision = "cd86a4b1274f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("panel_laboratorium", sa.Column("pengaturan", sa.JSON()))


def downgrade():
    op.drop_column("panel_laboratorium", "pengaturan")
