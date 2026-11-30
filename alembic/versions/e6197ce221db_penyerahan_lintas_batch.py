from alembic import op

revision = "e6197ce221db"
down_revision = "d17fe2c4a091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.drop_constraint("uq_mutasi_stok_obat_resep", type_="unique")
        batch.create_unique_constraint("uq_mutasi_stok_obat_resep_batch", ["resep_id", "batch_id"])


def downgrade() -> None:
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.drop_constraint("uq_mutasi_stok_obat_resep_batch", type_="unique")
        batch.create_unique_constraint("uq_mutasi_stok_obat_resep", ["resep_id"])
