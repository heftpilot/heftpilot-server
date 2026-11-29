"""Survey before the crowdfunding (konzept-umfrage.md): anonymous answers
and, on a table of its own, the waiting list (mail with double opt-in).
"""
import sqlalchemy as sa
from alembic import op

from sqlalchemy.dialects.postgresql import JSONB

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "umfrage_antwort",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("umfrage", sa.String(20), nullable=False),
        sa.Column("tag", sa.Date(), nullable=False),
        sa.Column("rolle", sa.String(20), nullable=False),
        sa.Column("antworten", JSONB(), nullable=False))
    op.create_table(
        "warteliste",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("pilotklasse", sa.Boolean(), nullable=False),
        sa.Column("crowdfunding", sa.Boolean(), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("bestaetigt", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_table("warteliste")
    op.drop_table("umfrage_antwort")
