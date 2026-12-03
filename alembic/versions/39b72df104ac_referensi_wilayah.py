"""Simpan referensi wilayah dan kode pos dari snapshot Cahya DSN."""

from csv import DictReader
from gzip import open as gzip_open
from itertools import batched
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "39b72df104ac"
down_revision = "24cf12e78ab6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tabel = op.create_table(
        "referensi_wilayah",
        sa.Column("kode", sa.String(13), primary_key=True),
        sa.Column("kelurahan", sa.String(100), nullable=False),
        sa.Column("kecamatan", sa.String(100), nullable=False),
        sa.Column("kabupaten", sa.String(100), nullable=False),
        sa.Column("provinsi", sa.String(100), nullable=False),
        sa.Column("kode_pos", sa.String(5), nullable=False),
        sa.Column("kelurahan_cari", sa.String(200), nullable=False),
        sa.Column("kecamatan_cari", sa.String(200), nullable=False),
    )
    sumber = Path(__file__).resolve().parents[2] / "app" / "data" / "wilayah-indonesia.csv.gz"
    with gzip_open(sumber, "rt", encoding="utf-8", newline="") as file:
        for batch in batched(DictReader(file), 1000):
            for item in batch:
                item["kelurahan_cari"] = " ".join(item["kelurahan"].casefold().split())
                item["kecamatan_cari"] = " ".join(item["kecamatan"].casefold().split())
            op.bulk_insert(tabel, list(batch))

    op.create_index(
        "ix_referensi_wilayah_pencarian",
        "referensi_wilayah",
        ["kelurahan_cari", "kecamatan_cari"],
        postgresql_ops={
            "kelurahan_cari": "varchar_pattern_ops",
            "kecamatan_cari": "varchar_pattern_ops",
        },
    )


def downgrade() -> None:
    op.drop_table("referensi_wilayah")
