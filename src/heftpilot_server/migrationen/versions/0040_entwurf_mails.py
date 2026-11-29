"""Mail to the other moderators when drafts wait for approval
(freigabe_mail.py) – on by default, switched off on the account page.
"""
import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("benachrichtigung", sa.Column("entwuerfe", sa.Boolean(), nullable=False,
                                                server_default="true"))


def downgrade():
    op.drop_column("benachrichtigung", "entwuerfe")
