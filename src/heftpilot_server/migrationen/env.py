from alembic import context
from sqlalchemy import engine_from_config, pool

from heftpilot_server.models import Basis

from heftpilot_server.config import einstellungen

config = context.config
target_metadata = Basis.metadata
# URL from the CLI (heftpilot datenbank) or from the environment (alembic …)
if not config.get_main_option("sqlalchemy.url"):
    # % doubled for the ConfigParser (cli.alembic_url)
    config.set_main_option("sqlalchemy.url", einstellungen().datenbank.replace("%", "%%"))


def offline():
    context.configure(url=config.get_main_option("sqlalchemy.url"),
                      target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def online():
    engine = engine_from_config(config.get_section(config.config_ini_section, {}),
                                prefix="sqlalchemy.", poolclass=pool.NullPool)
    with engine.connect() as verbindung:
        context.configure(connection=verbindung, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    offline()
else:
    online()
