"""Form of address per person and invitation (anrede.py): 'du' or 'sie'.
Existing teachers (subject or class teacher) and open invitations of
teachers get 'sie'.
"""
import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    for tabelle in ("person", "einladung"):
        op.add_column(tabelle, sa.Column("anrede", sa.String(3), server_default="du",
                                         nullable=False))
        op.create_check_constraint(f"{tabelle}_anrede", tabelle, "anrede in ('du','sie')")
    op.execute("UPDATE person SET anrede = 'sie' WHERE id IN "
               "(SELECT person_id FROM lehrauftrag UNION SELECT person_id FROM klassenleitung)")
    op.execute("UPDATE einladung SET anrede = 'sie' WHERE rolle = 'lehrkraft'")


def downgrade():
    for tabelle in ("person", "einladung"):
        op.drop_constraint(f"{tabelle}_anrede", tabelle, type_="check")
        op.drop_column(tabelle, "anrede")
