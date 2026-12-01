from alembic import op
import sqlalchemy as sa

revision = "9bad941f1e7c"
down_revision = "24c9b34cdb15"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("organisasi") as batch:
        batch.add_column(sa.Column("profil", sa.String(20), server_default="umum", nullable=False))
        batch.create_check_constraint("ck_organisasi_profil", "profil IN ('umum', 'praktik_mandiri', 'klinik')")
    for layanan in ("laboratorium", "radiologi", "farmasi"):
        op.add_column("lokasi", sa.Column(f"aktif_{layanan}", sa.Boolean()))


def downgrade() -> None:
    for layanan in ("farmasi", "radiologi", "laboratorium"):
        op.drop_column("lokasi", f"aktif_{layanan}")
    with op.batch_alter_table("organisasi") as batch:
        batch.drop_constraint("ck_organisasi_profil", type_="check")
        batch.drop_column("profil")
