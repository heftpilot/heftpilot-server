"""Class: text of klasse.md and the last imported commit.

`rumpf_markdown` keeps the text below the header of klasse.md (title,
timetable as a table), so `heftpilot export` gives the file back – the
timetable in `stundenplan` is JSONB and does not keep the column order.
`letzter_import_commit`: the import refuses a repo state older than this,
otherwise an old clone would turn the contents back.

Both nullable: filled by the next import.
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("klasse", sa.Column("rumpf_markdown", sa.Text(), nullable=True))
    op.add_column("klasse", sa.Column("letzter_import_commit", sa.String(40), nullable=True))


def downgrade():
    op.drop_column("klasse", "letzter_import_commit")
    op.drop_column("klasse", "rumpf_markdown")
