"""Pages of scans, spots in a notebook, upload links.

MCP part M2b (entwurf-klassenverwaltung.md, „Dubletten beim Scannen“):
`heftstelle` is a page (vocabulary book) or a date (binder) of a notebook;
`scan_seite` is one page of a scan with its image, fingerprints and spot.
`upload_link`: short-lived links to upload scans without signing in (MCP
`upload_link`), SHA-256 only. Scans uploaded before get their pages with
`heftpilot scans seiten`.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "heftstelle",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("heft_id", sa.Uuid(), nullable=False),
        sa.Column("seite", sa.Integer(), nullable=True),
        sa.Column("datum", sa.Date(), nullable=True),
        sa.Column("angelegt", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.CheckConstraint("seite is not null or datum is not null",
                           name="heftstelle_seite_oder_datum"),
        sa.ForeignKeyConstraint(["heft_id"], ["heft.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("heft_id", "seite"),
        sa.UniqueConstraint("heft_id", "datum"),
    )
    op.create_table(
        "scan_seite",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("original_id", sa.Uuid(), nullable=False),
        sa.Column("nr", sa.Integer(), nullable=False),
        sa.Column("pfad", sa.Text(), nullable=False),
        sa.Column("breite", sa.Integer(), nullable=False),
        sa.Column("hoehe", sa.Integer(), nullable=False),
        sa.Column("hash", sa.String(length=16), nullable=False),
        sa.Column("streifen", JSONB(), nullable=False),
        sa.Column("tinte_unten", sa.Float(), nullable=False),
        sa.Column("heftstelle_id", sa.Uuid(), nullable=True),
        sa.Column("zugeordnet_von", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["original_id"], ["original.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["heftstelle_id"], ["heftstelle.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["zugeordnet_von"], ["person.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("original_id", "nr"),
    )
    op.create_index("ix_scan_seite_original_id", "scan_seite", ["original_id"])
    op.create_index("ix_scan_seite_heftstelle_id", "scan_seite", ["heftstelle_id"])
    op.create_table(
        "upload_link",
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("heft_id", sa.Uuid(), nullable=True),
        sa.Column("fach_id", sa.String(length=40), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["heft_id"], ["heft.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fach_id"], ["fach.id"]),
        sa.PrimaryKeyConstraint("token_sha256"),
    )
    op.create_index("ix_upload_link_person_id", "upload_link", ["person_id"])


def downgrade():
    op.drop_index("ix_upload_link_person_id", table_name="upload_link")
    op.drop_table("upload_link")
    op.drop_index("ix_scan_seite_heftstelle_id", table_name="scan_seite")
    op.drop_index("ix_scan_seite_original_id", table_name="scan_seite")
    op.drop_table("scan_seite")
    op.drop_table("heftstelle")
