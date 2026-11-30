from alembic import op
import sqlalchemy as sa

revision = "8fe43a9125d0"
down_revision = "71c20f8db442"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "triase",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kunjungan_id", sa.Integer(), sa.ForeignKey("kunjungan.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("prioritas", sa.String(6), nullable=False),
        sa.Column("catatan", sa.String(250), nullable=False),
        sa.Column("dicatat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("prioritas IN ('merah', 'kuning', 'hijau')", name="ck_triase_prioritas"),
    )
    op.create_index("ix_triase_kunjungan_id_id", "triase", ["kunjungan_id", "id"])


def downgrade() -> None:
    op.drop_table("triase")
