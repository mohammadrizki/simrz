"""Simpan koreksi tanda vital dan diagnosis sebagai versi pengganti."""

from alembic import op
import sqlalchemy as sa

revision = "bb6d1014d182"
down_revision = "c6415ffc0cb5"
branch_labels = None
depends_on = None

TABLES = ("tanda_vital", "diagnosis")
PRIMARY_INDEX = "uq_diagnosis_utama_kunjungan"


def _primary_index(predicate):
    op.create_index(
        PRIMARY_INDEX, "diagnosis", ["kunjungan_id"], unique=True,
        sqlite_where=sa.text(predicate), postgresql_where=sa.text(predicate),
    )


def upgrade():
    op.drop_index(PRIMARY_INDEX, table_name="diagnosis")
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("digantikan_at", sa.DateTime(timezone=True)))
            batch.add_column(sa.Column("mengoreksi_id", sa.Integer))
            batch.add_column(sa.Column("alasan_koreksi", sa.String(250)))
            batch.create_unique_constraint(f"uq_{table}_id_kunjungan", ["id", "kunjungan_id"])
            batch.create_unique_constraint(f"uq_{table}_mengoreksi", ["mengoreksi_id"])
            batch.create_foreign_key(
                f"fk_{table}_koreksi_kunjungan", table, ["mengoreksi_id", "kunjungan_id"],
                ["id", "kunjungan_id"],
            )
    _primary_index("utama IS TRUE AND digantikan_at IS NULL")


def downgrade():
    connection = op.get_bind()
    for table in TABLES:
        record = sa.table(table, sa.column("mengoreksi_id"), sa.column("digantikan_at"))
        corrections = sa.select(sa.literal(1)).where(
            sa.or_(record.c.mengoreksi_id.is_not(None), record.c.digantikan_at.is_not(None))
        ).limit(1)
        if connection.scalar(corrections) is not None:
            raise RuntimeError("Downgrade would remove clinical correction history. Restore a compatible backup instead.")

    op.drop_index(PRIMARY_INDEX, table_name="diagnosis")
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_koreksi_kunjungan", type_="foreignkey")
            batch.drop_constraint(f"uq_{table}_mengoreksi", type_="unique")
            batch.drop_constraint(f"uq_{table}_id_kunjungan", type_="unique")
            batch.drop_column("alasan_koreksi")
            batch.drop_column("mengoreksi_id")
            batch.drop_column("digantikan_at")
    _primary_index("utama IS TRUE")
