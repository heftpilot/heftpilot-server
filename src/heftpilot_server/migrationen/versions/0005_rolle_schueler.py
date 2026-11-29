"""Role `schueler`: pupils from 16, per class, like parents.

They may consent themselves (Art. 8 GDPR); the operator confirms the age
when creating the account, no birth date is stored. Only the two checks of
rollenzuweisung change.
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

ALT_BEKANNT = "rolle in ('instanz_admin','schul_admin','lehrkraft','moderator','eltern')"
NEU_BEKANNT = ("rolle in ('instanz_admin','schul_admin','lehrkraft','moderator','eltern',"
               "'schueler')")
BEREICH = ("(rolle = 'instanz_admin' and schule_id is null and klasse_id is null)"
           " or (rolle = 'schul_admin' and schule_id is not null)"
           " or (rolle in ({klasse}) and klasse_id is not null)"
           " or rolle = 'lehrkraft'")


def _setzen(bekannt: str, klassenrollen: str):
    op.drop_constraint("rolle_bekannt", "rollenzuweisung", type_="check")
    op.drop_constraint("rolle_bereich", "rollenzuweisung", type_="check")
    op.create_check_constraint("rolle_bekannt", "rollenzuweisung", bekannt)
    op.create_check_constraint("rolle_bereich", "rollenzuweisung",
                               BEREICH.format(klasse=klassenrollen))


def upgrade():
    _setzen(NEU_BEKANNT, "'moderator','eltern','schueler'")


def downgrade():
    op.execute("delete from rollenzuweisung where rolle = 'schueler'")
    _setzen(ALT_BEKANNT, "'moderator','eltern'")
