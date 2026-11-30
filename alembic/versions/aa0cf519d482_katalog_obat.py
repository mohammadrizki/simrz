from alembic import op
import sqlalchemy as sa

revision = "aa0cf519d482"
down_revision = "b6f14d980ac3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "katalog_obat",
        sa.Column("kode", sa.String(40), primary_key=True),
        sa.Column("nama", sa.String(150), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("katalog_obat")
