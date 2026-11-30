from alembic import op
import sqlalchemy as sa

revision = "a2d19f745b6c"
down_revision = "8fe43a9125d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "permintaan_penunjang",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kunjungan_id", sa.Integer(), sa.ForeignKey("kunjungan.id"), nullable=False),
        sa.Column("peminta_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("jenis", sa.String(12), nullable=False),
        sa.Column("pemeriksaan", sa.String(150), nullable=False),
        sa.Column("status", sa.String(12), server_default="menunggu", nullable=False),
        sa.Column("dibuat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("jenis IN ('laboratorium', 'radiologi')", name="ck_penunjang_jenis"),
        sa.CheckConstraint("status IN ('menunggu', 'diproses', 'selesai', 'dibatalkan')", name="ck_penunjang_status"),
    )
    op.create_index("ix_penunjang_kunjungan", "permintaan_penunjang", ["kunjungan_id"])
    op.create_index("ix_penunjang_antrean", "permintaan_penunjang", ["jenis", "status", "id"])


def downgrade() -> None:
    op.drop_table("permintaan_penunjang")
