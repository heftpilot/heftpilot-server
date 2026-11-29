"""Explanation videos per lasting class (videos.py, plan-fachkanaele):
channels per subject in order, the videos taken in with approvals, and what
YouTube said about a video id (oEmbed).
"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "fachkanal",
        sa.Column("gruppe_id", sa.Uuid(), sa.ForeignKey("klassengruppe.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("fach_id", sa.String(40), sa.ForeignKey("fach.id"), primary_key=True),
        sa.Column("rang", sa.SmallInteger(), primary_key=True),
        sa.Column("kanal", sa.Text(), nullable=False))
    op.create_table(
        "video",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("gruppe_id", sa.Uuid(), sa.ForeignKey("klassengruppe.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("fach_id", sa.String(40), sa.ForeignKey("fach.id"), nullable=False),
        sa.Column("youtube_id", sa.String(11), nullable=False),
        sa.Column("titel", sa.Text(), nullable=False),
        sa.Column("kanal", sa.Text(), nullable=False),
        sa.Column("thema", sa.Text(), nullable=False),
        sa.Column("jahrgang", sa.Integer()),
        sa.Column("geprueft_von", sa.Uuid(), sa.ForeignKey("person.id", ondelete="SET NULL")),
        sa.Column("geprueft_am", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("gruppe_id", "youtube_id", name="video_eindeutig"))
    op.create_table(
        "youtube_info",
        sa.Column("youtube_id", sa.String(11), primary_key=True),
        sa.Column("stand", sa.String(8), nullable=False),
        sa.Column("titel", sa.Text()),
        sa.Column("kanal", sa.Text()),
        sa.Column("abgefragt", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("stand in ('ok','fehlt','gesperrt')", name="youtube_info_stand"))


def downgrade():
    op.drop_table("youtube_info")
    op.drop_table("video")
    op.drop_table("fachkanal")
