from alembic import op
import sqlalchemy as sa

revision = "20c3d428aa91"
down_revision = "f028bd84162c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stok_obat",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("unit_layanan.id"), nullable=False),
        sa.Column("kode_obat", sa.String(40), sa.ForeignKey("katalog_obat.kode"), nullable=False),
        sa.Column("satuan", sa.String(40), nullable=False),
        sa.Column("saldo", sa.Integer(), server_default="0", nullable=False),
        sa.UniqueConstraint("unit_id", "kode_obat", name="uq_stok_obat_unit_kode"),
        sa.CheckConstraint("saldo >= 0", name="ck_stok_obat_saldo"),
    )
    op.create_table(
        "mutasi_stok_obat",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("stok_id", sa.Integer(), sa.ForeignKey("stok_obat.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("resep_id", sa.Integer(), sa.ForeignKey("resep.id")),
        sa.Column("id_permintaan", sa.Uuid()),
        sa.Column("perubahan", sa.Integer(), nullable=False),
        sa.Column("catatan", sa.String(200)),
        sa.Column("dibuat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "(resep_id IS NULL AND perubahan > 0) OR (resep_id IS NOT NULL AND perubahan < 0)",
            name="ck_mutasi_stok_obat_perubahan",
        ),
        sa.UniqueConstraint("resep_id", name="uq_mutasi_stok_obat_resep"),
        sa.UniqueConstraint("id_permintaan", name="uq_mutasi_stok_obat_permintaan"),
    )
    op.create_index("ix_mutasi_stok_obat_stok", "mutasi_stok_obat", ["stok_id", "id"])


def downgrade() -> None:
    op.drop_table("mutasi_stok_obat")
    op.drop_table("stok_obat")
