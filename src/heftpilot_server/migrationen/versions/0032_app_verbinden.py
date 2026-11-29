"""Connect the app by QR code (entwurf-app-verbinden.md): one app access per
device instead of per family (with the device name), and the one-time codes
of the QR codes.
"""
import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("app_zugang_person", "app_zugang", type_="unique")
    op.create_index("ix_app_zugang_person_id", "app_zugang", ["person_id"])
    op.add_column("app_zugang", sa.Column("geraet", sa.String(40), nullable=True))
    op.create_table(
        "verbindungscode",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("klasse_id", sa.Uuid(), nullable=False),
        sa.Column("code_sha256", sa.String(64), nullable=False),
        sa.Column("geraet", sa.String(40), nullable=True),
        sa.Column("erstellt", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("gueltig_bis", sa.DateTime(timezone=True), nullable=False),
        sa.Column("benutzt_am", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["klasse_id"], ["klasse.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("code_sha256"),
    )
    op.create_index("ix_verbindungscode_person_id", "verbindungscode", ["person_id"])
    op.create_index("ix_verbindungscode_klasse_id", "verbindungscode", ["klasse_id"])


def downgrade():
    op.drop_index("ix_verbindungscode_klasse_id", "verbindungscode")
    op.drop_index("ix_verbindungscode_person_id", "verbindungscode")
    op.drop_table("verbindungscode")
    # back to one access per family: keep the newest device of each
    op.execute("DELETE FROM app_zugang a USING app_zugang b WHERE a.person_id = b.person_id "
               "AND a.gruppe_id = b.gruppe_id AND a.erstellt < b.erstellt")
    op.drop_column("app_zugang", "geraet")
    op.drop_index("ix_app_zugang_person_id", "app_zugang")
    op.create_unique_constraint("app_zugang_person", "app_zugang", ["person_id", "gruppe_id"])
