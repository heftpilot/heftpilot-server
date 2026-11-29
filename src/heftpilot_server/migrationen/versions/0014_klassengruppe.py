"""The lasting class (Klassengruppe) – roles over all school years.

Step 19a, M4a.0 (entwurf-19a-mitglieder.md): a class is created once and
stays over the school years (5c → 6c); members and moderators belong to the
lasting class, the contents to the school year. Every existing school year
gets its own group, keyed by its folder (`gap-2026-27-5c`), and the roles
of parents, pupils and moderators move from the school year to the group.
A group can end (`archiviert_am`, e.g. primary school after year 4).
"""
import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

BEKANNT_ALT = ("(rolle = 'instanz_admin' and schule_id is null and klasse_id is null)"
               " or (rolle = 'schul_admin' and schule_id is not null)"
               " or (rolle in ('moderator','eltern','schueler') and klasse_id is not null)"
               " or rolle = 'lehrkraft'")
BEREICH_NEU = BEKANNT_ALT.replace("klasse_id", "gruppe_id")


def upgrade():
    op.create_table(
        "klassengruppe",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("schule_id", sa.Uuid(), sa.ForeignKey("schule.id"), nullable=True),
        sa.Column("kennung", sa.String(length=40), nullable=False),
        sa.Column("erstellt", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("archiviert_am", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kennung"),
    )
    # one group per existing school year, keyed by its folder
    op.execute("INSERT INTO klassengruppe (id, schule_id, kennung) "
               "SELECT gen_random_uuid(), schule_id, ordner FROM klasse")
    op.add_column("klasse", sa.Column("gruppe_id", sa.Uuid(), nullable=True))
    op.execute("UPDATE klasse SET gruppe_id = g.id FROM klassengruppe g "
               "WHERE g.kennung = klasse.ordner")
    op.alter_column("klasse", "gruppe_id", nullable=False)
    op.create_foreign_key("klasse_gruppe_id_fkey", "klasse", "klassengruppe",
                          ["gruppe_id"], ["id"])
    op.create_index("ix_klasse_gruppe_id", "klasse", ["gruppe_id"])

    # roles of the class move to its group
    op.add_column("rollenzuweisung", sa.Column("gruppe_id", sa.Uuid(), nullable=True))
    op.execute("UPDATE rollenzuweisung SET gruppe_id = k.gruppe_id FROM klasse k "
               "WHERE rollenzuweisung.klasse_id = k.id")
    op.drop_constraint("rolle_bereich", "rollenzuweisung", type_="check")
    op.drop_constraint("rollenzuweisung_eindeutig", "rollenzuweisung", type_="unique")
    op.drop_column("rollenzuweisung", "klasse_id")
    op.create_foreign_key("rollenzuweisung_gruppe_id_fkey", "rollenzuweisung",
                          "klassengruppe", ["gruppe_id"], ["id"])
    op.create_check_constraint("rolle_bereich", "rollenzuweisung", BEREICH_NEU)
    op.create_unique_constraint("rollenzuweisung_eindeutig", "rollenzuweisung",
                                ["person_id", "rolle", "schule_id", "gruppe_id"],
                                postgresql_nulls_not_distinct=True)


def downgrade():
    op.add_column("rollenzuweisung", sa.Column("klasse_id", sa.Uuid(),
                                               sa.ForeignKey("klasse.id"), nullable=True))
    # back to the first school year of each group
    op.execute("UPDATE rollenzuweisung SET klasse_id = k.id FROM klasse k "
               "JOIN klassengruppe g ON g.id = k.gruppe_id "
               "WHERE rollenzuweisung.gruppe_id = g.id AND k.ordner = g.kennung")
    op.drop_constraint("rolle_bereich", "rollenzuweisung", type_="check")
    op.drop_constraint("rollenzuweisung_eindeutig", "rollenzuweisung", type_="unique")
    op.drop_constraint("rollenzuweisung_gruppe_id_fkey", "rollenzuweisung", type_="foreignkey")
    op.drop_column("rollenzuweisung", "gruppe_id")
    op.create_check_constraint("rolle_bereich", "rollenzuweisung", BEKANNT_ALT)
    op.create_unique_constraint("rollenzuweisung_eindeutig", "rollenzuweisung",
                                ["person_id", "rolle", "schule_id", "klasse_id"],
                                postgresql_nulls_not_distinct=True)
    op.drop_index("ix_klasse_gruppe_id", "klasse")
    op.drop_constraint("klasse_gruppe_id_fkey", "klasse", type_="foreignkey")
    op.drop_column("klasse", "gruppe_id")
    op.drop_table("klassengruppe")
