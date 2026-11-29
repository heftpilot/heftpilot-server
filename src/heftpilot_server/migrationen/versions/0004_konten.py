"""Parent accounts: magic links, signed-in browsers, mail settings.

Plan step 18 (own family first). `anmeldelink` and `sitzung` keep tokens
as SHA-256 only. Everything about a person goes with it when the person is
deleted (ON DELETE CASCADE, also for `rollenzuweisung`). `person` gets
`erstellt` and `zuletzt_angemeldet`.

Generated against PostgreSQL 16 (heftpilot_test), then tidied: the foreign
key of rollenzuweisung keeps its name so downgrade works.
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

FK_ROLLE = "rollenzuweisung_person_id_fkey"


def upgrade():
    op.create_table(
        "anmeldelink",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("bindung_sha256", sa.String(length=64), nullable=False),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.Column("benutzt_am", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index("ix_anmeldelink_person_id", "anmeldelink", ["person_id"])
    op.create_table(
        "sitzung",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("browser", sa.Text(), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("zuletzt_genutzt", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_sha256"),
    )
    op.create_index("ix_sitzung_person_id", "sitzung", ["person_id"])
    op.create_table(
        "benachrichtigung",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("neue_inhalte", sa.Boolean(), server_default="true", nullable=False),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("person_id"),
    )
    op.add_column("person", sa.Column("erstellt", sa.DateTime(timezone=True),
                                      server_default=sa.text("now()"), nullable=False))
    op.add_column("person", sa.Column("zuletzt_angemeldet", sa.DateTime(timezone=True),
                                      nullable=True))
    op.drop_constraint(FK_ROLLE, "rollenzuweisung", type_="foreignkey")
    op.create_foreign_key(FK_ROLLE, "rollenzuweisung", "person", ["person_id"], ["id"],
                          ondelete="CASCADE")


def downgrade():
    op.drop_constraint(FK_ROLLE, "rollenzuweisung", type_="foreignkey")
    op.create_foreign_key(FK_ROLLE, "rollenzuweisung", "person", ["person_id"], ["id"])
    op.drop_column("person", "zuletzt_angemeldet")
    op.drop_column("person", "erstellt")
    op.drop_table("benachrichtigung")
    op.drop_index("ix_sitzung_person_id", table_name="sitzung")
    op.drop_table("sitzung")
    op.drop_index("ix_anmeldelink_person_id", table_name="anmeldelink")
    op.drop_table("anmeldelink")
