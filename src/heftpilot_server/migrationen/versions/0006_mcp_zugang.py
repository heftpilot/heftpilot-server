"""MCP access for moderators: OAuth clients, requests, connections, codes, tokens.

Plan step 19c (entwurf-klassenverwaltung.md). Heftpilot is its own OAuth
authorization server for the MCP endpoint; codes and tokens are stored as
SHA-256 only. A connection goes with its person (ON DELETE CASCADE), codes
and tokens with their connection.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _zeit(name: str, jetzt: bool = False) -> sa.Column:
    if jetzt:
        return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"),
                         nullable=False)
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def upgrade():
    op.create_table(
        "oauth_client",
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("daten", JSONB(), nullable=False),
        _zeit("erstellt", jetzt=True),
        sa.PrimaryKeyConstraint("client_id"),
    )
    op.create_table(
        "oauth_anfrage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("daten", JSONB(), nullable=False),
        _zeit("gueltig_bis"),
        sa.ForeignKeyConstraint(["client_id"], ["oauth_client.client_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_table(
        "mcp_verbindung",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("scopes", sa.Text(), nullable=False),
        _zeit("erstellt", jetzt=True),
        _zeit("zuletzt_genutzt", jetzt=True),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["oauth_client.client_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mcp_verbindung_person_id", "mcp_verbindung", ["person_id"])
    op.create_table(
        "oauth_code",
        sa.Column("code_sha256", sa.String(length=64), nullable=False),
        sa.Column("verbindung_id", sa.Uuid(), nullable=False),
        sa.Column("daten", JSONB(), nullable=False),
        _zeit("gueltig_bis"),
        sa.ForeignKeyConstraint(["verbindung_id"], ["mcp_verbindung.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("code_sha256"),
    )
    op.create_table(
        "oauth_token",
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("verbindung_id", sa.Uuid(), nullable=False),
        sa.Column("art", sa.String(length=10), nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        _zeit("gueltig_bis"),
        sa.CheckConstraint("art in ('zugriff','erneuern')", name="oauth_token_art"),
        sa.ForeignKeyConstraint(["verbindung_id"], ["mcp_verbindung.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("token_sha256"),
    )
    op.create_index("ix_oauth_token_verbindung_id", "oauth_token", ["verbindung_id"])


def downgrade():
    op.drop_index("ix_oauth_token_verbindung_id", table_name="oauth_token")
    op.drop_table("oauth_token")
    op.drop_table("oauth_code")
    op.drop_index("ix_mcp_verbindung_person_id", table_name="mcp_verbindung")
    op.drop_table("mcp_verbindung")
    op.drop_table("oauth_anfrage")
    op.drop_table("oauth_client")
