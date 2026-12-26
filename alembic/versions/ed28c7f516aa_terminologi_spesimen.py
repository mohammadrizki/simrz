"""Katalog lokal untuk pengodean spesimen."""

from alembic import op
import sqlalchemy as sa

revision = "ed28c7f516aa"
down_revision = "9ab50273be61"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "terminologi_spesimen",
        sa.Column("sistem", sa.String(32), primary_key=True),
        sa.Column("kode", sa.String(24), primary_key=True),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("display", sa.String(255), nullable=False),
        sa.Column("versi", sa.String(80), nullable=False),
    )
    op.create_table(
        "sistem_sampel_loinc",
        sa.Column("pemeriksaan", sa.String(24), primary_key=True),
        sa.Column("kode", sa.String(24), primary_key=True),
    )


def downgrade():
    op.drop_table("sistem_sampel_loinc")
    op.drop_table("terminologi_spesimen")
