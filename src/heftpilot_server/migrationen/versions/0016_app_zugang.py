"""App access per family (19a M4b): user and password hash per person and
lasting class, written by the server into the password file nginx reads.
"""
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_zugang",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("gruppe_id", sa.Uuid(), nullable=False),
        sa.Column("benutzer", sa.String(length=24), nullable=False),
        sa.Column("passwort_hash", sa.Text(), nullable=False),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["gruppe_id"], ["klassengruppe.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("person_id", "gruppe_id", name="app_zugang_person"),
        sa.UniqueConstraint("gruppe_id", "benutzer", name="app_zugang_benutzer"),
    )
    op.create_index("ix_app_zugang_gruppe_id", "app_zugang", ["gruppe_id"])


def downgrade():
    op.drop_index("ix_app_zugang_gruppe_id", "app_zugang")
    op.drop_table("app_zugang")
