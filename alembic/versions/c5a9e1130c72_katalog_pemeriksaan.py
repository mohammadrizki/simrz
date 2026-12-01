from alembic import op
import sqlalchemy as sa

revision = "c5a9e1130c72"
down_revision = "f36a42c83d16"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "katalog_pemeriksaan",
        sa.Column("jenis", sa.String(12), primary_key=True),
        sa.Column("kode", sa.String(40), primary_key=True),
        sa.Column("nama", sa.String(150), nullable=False),
        sa.CheckConstraint("jenis IN ('laboratorium', 'radiologi')", name="ck_katalog_pemeriksaan_jenis"),
    )
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.add_column(sa.Column("kode_pemeriksaan", sa.String(40)))
        batch.create_foreign_key(
            "fk_permintaan_penunjang_katalog", "katalog_pemeriksaan", ["jenis", "kode_pemeriksaan"], ["jenis", "kode"],
        )


def downgrade() -> None:
    with op.batch_alter_table("permintaan_penunjang") as batch:
        batch.drop_constraint("fk_permintaan_penunjang_katalog", type_="foreignkey")
        batch.drop_column("kode_pemeriksaan")
    op.drop_table("katalog_pemeriksaan")
