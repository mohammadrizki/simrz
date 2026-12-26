"""Prioritaskan pemeriksaan yang umum di katalog LOINC."""

from alembic import op
import sqlalchemy as sa

revision = "69a214369dda"
down_revision = "28a42cbc03d1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("pemeriksaan_loinc", sa.Column("peringkat", sa.Integer()))


def downgrade():
    op.drop_column("pemeriksaan_loinc", "peringkat")
