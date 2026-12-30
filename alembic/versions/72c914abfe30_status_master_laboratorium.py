"""Status aktif master laboratorium dan katalog order."""

from alembic import op
import sqlalchemy as sa

revision = "72c914abfe30"
down_revision = "37ca61b18d20"
branch_labels = None
depends_on = None


def upgrade():
    for tabel in ("katalog_pemeriksaan", "parameter_laboratorium", "panel_laboratorium"):
        op.add_column(tabel, sa.Column("aktif", sa.Boolean(), server_default=sa.true(), nullable=False))


def downgrade():
    for tabel in ("panel_laboratorium", "parameter_laboratorium", "katalog_pemeriksaan"):
        op.drop_column(tabel, "aktif")
