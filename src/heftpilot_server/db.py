from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from heftpilot_server.config import einstellungen

_engine = None
_Sitzung = None


def engine(url: str | None = None):
    global _engine, _Sitzung
    if url is not None or _engine is None:
        # pre_ping: after a restart of PostgreSQL (e.g. an apt update) the
        # pooled connections are dead; check each one before use and open a
        # new one instead of answering „Internal Server Error“ (19.11.2026)
        _engine = create_engine(url or einstellungen().datenbank, future=True,
                                pool_pre_ping=True)
        _Sitzung = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def sitzung() -> Session:
    engine()
    return _Sitzung()


def sitzung_api() -> Iterator[Session]:
    """FastAPI dependency."""
    s = sitzung()
    try:
        yield s
    finally:
        s.close()
