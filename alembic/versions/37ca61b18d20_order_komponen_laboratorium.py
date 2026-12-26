"""Identitas katalog dan konfigurasi order komponen laboratorium."""

from alembic import op
import sqlalchemy as sa

revision = "37ca61b18d20"
down_revision = "69a214369dda"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("katalog_pemeriksaan", sa.Column(
        "identitas_komponen_lab", sa.Boolean(), server_default=sa.false(), nullable=False,
    ))
    op.add_column("permintaan_penunjang", sa.Column("konfigurasi_komponen_lab", sa.JSON()))


def downgrade():
    op.drop_column("permintaan_penunjang", "konfigurasi_komponen_lab")
    op.drop_column("katalog_pemeriksaan", "identitas_komponen_lab")
