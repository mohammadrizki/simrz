"""Tambahkan master fasilitas dan lokasi untuk kunjungan."""

from alembic import op
import sqlalchemy as sa

revision = "d8ba6d6ce712"
down_revision = "7b21e180c4ab"
branch_labels = None
depends_on = None


def upgrade():
    organisasi = op.create_table(
        "organisasi",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("nama", sa.String(100), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_organisasi_tunggal"),
    )
    lokasi = op.create_table(
        "lokasi",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("organisasi_id", sa.Integer, sa.ForeignKey("organisasi.id"), nullable=False),
        sa.Column("kode", sa.String(30), nullable=False),
        sa.Column("nama", sa.String(100), nullable=False),
        sa.UniqueConstraint("kode", name="uq_lokasi_kode"),
    )
    op.create_table(
        "unit_layanan",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("lokasi_id", sa.Integer, sa.ForeignKey("lokasi.id"), nullable=False),
        sa.Column("kode", sa.String(30), nullable=False),
        sa.Column("nama", sa.String(100), nullable=False),
        sa.UniqueConstraint("lokasi_id", "kode", name="uq_unit_layanan_lokasi_kode"),
        sa.UniqueConstraint("id", "lokasi_id", name="uq_unit_layanan_id_lokasi"),
    )
    op.create_index("ix_unit_layanan_lokasi_id", "unit_layanan", ["lokasi_id"])
    penjamin = op.create_table(
        "penjamin",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kode", sa.String(30), nullable=False),
        sa.Column("nama", sa.String(100), nullable=False),
        sa.UniqueConstraint("kode", name="uq_penjamin_kode"),
    )
    op.bulk_insert(organisasi, [{"id": 1, "nama": "Fasilitas SIMRZ"}])
    op.bulk_insert(lokasi, [{"organisasi_id": 1, "kode": "UTAMA", "nama": "Lokasi Utama"}])
    op.execute(sa.text("""
        INSERT INTO unit_layanan (lokasi_id, kode, nama)
        SELECT id, 'UMUM', 'Poli Umum' FROM lokasi WHERE kode = 'UTAMA'
    """))
    op.bulk_insert(penjamin, [{"kode": "UMUM", "nama": "Umum"}])

    op.add_column("kunjungan", sa.Column("lokasi_id", sa.Integer))
    op.execute(sa.text("""
        UPDATE kunjungan SET lokasi_id = (SELECT id FROM lokasi WHERE kode = 'UTAMA')
    """))
    with op.batch_alter_table("kunjungan") as batch:
        batch.alter_column("lokasi_id", existing_type=sa.Integer, nullable=False)
        batch.add_column(sa.Column("unit_layanan_id", sa.Integer))
        batch.add_column(sa.Column("penjamin_id", sa.Integer))
        batch.create_foreign_key("fk_kunjungan_lokasi", "lokasi", ["lokasi_id"], ["id"])
        batch.create_foreign_key(
            "fk_kunjungan_unit_lokasi", "unit_layanan",
            ["unit_layanan_id", "lokasi_id"], ["id", "lokasi_id"],
        )
        batch.create_foreign_key("fk_kunjungan_penjamin", "penjamin", ["penjamin_id"], ["id"])
        batch.create_index("ix_kunjungan_lokasi_id", ["lokasi_id"])


def downgrade():
    with op.batch_alter_table("kunjungan") as batch:
        batch.drop_index("ix_kunjungan_lokasi_id")
        batch.drop_constraint("fk_kunjungan_penjamin", type_="foreignkey")
        batch.drop_constraint("fk_kunjungan_unit_lokasi", type_="foreignkey")
        batch.drop_constraint("fk_kunjungan_lokasi", type_="foreignkey")
        batch.drop_column("penjamin_id")
        batch.drop_column("unit_layanan_id")
        batch.drop_column("lokasi_id")
    op.drop_table("penjamin")
    op.drop_table("unit_layanan")
    op.drop_table("lokasi")
    op.drop_table("organisasi")
