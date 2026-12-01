from alembic import op
import sqlalchemy as sa

revision = "8a78e5f024ab"
down_revision = "11ac90f3bb42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("admisi_rawat_inap") as batch:
        batch.add_column(sa.Column("kunjungan_asal_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("alasan_admisi", sa.String(250), nullable=True))
        batch.create_foreign_key(
            "fk_admisi_kunjungan_asal_pasien", "kunjungan",
            ["kunjungan_asal_id", "pasien_id"], ["id", "pasien_id"],
        )
        batch.create_unique_constraint("uq_admisi_kunjungan_asal", ["kunjungan_asal_id"])


def downgrade() -> None:
    with op.batch_alter_table("admisi_rawat_inap") as batch:
        batch.drop_constraint("uq_admisi_kunjungan_asal", type_="unique")
        batch.drop_constraint("fk_admisi_kunjungan_asal_pasien", type_="foreignkey")
        batch.drop_column("alasan_admisi")
        batch.drop_column("kunjungan_asal_id")
