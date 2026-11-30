"""Lengkapi identitas dan data sosial pasien."""

from alembic import op
import sqlalchemy as sa

revision = "4c194f1b8a73"
down_revision = "e4f73ad901ec"
branch_labels = None
depends_on = None

FIELDS = {
    "dasar_identitas": sa.String(20),
    "instansi_pengantar": sa.String(150),
    "nomor_surat_pengantar": sa.String(100),
    "tanggal_lahir": sa.Date(),
    "jenis_kelamin": sa.String(20),
    "alamat": sa.String(250),
    "telepon": sa.String(30),
    "nama_kontak": sa.String(150),
    "hubungan_kontak": sa.String(50),
    "telepon_kontak": sa.String(30),
    "agama": sa.String(80),
    "pekerjaan": sa.String(100),
    "pendidikan": sa.String(100),
    "status_perkawinan": sa.String(50),
}


def upgrade():
    for nama, tipe in FIELDS.items():
        op.add_column("pasien", sa.Column(nama, tipe, nullable=True))


def downgrade():
    for nama in reversed(FIELDS):
        op.drop_column("pasien", nama)
