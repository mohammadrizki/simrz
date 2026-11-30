"""Kunjungan rawat jalan dan pengaitan catatan SOAP lama."""

import sqlalchemy as sa
from alembic import op

revision = "7b21e180c4ab"
down_revision = "fa8fe62e18b8"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "kunjungan",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("no_kunjungan", sa.String(36), nullable=False),
        sa.Column("pasien_id", sa.Integer, sa.ForeignKey("pasien.id"), nullable=False),
        sa.Column("jenis", sa.String(20), nullable=False),
        sa.Column("poli", sa.String(100)),
        sa.Column("dokter_id", sa.Integer, sa.ForeignKey("user.id")),
        sa.Column("penjamin", sa.String(100)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("masuk_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("keluar_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("no_kunjungan", name="uq_kunjungan_no_kunjungan"),
        sa.UniqueConstraint("id", "pasien_id", name="uq_kunjungan_id_pasien"),
        sa.CheckConstraint(
            "status IN ('terdaftar', 'diperiksa', 'selesai', 'batal')",
            name="ck_kunjungan_status",
        ),
    )
    op.create_index("ix_kunjungan_pasien_id", "kunjungan", ["pasien_id"])
    op.create_index("ix_kunjungan_status", "kunjungan", ["status"])
    op.add_column("catatan_soap", sa.Column("kunjungan_id", sa.Integer))

    op.execute(sa.text("""
        INSERT INTO kunjungan (no_kunjungan, pasien_id, jenis, status, masuk_at, keluar_at)
        SELECT 'LEGACY-' || CAST(id AS VARCHAR(20)), pasien_id, 'rawat_jalan', 'selesai',
               created_at, created_at
        FROM catatan_soap
    """))
    op.execute(sa.text("""
        UPDATE catatan_soap
        SET kunjungan_id = (
            SELECT id FROM kunjungan
            WHERE no_kunjungan = 'LEGACY-' || CAST(catatan_soap.id AS VARCHAR(20))
        )
    """))

    with op.batch_alter_table("catatan_soap") as batch:
        batch.alter_column("kunjungan_id", existing_type=sa.Integer(), nullable=False)
        batch.create_index("ix_catatan_soap_kunjungan_id", ["kunjungan_id"])
        batch.create_foreign_key(
            "fk_catatan_soap_kunjungan_pasien", "kunjungan",
            ["kunjungan_id", "pasien_id"], ["id", "pasien_id"],
        )


def downgrade():
    with op.batch_alter_table("catatan_soap") as batch:
        batch.drop_constraint("fk_catatan_soap_kunjungan_pasien", type_="foreignkey")
        batch.drop_index("ix_catatan_soap_kunjungan_id")
        batch.drop_column("kunjungan_id")
    op.drop_table("kunjungan")
