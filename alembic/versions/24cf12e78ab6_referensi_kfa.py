from alembic import op
import sqlalchemy as sa

revision = "24cf12e78ab6"
down_revision = "8a78e5f024ab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "referensi_kfa",
        sa.Column("kode", sa.String(8), primary_key=True),
        sa.Column("nama", sa.String(500), nullable=False),
        sa.Column("jenis", sa.String(30), nullable=False),
        sa.Column("sumber", sa.String(255), nullable=False),
        sa.Column("rincian", sa.JSON(), nullable=False),
    )
    for tabel, kolom in (("katalog_obat", "nama"), ("resep", "obat")):
        with op.batch_alter_table(tabel) as batch:
            batch.alter_column(kolom, existing_type=sa.String(150), type_=sa.String(500))


def downgrade() -> None:
    for tabel, kolom in (("resep", "obat"), ("katalog_obat", "nama")):
        with op.batch_alter_table(tabel) as batch:
            batch.alter_column(kolom, existing_type=sa.String(500), type_=sa.String(150))
    op.drop_table("referensi_kfa")
