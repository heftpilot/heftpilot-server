"""Occasions of moderators – topics and entries at the top of the app until
a date (entwurf-app-gliederung.md, S3).
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hervorhebung",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("anlass", sa.Text(), nullable=False),
        sa.Column("bis", sa.Date(), nullable=False),
        sa.Column("erstellt_von", sa.Uuid(), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["erstellt_von"], ["person.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_hervorhebung_klasse_id", "hervorhebung", ["klasse_id"])
    op.create_table(
        "hervorhebung_ziel",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hervorhebung_id", sa.Uuid(), nullable=False),
        sa.Column("thema_id", sa.Uuid(), nullable=True),
        sa.Column("dokument_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("(thema_id is null) <> (dokument_id is null)",
                           name="hervorhebung_ziel_eins"),
        sa.ForeignKeyConstraint(["hervorhebung_id"], ["hervorhebung.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["thema_id"], ["thema.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dokument_id"], ["dokument.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_hervorhebung_ziel_hervorhebung_id", "hervorhebung_ziel",
                    ["hervorhebung_id"])


def downgrade():
    op.drop_index("ix_hervorhebung_ziel_hervorhebung_id", "hervorhebung_ziel")
    op.drop_table("hervorhebung_ziel")
    op.drop_index("ix_hervorhebung_klasse_id", "hervorhebung")
    op.drop_table("hervorhebung")
