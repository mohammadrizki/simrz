from alembic import op
import sqlalchemy as sa

revision = "24c9b34cdb15"
down_revision = "c5a9e1130c72"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.add_column(sa.Column("id_permintaan", sa.Uuid()))
        batch.add_column(sa.Column("keterangan", sa.String(500)))
        batch.add_column(sa.Column("informasi_klinis", sa.String(1000)))
        batch.create_unique_constraint("uq_penunjang_id_permintaan", ["id_permintaan"])


def downgrade() -> None:
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.drop_constraint("uq_penunjang_id_permintaan", type_="unique")
        batch.drop_column("informasi_klinis")
        batch.drop_column("keterangan")
        batch.drop_column("id_permintaan")
