from alembic import op
import sqlalchemy as sa

revision = "d17fe2c4a091"
down_revision = "20c3d428aa91"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "batch_stok_obat",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("stok_id", sa.Integer(), sa.ForeignKey("stok_obat.id"), nullable=False),
        sa.Column("nomor_batch", sa.String(80), nullable=False),
        sa.Column("kedaluwarsa", sa.Date(), nullable=False),
        sa.Column("saldo", sa.Integer(), server_default="0", nullable=False),
        sa.UniqueConstraint("stok_id", "nomor_batch", name="uq_batch_stok_obat_nomor"),
        sa.UniqueConstraint("id", "stok_id", name="uq_batch_stok_obat_id_stok"),
        sa.CheckConstraint("saldo >= 0", name="ck_batch_stok_obat_saldo"),
    )
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.add_column(sa.Column("batch_id", sa.Integer()))
        batch.create_foreign_key("fk_mutasi_stok_obat_batch", "batch_stok_obat", ["batch_id", "stok_id"], ["id", "stok_id"])


def downgrade() -> None:
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.drop_constraint("fk_mutasi_stok_obat_batch", type_="foreignkey")
        batch.drop_column("batch_id")
    op.drop_table("batch_stok_obat")
