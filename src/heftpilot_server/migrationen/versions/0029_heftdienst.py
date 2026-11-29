"""Heftdienst (entwurf-heftdienst.md, H1): duties per class, subject and
week, the subjects with duties per class, reminders per person.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dienst",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("fach_id", sa.String(40), nullable=False),
        sa.Column("jahr", sa.Integer(), nullable=False),
        sa.Column("woche", sa.Integer(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("eingetragen_von", sa.Uuid(), nullable=True),
        sa.Column("eingetragen", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("klasse_id", "fach_id", "jahr", "woche", name="dienst_eindeutig"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["eingetragen_von"], ["person.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_dienst_klasse_id", "dienst", ["klasse_id"])
    op.create_index("ix_dienst_person_id", "dienst", ["person_id"])
    op.add_column("klasse", sa.Column("heftdienst_faecher",
                                      sa.JSON().with_variant(JSONB(), "postgresql"),
                                      nullable=True))
    op.add_column("benachrichtigung", sa.Column("heftdienst", sa.Boolean(), nullable=False,
                                                server_default="true"))


def downgrade():
    op.drop_column("benachrichtigung", "heftdienst")
    op.drop_column("klasse", "heftdienst_faecher")
    op.drop_index("ix_dienst_person_id", "dienst")
    op.drop_index("ix_dienst_klasse_id", "dienst")
    op.drop_table("dienst")
