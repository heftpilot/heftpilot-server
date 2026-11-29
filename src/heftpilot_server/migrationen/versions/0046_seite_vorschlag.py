"""The page number given when uploading (optional): a suggestion for
assigning a photo in a notebook by page number, like datum_vorschlag.
"""
import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("original", sa.Column("seite_vorschlag", sa.SmallInteger(), nullable=True))


def downgrade():
    op.drop_column("original", "seite_vorschlag")
