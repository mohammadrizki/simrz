from alembic import op
import sqlalchemy as sa

revision = "b6f14d980ac3"
down_revision = "c9a208f615e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resep",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("id_permintaan", sa.Uuid(), nullable=False),
        sa.Column("kunjungan_id", sa.Integer(), sa.ForeignKey("kunjungan.id"), nullable=False),
        sa.Column("penulis_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("obat", sa.String(150), nullable=False),
        sa.Column("aturan_pakai", sa.String(250), nullable=False),
        sa.Column("jumlah", sa.Integer(), nullable=False),
        sa.Column("satuan", sa.String(40), nullable=False),
        sa.Column("status", sa.String(12), server_default="menunggu", nullable=False),
        sa.Column("dibuat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("jumlah > 0", name="ck_resep_jumlah"),
        sa.CheckConstraint("status IN ('menunggu', 'disiapkan', 'diserahkan', 'dibatalkan')", name="ck_resep_status"),
        sa.UniqueConstraint("id_permintaan", name="uq_resep_id_permintaan"),
    )
    op.create_index("ix_resep_kunjungan", "resep", ["kunjungan_id"])
    op.create_index("ix_resep_antrean", "resep", ["status", "id"])


def downgrade() -> None:
    op.drop_table("resep")
