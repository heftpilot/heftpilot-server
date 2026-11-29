"""Teachers (plan step 20, entwurf-lehrkraft.md): Lehrauftrag with a start
and deleted with the account or the school year, class teacher
(Klassenleitung), invitations for teachers with their subjects, and per scan
whether the teacher of the subject may see it (default yes, also for the
scans uploaded before – decision 17.10.2026).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _lehrauftrag(ondelete):
    op.create_table(
        "lehrauftrag",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("fach_id", sa.String(40), nullable=False),
        *([sa.Column("seit", sa.DateTime(timezone=True), nullable=True)] if ondelete else []),
        sa.PrimaryKeyConstraint("person_id", "klasse_id", "fach_id"),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete=ondelete),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete=ondelete),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
    )


def upgrade():
    # never used so far (empty): new with ON DELETE CASCADE and a start
    op.drop_table("lehrauftrag")
    _lehrauftrag("CASCADE")
    op.create_table(
        "klassenleitung",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("seit", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("person_id", "klasse_id"),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
    )
    op.drop_constraint("einladung_rolle", "einladung", type_="check")
    op.create_check_constraint("einladung_rolle", "einladung",
                               "rolle in ('eltern','schueler','moderator','lehrkraft')")
    op.add_column("einladung", sa.Column("faecher", sa.JSON().with_variant(JSONB(), "postgresql"),
                                         nullable=True))
    op.add_column("einladung", sa.Column("klassenleitung", sa.Boolean(), nullable=False,
                                         server_default="false"))
    op.add_column("original", sa.Column("fuer_lehrkraft", sa.Boolean(), nullable=False,
                                        server_default="true"))


def downgrade():
    op.drop_column("original", "fuer_lehrkraft")
    op.drop_column("einladung", "klassenleitung")
    op.drop_column("einladung", "faecher")
    op.execute("DELETE FROM einladung WHERE rolle = 'lehrkraft'")
    op.drop_constraint("einladung_rolle", "einladung", type_="check")
    op.create_check_constraint("einladung_rolle", "einladung",
                               "rolle in ('eltern','schueler','moderator')")
    op.drop_table("klassenleitung")
    op.drop_table("lehrauftrag")
    _lehrauftrag(None)
