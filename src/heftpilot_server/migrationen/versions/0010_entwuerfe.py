"""Drafts and their approval; source of the contents per class; sign-in
code and session level.

MCP part M3a (entwurf-klassenverwaltung.md, „Klasse ohne Repo“): moderators
save checked transcriptions as drafts (`entwurf`) and approve them in the
browser. `klasse.quelle` says where a class's contents come from: 'git'
(class repo, imported as before) or 'db' (approved drafts; the import skips
the class). Sign-in (entwurf-elternkonten.md, decision 3): the mail has a
code besides the link (`anmeldelink.code_sha256`, tries counted); a link
opened in another browser signs in with `sitzung.stufe = 'eltern'`.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("klasse", sa.Column("quelle", sa.String(length=3), nullable=False,
                                      server_default="git"))
    op.create_table(
        "entwurf",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("pfad", sa.Text(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("basis_version", sa.Integer(), nullable=True),
        sa.Column("scans", JSONB(), nullable=True),
        sa.Column("hinweise", JSONB(), nullable=True),
        sa.Column("status", sa.String(length=11), nullable=False),
        sa.Column("erstellt_von", sa.Uuid(), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False),
        sa.Column("geaendert", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entschieden_von", sa.Uuid(), nullable=True),
        sa.Column("entschieden", sa.DateTime(timezone=True), nullable=True),
        sa.Column("kommentar", sa.Text(), nullable=True),
        sa.Column("ohne_zweite_pruefung", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.CheckConstraint("status in ('offen','freigegeben','verworfen')",
                           name="entwurf_status"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["erstellt_von"], ["person.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["entschieden_von"], ["person.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_entwurf_klasse_id", "entwurf", ["klasse_id"])
    op.add_column("anmeldelink", sa.Column("code_sha256", sa.String(length=64), nullable=True))
    op.add_column("anmeldelink", sa.Column("code_versuche", sa.Integer(), nullable=False,
                                           server_default="0"))
    op.add_column("sitzung", sa.Column("stufe", sa.String(length=6), nullable=False,
                                       server_default="voll"))


def downgrade():
    op.drop_column("sitzung", "stufe")
    op.drop_column("anmeldelink", "code_versuche")
    op.drop_column("anmeldelink", "code_sha256")
    op.drop_index("ix_entwurf_klasse_id", table_name="entwurf")
    op.drop_table("entwurf")
    op.drop_column("klasse", "quelle")
