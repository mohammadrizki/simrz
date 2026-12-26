"""Master parameter laboratorium dan urutan hasil."""

from alembic import op
import sqlalchemy as sa

revision = "b5ac32d4fe70"
down_revision = "b84d3f6a1920"
branch_labels = None
depends_on = None


def upgrade():
    master = op.create_table(
        "parameter_laboratorium",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kode", sa.String(40), nullable=False, unique=True),
        sa.Column("definisi", sa.JSON(), nullable=False),
        sa.Column("urutan", sa.Integer(), nullable=False),
        sa.CheckConstraint("urutan BETWEEN 1 AND 99999", name="ck_parameter_laboratorium_urutan"),
    )
    op.create_index("ix_parameter_laboratorium_urutan", "parameter_laboratorium", ["urutan", "kode"])
    lokasi = sa.table("lokasi", sa.column("id", sa.Integer()), sa.column("panel_laboratorium", sa.JSON()))
    db = op.get_bind()
    if op.get_context().as_sql:
        return
    for row in db.execute(sa.select(lokasi).where(lokasi.c.panel_laboratorium.is_not(None)).order_by(lokasi.c.id)).all():
        panel = row.panel_laboratorium or {}
        parameter = panel.get("parameter", [])
        for urutan, item in enumerate(parameter, start=1):
            kode = f"LAMA-{row.id}-{urutan}"
            db.execute(master.insert().values(kode=kode, definisi=item, urutan=urutan * 10))
            parameter[urutan - 1] = {"kode_master": kode}
        if parameter:
            db.execute(lokasi.update().where(lokasi.c.id == row.id).values(panel_laboratorium=panel))


def downgrade():
    lokasi = sa.table("lokasi", sa.column("id", sa.Integer()), sa.column("panel_laboratorium", sa.JSON()))
    master = sa.table("parameter_laboratorium", sa.column("kode", sa.String()), sa.column("definisi", sa.JSON()),
                      sa.column("urutan", sa.Integer()))
    db = op.get_bind()
    if not op.get_context().as_sql:
        parameter_master = {p.kode: p for p in db.execute(sa.select(master))}
        for row in db.execute(sa.select(lokasi).where(lokasi.c.panel_laboratorium.is_not(None))).all():
            panel = row.panel_laboratorium or {}
            resolved = []
            for posisi, item in enumerate(panel.get("parameter", []), start=1):
                if kode := item.get("kode_master"):
                    p = parameter_master[kode]
                    resolved.append((item.get("urutan", p.urutan), p.definisi))
                else:
                    resolved.append((posisi * 10, item))
            if resolved:
                panel["parameter"] = [item for _, item in sorted(resolved, key=lambda entry: entry[0])]
                db.execute(lokasi.update().where(lokasi.c.id == row.id).values(panel_laboratorium=panel))
    op.drop_table("parameter_laboratorium")
