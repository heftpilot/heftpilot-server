"""Topics of a notebook (step 3 of entwurf-themen.md, Format 9): numbered
like chapters in a book, entries belong to at most one.
"""
import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "thema",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("heft_id", sa.Uuid(), nullable=False),
        sa.Column("nummer", sa.String(length=20), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["heft_id"], ["heft.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_thema_heft_id", "thema", ["heft_id"])
    op.add_column("dokument", sa.Column("thema_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("dokument_thema_id_fkey", "dokument", "thema", ["thema_id"], ["id"],
                          ondelete="SET NULL")
    op.create_index("ix_dokument_thema_id", "dokument", ["thema_id"])


def downgrade():
    op.drop_index("ix_dokument_thema_id", "dokument")
    op.drop_constraint("dokument_thema_id_fkey", "dokument", type_="foreignkey")
    op.drop_column("dokument", "thema_id")
    op.drop_index("ix_thema_heft_id", "thema")
    op.drop_table("thema")
