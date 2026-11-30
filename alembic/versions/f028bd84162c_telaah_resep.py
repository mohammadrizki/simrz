from alembic import op
import sqlalchemy as sa

revision = "f028bd84162c"
down_revision = "aa0cf519d482"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("resep") as batch:
        batch.add_column(sa.Column("keputusan_telaah", sa.String(12)))
        batch.create_check_constraint(
            "ck_resep_keputusan_telaah", "keputusan_telaah IN ('disetujui', 'ditahan')",
        )
    op.create_table(
        "telaah_resep",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("resep_id", sa.Integer(), sa.ForeignKey("resep.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("keputusan", sa.String(12), nullable=False),
        sa.Column("catatan", sa.String(500)),
        sa.Column("dibuat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("keputusan IN ('disetujui', 'ditahan')", name="ck_telaah_resep_keputusan"),
    )
    op.create_index("ix_telaah_resep_resep_id", "telaah_resep", ["resep_id", "id"])


def downgrade() -> None:
    op.drop_table("telaah_resep")
    with op.batch_alter_table("resep") as batch:
        batch.drop_constraint("ck_resep_keputusan_telaah", type_="check")
        batch.drop_column("keputusan_telaah")
