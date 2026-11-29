"""Notebook number of a document (`heft:` in the header, format 7); version
of the confirmation per scan.

Page numbers count per notebook: vocabulary book 2 starts at page 1 again.
Existing documents are in notebook 1. `original.zustimmung_fassung` keeps
which wording of the upload confirmation was agreed to (scans.ZUSTIMMUNGEN);
scans uploaded so far confirmed the version of 2026-10-11.
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("dokument", sa.Column("heft", sa.Integer(), nullable=False,
                                        server_default="1"))
    op.add_column("original", sa.Column("zustimmung_fassung", sa.String(length=10),
                                        nullable=True))
    op.execute("UPDATE original SET zustimmung_fassung = '2026-10-11' "
               "WHERE zustimmung IS NOT NULL")


def downgrade():
    op.drop_column("original", "zustimmung_fassung")
    op.drop_column("dokument", "heft")
