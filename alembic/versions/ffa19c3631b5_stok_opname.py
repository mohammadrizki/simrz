from alembic import op
import sqlalchemy as sa

revision = "ffa19c3631b5"
down_revision = "e6197ce221db"
branch_labels = None
depends_on = None

MUTASI_LAMA = "(resep_id IS NULL AND perubahan > 0) OR (resep_id IS NOT NULL AND perubahan < 0)"
MUTASI_OPNAME = (
    "saldo_hitung IS NOT NULL AND saldo_hitung >= 0 AND saldo_hitung - perubahan >= 0 "
    "AND resep_id IS NULL AND batch_id IS NOT NULL AND id_permintaan IS NOT NULL AND catatan IS NOT NULL"
)


def upgrade() -> None:
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.add_column(sa.Column("saldo_hitung", sa.Integer()))
        batch.drop_constraint("ck_mutasi_stok_obat_perubahan", type_="check")
        batch.create_check_constraint(
            "ck_mutasi_stok_obat_perubahan",
            f"(saldo_hitung IS NULL AND ({MUTASI_LAMA})) OR ({MUTASI_OPNAME})",
        )


def downgrade() -> None:
    with op.batch_alter_table("mutasi_stok_obat") as batch:
        batch.drop_constraint("ck_mutasi_stok_obat_perubahan", type_="check")
        batch.create_check_constraint("ck_mutasi_stok_obat_perubahan", MUTASI_LAMA)
        batch.drop_column("saldo_hitung")
