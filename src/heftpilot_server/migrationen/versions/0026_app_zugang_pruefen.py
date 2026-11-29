"""App access checked by the server (nginx auth_request) instead of password
files: accesses without a person (the old ones by hand, imported into the
database) with a name and an end date.
"""
import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("app_zugang", "person_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column("app_zugang", sa.Column("bezeichnung", sa.Text(), nullable=True))
    op.add_column("app_zugang", sa.Column("gueltig_bis", sa.DateTime(timezone=True),
                                          nullable=True))


def downgrade():
    op.execute("DELETE FROM app_zugang WHERE person_id IS NULL")
    op.drop_column("app_zugang", "gueltig_bis")
    op.drop_column("app_zugang", "bezeichnung")
    op.alter_column("app_zugang", "person_id", existing_type=sa.Uuid(), nullable=False)
