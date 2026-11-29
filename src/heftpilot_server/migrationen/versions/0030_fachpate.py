"""Heftdienst by subject (17.10.2026): a family takes a subject for the
whole school year (fachpate); a week row without a person means the
Fachpate gave this week back.
"""
import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "fachpate",
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("fach_id", sa.String(40), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("eingetragen_von", sa.Uuid(), nullable=True),
        sa.Column("seit", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("klasse_id", "fach_id"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["eingetragen_von"], ["person.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_fachpate_person_id", "fachpate", ["person_id"])
    op.alter_column("dienst", "person_id", existing_type=sa.Uuid(), nullable=True)


def downgrade():
    op.execute("DELETE FROM dienst WHERE person_id IS NULL")
    op.alter_column("dienst", "person_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_index("ix_fachpate_person_id", "fachpate")
    op.drop_table("fachpate")
