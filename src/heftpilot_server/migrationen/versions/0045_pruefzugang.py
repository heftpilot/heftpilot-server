"""Review access: user name and password for the app review (one person
without mail, only in the demo class, limited in time).
"""
import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "pruefzugang",
        sa.Column("person_id", sa.Uuid(), sa.ForeignKey("person.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("benutzer", sa.String(40), nullable=False, unique=True),
        sa.Column("passwort_hash", sa.Text(), nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fehlversuche", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gesperrt_bis", sa.DateTime(timezone=True)),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("pruefzugang")
