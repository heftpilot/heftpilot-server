"""Draft approved without a scan.

A photo attached in the chat of an AI program reaches only the model, never
the server, so a transcription could be approved with nothing in the scan
archive and nobody noticed. The draft page now shows it, takes the photos
right there, and approving without one needs a confirmation, recorded here.
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("entwurf", sa.Column("ohne_scan", sa.Boolean(), nullable=False,
                                       server_default="false"))


def downgrade():
    op.drop_column("entwurf", "ohne_scan")
