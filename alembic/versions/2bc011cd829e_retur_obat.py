from alembic import op
import sqlalchemy as sa

revision = "2bc011cd829e"
down_revision = "ffa19c3631b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retur_obat",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mutasi_id", sa.Integer(), sa.ForeignKey("mutasi_stok_obat.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("id_permintaan", sa.Uuid(), nullable=False),
        sa.Column("jumlah", sa.Integer(), nullable=False),
        sa.Column("alasan", sa.String(200), nullable=False),
        sa.Column("dibuat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("jumlah > 0", name="ck_retur_obat_jumlah"),
        sa.UniqueConstraint("id_permintaan", name="uq_retur_obat_permintaan"),
    )
    op.create_index("ix_retur_obat_penyerahan", "retur_obat", ["mutasi_id", "id"])


def downgrade() -> None:
    op.drop_table("retur_obat")
