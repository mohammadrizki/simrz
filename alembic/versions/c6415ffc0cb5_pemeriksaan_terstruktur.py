"""Tambahkan tanda vital dan diagnosis per kunjungan."""

from alembic import op
import sqlalchemy as sa

revision = "c6415ffc0cb5"
down_revision = "5fbd7ac8c219"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tanda_vital",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kunjungan_id", sa.Integer, sa.ForeignKey("kunjungan.id"), nullable=False),
        sa.Column("dicatat_oleh_id", sa.Integer, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("dicatat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sistolik", sa.Integer),
        sa.Column("diastolik", sa.Integer),
        sa.Column("nadi", sa.Integer),
        sa.Column("respirasi", sa.Integer),
        sa.Column("suhu", sa.Numeric(4, 1)),
        sa.Column("saturasi", sa.Integer),
        sa.Column("berat", sa.Numeric(5, 1)),
    )
    op.create_index("ix_tanda_vital_kunjungan_id", "tanda_vital", ["kunjungan_id"])

    op.create_table(
        "diagnosis",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kunjungan_id", sa.Integer, sa.ForeignKey("kunjungan.id"), nullable=False),
        sa.Column("dicatat_oleh_id", sa.Integer, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("dicatat_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("versi_icd", sa.String(2), nullable=False),
        sa.Column("kode_icd", sa.String(15), nullable=False),
        sa.Column("keterangan", sa.String(150), nullable=False),
        sa.Column("utama", sa.Boolean, nullable=False),
    )
    op.create_index("ix_diagnosis_kunjungan_id", "diagnosis", ["kunjungan_id"])
    op.create_index(
        "uq_diagnosis_utama_kunjungan", "diagnosis", ["kunjungan_id"], unique=True,
        sqlite_where=sa.text("utama IS TRUE"), postgresql_where=sa.text("utama IS TRUE"),
    )


def downgrade():
    op.drop_table("diagnosis")
    op.drop_table("tanda_vital")
