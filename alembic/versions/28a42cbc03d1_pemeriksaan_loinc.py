"""Katalog pemeriksaan untuk pencarian LOINC."""

from alembic import op
import sqlalchemy as sa

revision = "28a42cbc03d1"
down_revision = "ed28c7f516aa"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "pemeriksaan_loinc",
        sa.Column("kode", sa.String(24), primary_key=True),
        sa.Column("nama", sa.Text(), nullable=False),
        sa.Column("pencarian", sa.Text(), nullable=False),
        sa.Column("panel", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("pemeriksaan_loinc")
