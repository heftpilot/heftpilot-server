"""Reported cancellations (entwurf-stundenplan.md S2): a lesson of a day, or
the whole day, did not take place (art ausfall) or had nothing new to
photograph (art nichts) – no gap, no reminder for the Heftcrew.
"""
import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ausfall",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("tag", sa.Date(), nullable=False),
        sa.Column("fach_id", sa.String(40), nullable=True),
        sa.Column("art", sa.String(10), server_default="ausfall", nullable=False),
        sa.Column("gemeldet_von", sa.Uuid(), nullable=True),
        sa.Column("gemeldet", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
        sa.ForeignKeyConstraint(["gemeldet_von"], ["person.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("klasse_id", "tag", "fach_id", name="ausfall_eindeutig"),
        sa.CheckConstraint("art in ('ausfall','nichts')", name="ausfall_art"),
    )
    op.create_index("ix_ausfall_klasse_id", "ausfall", ["klasse_id"])
    op.create_index("ix_ausfall_gemeldet_von", "ausfall", ["gemeldet_von"])


def downgrade():
    op.drop_index("ix_ausfall_gemeldet_von", "ausfall")
    op.drop_index("ix_ausfall_klasse_id", "ausfall")
    op.drop_table("ausfall")
