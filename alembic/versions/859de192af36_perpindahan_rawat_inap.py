from alembic import op
import sqlalchemy as sa

revision = "859de192af36"
down_revision = "48a12e6bc115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "perpindahan_rawat_inap",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kunjungan_id", sa.Integer(), sa.ForeignKey("admisi_rawat_inap.kunjungan_id"), nullable=False),
        sa.Column("dari_tempat_tidur_id", sa.Integer(), sa.ForeignKey("tempat_tidur.id"), nullable=False),
        sa.Column("ke_tempat_tidur_id", sa.Integer(), sa.ForeignKey("tempat_tidur.id"), nullable=False),
        sa.Column("petugas_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("alasan", sa.String(250), nullable=False),
        sa.Column("dipindah_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("dari_tempat_tidur_id <> ke_tempat_tidur_id", name="ck_perpindahan_bed_berbeda"),
    )
    op.create_index("ix_perpindahan_rawat_inap_kunjungan", "perpindahan_rawat_inap", ["kunjungan_id", "id"])


def downgrade() -> None:
    op.drop_table("perpindahan_rawat_inap")
