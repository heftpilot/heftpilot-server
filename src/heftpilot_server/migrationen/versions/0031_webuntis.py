"""WebUntis timetable per class (entwurf-heftdienst.md S1): the secret iCal
address, when it was read last and its error, and the lessons read (day,
start, subject, cancelled – nothing else).
"""
import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("klasse", sa.Column("webuntis_ical", sa.Text(), nullable=True))
    op.add_column("klasse", sa.Column("webuntis_stand", sa.DateTime(timezone=True),
                                      nullable=True))
    op.add_column("klasse", sa.Column("webuntis_fehler", sa.Text(), nullable=True))
    op.create_table(
        "stunde",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("tag", sa.Date(), nullable=False),
        sa.Column("beginn", sa.String(5), nullable=False),
        sa.Column("fach_id", sa.String(40), nullable=False),
        sa.Column("entfaellt", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
    )
    op.create_index("ix_stunde_klasse_id", "stunde", ["klasse_id"])


def downgrade():
    op.drop_index("ix_stunde_klasse_id", "stunde")
    op.drop_table("stunde")
    op.drop_column("klasse", "webuntis_fehler")
    op.drop_column("klasse", "webuntis_stand")
    op.drop_column("klasse", "webuntis_ical")
