"""Catat kelas Encounter FHIR untuk kunjungan."""

import sqlalchemy as sa
from alembic import op

revision = "80c412db17fe"
down_revision = "59c68d92be34"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("kunjungan") as batch:
        batch.add_column(sa.Column("kelas_encounter", sa.String(4)))
        batch.create_check_constraint(
            "ck_kunjungan_kelas_encounter",
            "(jenis = 'rawat_jalan' AND kelas_encounter IN ('AMB', 'VR', 'HH')) OR "
            "(jenis = 'igd' AND kelas_encounter = 'EMER') OR (jenis = 'rawat_inap' AND kelas_encounter = 'IMP')",
        )
    op.execute("""
        UPDATE kunjungan SET kelas_encounter = CASE jenis
            WHEN 'rawat_jalan' THEN 'AMB' WHEN 'igd' THEN 'EMER' WHEN 'rawat_inap' THEN 'IMP' END
    """)


def downgrade():
    with op.batch_alter_table("kunjungan") as batch:
        batch.drop_constraint("ck_kunjungan_kelas_encounter", type_="check")
        batch.drop_column("kelas_encounter")
