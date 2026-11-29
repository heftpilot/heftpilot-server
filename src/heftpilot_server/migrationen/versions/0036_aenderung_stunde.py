"""One-off changes of a day (entwurf-stundenplan.md S2): a report may name
one lesson (stunde, optional) and may be a substitution (art vertretung –
the gap stays, with a hint; who substitutes is not stored).
"""
import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ausfall", sa.Column("stunde", sa.SmallInteger(), nullable=True))
    op.drop_constraint("ausfall_eindeutig", "ausfall", type_="unique")
    op.create_unique_constraint("ausfall_eindeutig", "ausfall",
                                ["klasse_id", "tag", "fach_id", "stunde"])
    op.drop_constraint("ausfall_art", "ausfall", type_="check")
    op.create_check_constraint("ausfall_art", "ausfall", "art in ('ausfall','nichts','vertretung')")


def downgrade():
    op.execute("DELETE FROM ausfall WHERE art = 'vertretung' OR stunde IS NOT NULL")
    op.drop_constraint("ausfall_art", "ausfall", type_="check")
    op.create_check_constraint("ausfall_art", "ausfall", "art in ('ausfall','nichts')")
    op.drop_constraint("ausfall_eindeutig", "ausfall", type_="unique")
    op.create_unique_constraint("ausfall_eindeutig", "ausfall", ["klasse_id", "tag", "fach_id"])
    op.drop_column("ausfall", "stunde")
