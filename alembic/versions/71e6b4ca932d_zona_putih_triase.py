"""Izinkan zona putih untuk ATS 5."""

from alembic import op

revision = "71e6b4ca932d"
down_revision = "80c412db17fe"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_triase_prioritas", "triase", type_="check")
    op.create_check_constraint(
        "ck_triase_prioritas", "triase",
        "prioritas IN ('merah', 'oranye', 'kuning', 'hijau', 'biru', 'putih', 'hitam')",
    )


def downgrade():
    op.drop_constraint("ck_triase_prioritas", "triase", type_="check")
    # The previous constraint rejects downgrade if a white-zone record exists.
    op.create_check_constraint(
        "ck_triase_prioritas", "triase",
        "prioritas IN ('merah', 'oranye', 'kuning', 'hijau', 'biru', 'hitam')",
    )
