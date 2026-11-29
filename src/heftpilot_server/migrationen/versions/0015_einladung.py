"""Invitations to a class (19a M4a): a moderator invites by mail; the
account comes into being only when the invited person accepts.
"""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "einladung",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gruppe_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("anzeigename", sa.Text(), nullable=False),
        sa.Column("rolle", sa.String(length=20), nullable=False),
        sa.Column("eingeladen_von", sa.Uuid(), nullable=True),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rolle in ('eltern','schueler','moderator')",
                           name="einladung_rolle"),
        sa.ForeignKeyConstraint(["gruppe_id"], ["klassengruppe.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["eingeladen_von"], ["person.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index("ix_einladung_gruppe_id", "einladung", ["gruppe_id"])


def downgrade():
    op.drop_index("ix_einladung_gruppe_id", "einladung")
    op.drop_table("einladung")
