"""Pages without anything to transcribe (lesson plan, exercise, already in
another entry): marked with a reason, they leave the work list.
"""
import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scan_seite", sa.Column("ohne_abschrift", sa.String(length=20), nullable=True))


def downgrade():
    op.drop_column("scan_seite", "ohne_abschrift")
