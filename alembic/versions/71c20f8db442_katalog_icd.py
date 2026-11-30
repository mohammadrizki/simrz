from alembic import op
import sqlalchemy as sa

revision = "71c20f8db442"
down_revision = "0b7aef4921d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "katalog_icd",
        sa.Column("versi", sa.String(2), primary_key=True),
        sa.Column("kode", sa.String(15), primary_key=True),
        sa.Column("nama", sa.String(250), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("katalog_icd")
