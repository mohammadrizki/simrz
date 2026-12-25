"""Catat spesimen, hasil terstruktur, notifikasi kritis dan target TAT."""
from alembic import op
import sqlalchemy as sa

revision = "b84d3f6a1920"
down_revision = "71e6b4ca932d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("lokasi", sa.Column("tat_laboratorium_menit", sa.Integer()))
    op.add_column("lokasi", sa.Column("panel_laboratorium", sa.JSON()))
    op.add_column("permintaan_penunjang", sa.Column("spesimen_status", sa.String(12)))
    op.add_column("permintaan_penunjang", sa.Column("riwayat_spesimen", sa.JSON()))
    op.add_column("permintaan_penunjang", sa.Column("spesimen_diterima_at", sa.DateTime(timezone=True)))
    op.add_column("permintaan_penunjang", sa.Column("tat_target_menit", sa.Integer()))
    op.add_column("permintaan_penunjang", sa.Column("hasil_terstruktur", sa.JSON()))
    op.add_column("permintaan_penunjang", sa.Column("kritis_terbuka", sa.Boolean()))
    op.add_column("permintaan_penunjang", sa.Column("notifikasi_kritis", sa.JSON()))


def downgrade():
    for nama in ("notifikasi_kritis", "kritis_terbuka", "hasil_terstruktur", "tat_target_menit",
                 "spesimen_diterima_at", "riwayat_spesimen", "spesimen_status"):
        op.drop_column("permintaan_penunjang", nama)
    op.drop_column("lokasi", "panel_laboratorium")
    op.drop_column("lokasi", "tat_laboratorium_menit")
