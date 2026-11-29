"""Media store per lasting class (medien.py, plan-medien): pictures, sounds
and short videos for cards, from Wikimedia Commons or made by moderators.
"""
import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ablagemedium",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("gruppe_id", sa.Uuid(), sa.ForeignKey("klassengruppe.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("fach_id", sa.String(40), sa.ForeignKey("fach.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("art", sa.String(5), nullable=False),
        sa.Column("ablage", sa.String(6), nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.Column("groesse", sa.BigInteger()),
        sa.Column("quelle", sa.Text(), nullable=False),
        sa.Column("herkunft", sa.String(7), nullable=False),
        sa.Column("commons", sa.Text()),
        sa.Column("stand", sa.String(10), nullable=False),
        sa.Column("fehler", sa.Text()),
        sa.Column("vorgemerkt_von", sa.Uuid(), sa.ForeignKey("person.id", ondelete="SET NULL")),
        sa.Column("vorgemerkt_am", sa.DateTime(timezone=True), nullable=False),
        sa.Column("geprueft_von", sa.Uuid(), sa.ForeignKey("person.id", ondelete="SET NULL")),
        sa.Column("geprueft_am", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("gruppe_id", "fach_id", "name", name="ablagemedium_name"),
        sa.CheckConstraint("art in ('bild','ton','video')", name="ablagemedium_art"),
        sa.CheckConstraint("ablage in ('paket','server')", name="ablagemedium_ablage"),
        sa.CheckConstraint("herkunft in ('commons','selbst','repo')",
                           name="ablagemedium_herkunft"),
        sa.CheckConstraint("stand in ('umwandeln','vorgemerkt','frei','fehler')",
                           name="ablagemedium_stand"))


def downgrade():
    op.drop_table("ablagemedium")
