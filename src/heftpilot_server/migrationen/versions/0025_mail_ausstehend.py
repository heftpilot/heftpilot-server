"""Approvals waiting for the mail "neue Inhalte" – several approvals in a
row make one mail.
"""
import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mail_ausstehend",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("schluessel", sa.Text(), nullable=False),
        sa.Column("wie", sa.String(length=10), nullable=False),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mail_ausstehend_klasse_id", "mail_ausstehend", ["klasse_id"])


def downgrade():
    op.drop_index("ix_mail_ausstehend_klasse_id", "mail_ausstehend")
    op.drop_table("mail_ausstehend")
