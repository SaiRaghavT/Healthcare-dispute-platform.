"""Optional dedicated PY-08 engine; no shared/legacy fallback or automatic DDL."""
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .config import settings
from .py07_security import api_error

DATABASE = "healthcare_dispute_db_1"


def _configured_url():
    try:
        value = settings.py08_database_url
        if value is None:
            raise ValueError()
        url = make_url(value.get_secret_value())
        if (url.drivername not in {"postgresql", "postgresql+psycopg"}
                or url.host not in {"localhost", "127.0.0.1", "::1"}
                or url.port not in {None, 5432} or url.database != DATABASE
                or not url.username or not url.username.strip() or url.query):
            raise ValueError()
        return url.set(drivername="postgresql+psycopg")
    except (ValueError, TypeError, SQLAlchemyError):
        raise api_error(503, "py08_database_unavailable", "Dedicated PY-08 storage is unavailable.") from None


@lru_cache(maxsize=2)
def _session_factory(url):
    return sessionmaker(bind=create_engine(url, pool_pre_ping=True, hide_parameters=True,
        connect_args={"connect_timeout": 5}), autoflush=False, autocommit=False)


def get_py08_db():
    session = None
    try:
        session = _session_factory(_configured_url())()
        if session.execute(text("SELECT current_database()")).scalar() != DATABASE:
            raise ValueError()
    except (ValueError, TypeError, SQLAlchemyError):
        if session is not None:
            session.close()
        raise api_error(503, "py08_database_unavailable", "Dedicated PY-08 storage is unavailable.") from None
    try:
        yield session
    finally:
        session.close()
