"""A % in the database password must not break Alembic (ConfigParser)."""
from alembic.config import Config

from heftpilot_server.cli import alembic_url


def test_prozent_im_passwort_ueberlebt_alembic():
    url = "postgresql+psycopg://heftpilot:ab%25cd%xy@localhost:5433/heftpilot"
    cfg = Config()
    cfg.set_main_option("sqlalchemy.url", alembic_url(url))
    assert cfg.get_main_option("sqlalchemy.url") == url
    assert alembic_url("ohne") == "ohne"


def test_pool_prueft_verbindungen_vor_gebrauch():
    """After a restart of PostgreSQL the API opens new connections itself
    instead of failing once per dead pooled connection (19.11.2026)."""
    from heftpilot_server import db
    try:
        assert db.engine("sqlite://").pool._pre_ping
    finally:
        db._engine = db._Sitzung = None
