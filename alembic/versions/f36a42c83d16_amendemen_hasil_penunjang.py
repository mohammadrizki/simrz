from alembic import op
import sqlalchemy as sa

revision = "f36a42c83d16"
down_revision = "2bc011cd829e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "amendemen_hasil_penunjang",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("permintaan_id", sa.Integer(), sa.ForeignKey("permintaan_penunjang.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("hasil", sa.Text(), nullable=False),
        sa.Column("alasan", sa.String(500), nullable=False),
        sa.Column("diterbitkan_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_amendemen_hasil_penunjang_permintaan", "amendemen_hasil_penunjang", ["permintaan_id", "id"],
    )


def downgrade() -> None:
    op.drop_table("amendemen_hasil_penunjang")
