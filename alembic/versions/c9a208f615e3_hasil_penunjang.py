from alembic import op
import sqlalchemy as sa

revision = "c9a208f615e3"
down_revision = "a2d19f745b6c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.add_column(sa.Column("hasil", sa.Text()))
        batch.add_column(sa.Column("hasil_oleh_id", sa.Integer()))
        batch.add_column(sa.Column("hasil_at", sa.DateTime(timezone=True)))
        batch.create_foreign_key("fk_penunjang_hasil_oleh", "user", ["hasil_oleh_id"], ["id"])
        batch.create_check_constraint(
            "ck_penunjang_hasil",
            "(hasil IS NULL AND hasil_oleh_id IS NULL AND hasil_at IS NULL) OR "
            "(status = 'selesai' AND hasil IS NOT NULL AND hasil_oleh_id IS NOT NULL AND hasil_at IS NOT NULL)",
        )


def downgrade() -> None:
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.drop_constraint("ck_penunjang_hasil", type_="check")
        batch.drop_constraint("fk_penunjang_hasil_oleh", type_="foreignkey")
        batch.drop_column("hasil_at")
        batch.drop_column("hasil_oleh_id")
        batch.drop_column("hasil")
