"""Independent fail-closed PY-13 PostgreSQL session dependency; no implicit DDL or fallback."""
from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from .config import settings
from .py07_security import api_error


def _configured_url():
    try:
        value = settings.py13_database_url
        if value is None:
            raise ValueError()
        url = make_url(value.get_secret_value())
        if (
            url.drivername not in {"postgresql", "postgresql+psycopg"}
            or url.host not in {"localhost", "127.0.0.1", "::1"}
            or url.port not in {None, 5432}
            or url.database != "healthcare_dispute_db_1"
            or not url.username
            or not url.username.strip()
            or url.query
        ):
            raise ValueError()
        return url.set(drivername="postgresql+psycopg")
    except Exception:
        raise api_error(503, "py13_database_unavailable", "Dedicated PY-13 storage is unavailable.") from None


@lru_cache(maxsize=2)
def _factory(url):
    return sessionmaker(
        bind=create_engine(
            url,
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"connect_timeout": 5},
        ),
        autoflush=False,
    )


def get_py13_db():
    session = None
    try:
        session = _factory(_configured_url())()
        if session.execute(text("SELECT current_database()")).scalar() != "healthcare_dispute_db_1":
            raise ValueError()
    except Exception:
        if session is not None:
            session.close()
        raise api_error(503, "py13_database_unavailable", "Dedicated PY-13 storage is unavailable.") from None
    try:
        yield session
    finally:
        session.close()
