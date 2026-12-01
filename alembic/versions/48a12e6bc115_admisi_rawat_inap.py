from alembic import op
import sqlalchemy as sa

revision = "48a12e6bc115"
down_revision = "9bad941f1e7c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("unit_layanan") as batch:
        batch.add_column(sa.Column("jenis", sa.String(20), server_default="rawat_jalan", nullable=False))
        batch.create_check_constraint("ck_unit_layanan_jenis", "jenis IN ('rawat_jalan', 'rawat_inap')")
    op.create_table(
        "tempat_tidur",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("unit_layanan.id"), nullable=False),
        sa.Column("kode", sa.String(30), nullable=False),
        sa.UniqueConstraint("unit_id", "kode", name="uq_tempat_tidur_unit_kode"),
    )
    op.create_table(
        "admisi_rawat_inap",
        sa.Column("kunjungan_id", sa.Integer(), primary_key=True),
        sa.Column("pasien_id", sa.Integer(), nullable=False),
        sa.Column("tempat_tidur_id", sa.Integer(), sa.ForeignKey("tempat_tidur.id"), nullable=False),
        sa.Column("selesai_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["kunjungan_id", "pasien_id"], ["kunjungan.id", "kunjungan.pasien_id"],
            name="fk_admisi_kunjungan_pasien",
        ),
    )
    for nama, kolom in (("uq_admisi_bed_aktif", "tempat_tidur_id"), ("uq_admisi_pasien_aktif", "pasien_id")):
        where = sa.text("selesai_at IS NULL")
        op.create_index(nama, "admisi_rawat_inap", [kolom], unique=True, postgresql_where=where, sqlite_where=where)
    op.create_index("ix_admisi_pasien", "admisi_rawat_inap", ["pasien_id", "kunjungan_id"])


def downgrade() -> None:
    op.drop_table("admisi_rawat_inap")
    op.drop_table("tempat_tidur")
    with op.batch_alter_table("unit_layanan") as batch:
        batch.drop_constraint("ck_unit_layanan_jenis", type_="check")
        batch.drop_column("jenis")
