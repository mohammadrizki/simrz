from alembic import op

revision = "11ac90f3bb42"
down_revision = "859de192af36"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("unit_layanan") as batch:
        batch.drop_constraint("ck_unit_layanan_jenis", type_="check")
        batch.create_check_constraint("ck_unit_layanan_jenis", "jenis IN ('rawat_jalan', 'rawat_inap', 'igd')")


def downgrade() -> None:
    with op.batch_alter_table("unit_layanan") as batch:
        batch.drop_constraint("ck_unit_layanan_jenis", type_="check")
        batch.create_check_constraint("ck_unit_layanan_jenis", "jenis IN ('rawat_jalan', 'rawat_inap')")
