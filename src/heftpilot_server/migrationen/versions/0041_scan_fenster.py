"""Time window of an upload (plan-heftkalender.md, step K2): the lessons
of the subject its photos can come from – from the lesson after the last
covered one up to the day of the upload. And „Heft weiß ich nicht“: the
photo waits in the main notebook of the subject until a moderator (or the
AI while transcribing) confirms or moves it.
"""
import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("original", sa.Column("fenster_von", sa.Date(), nullable=True))
    op.add_column("original", sa.Column("fenster_bis", sa.Date(), nullable=True))
    op.add_column("original", sa.Column("heft_unklar", sa.Boolean(), nullable=False,
                                        server_default="false"))


def downgrade():
    op.drop_column("original", "heft_unklar")
    op.drop_column("original", "fenster_bis")
    op.drop_column("original", "fenster_von")
