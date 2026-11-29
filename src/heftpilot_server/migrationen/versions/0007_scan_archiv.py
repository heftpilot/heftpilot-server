"""Scan archive of a class: notebooks, scans on the server.

MCP part M2a (entwurf-klassenverwaltung.md). New table `heft` (notebook of
a class and subject); `original` gets the fields of an uploaded scan and
the storage 'server'. The same file counts once per class (SHA-256 of the
upload) instead of once overall.
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "heft",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("fach_id", sa.String(length=40), nullable=False),
        sa.Column("nummer", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("ordnung", sa.String(length=6), nullable=False),
        sa.Column("abgeschlossen", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("angelegt_von", sa.Uuid(), nullable=True),
        sa.Column("angelegt", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.CheckConstraint("ordnung in ('seite','datum')", name="heft_ordnung"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
        sa.ForeignKeyConstraint(["angelegt_von"], ["person.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("klasse_id", "fach_id", "nummer"),
    )
    op.drop_constraint("original_ablage", "original", type_="check")
    op.create_check_constraint("original_ablage", "original",
                               "ablage in ('nas','objekt','server')")
    op.drop_constraint("original_sha256_key", "original", type_="unique")
    for spalte in (
        sa.Column("heft_id", sa.Uuid(), nullable=True),
        sa.Column("sha256_upload", sa.String(length=64), nullable=True),
        sa.Column("mime", sa.String(length=40), nullable=True),
        sa.Column("groesse", sa.BigInteger(), nullable=True),
        sa.Column("seiten", sa.Integer(), nullable=True),
        sa.Column("hochgeladen_von", sa.Uuid(), nullable=True),
        sa.Column("hochgeladen", sa.DateTime(timezone=True), nullable=True),
        sa.Column("zustimmung", sa.DateTime(timezone=True), nullable=True),
        sa.Column("gesperrt", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("gesperrt_von", sa.Uuid(), nullable=True),
    ):
        op.add_column("original", spalte)
    op.create_foreign_key("original_heft_id_fkey", "original", "heft", ["heft_id"], ["id"])
    op.create_foreign_key("original_hochgeladen_von_fkey", "original", "person",
                          ["hochgeladen_von"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("original_gesperrt_von_fkey", "original", "person",
                          ["gesperrt_von"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("original_klasse_id_sha256_upload_key", "original",
                                ["klasse_id", "sha256_upload"])
    op.create_index("ix_original_klasse_id", "original", ["klasse_id"])


def downgrade():
    op.drop_index("ix_original_klasse_id", table_name="original")
    op.drop_constraint("original_klasse_id_sha256_upload_key", "original", type_="unique")
    for fk in ("original_gesperrt_von_fkey", "original_hochgeladen_von_fkey",
               "original_heft_id_fkey"):
        op.drop_constraint(fk, "original", type_="foreignkey")
    for spalte in ("gesperrt_von", "gesperrt", "zustimmung", "hochgeladen", "hochgeladen_von",
                   "seiten", "groesse", "mime", "sha256_upload", "heft_id"):
        op.drop_column("original", spalte)
    op.execute("DELETE FROM original WHERE ablage = 'server'")
    op.create_unique_constraint("original_sha256_key", "original", ["sha256"])
    op.drop_constraint("original_ablage", "original", type_="check")
    op.create_check_constraint("original_ablage", "original", "ablage in ('nas','objekt')")
    op.drop_table("heft")
