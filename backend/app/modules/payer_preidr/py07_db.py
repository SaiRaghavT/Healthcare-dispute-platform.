"""Explicit PY-07 database routing; never falls back to the legacy engine."""
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .config import settings
from .py07_security import api_error


DATABASE = "healthcare_dispute_db_1"


def _unavailable():
    return api_error(503, "py07_database_unavailable", "PY-07 database is unavailable or not configured.")


def _configured_url(*, admin=False):
    try:
        value = settings.py07_grant_admin_database_url if admin else settings.py07_database_url
        if value is None:
            raise ValueError()
        url = make_url(value.get_secret_value())
        # This rollout authorizes only the named local development target.
        # Reject connection-string overrides (host/service/options/dbname).
        if (url.drivername not in {"postgresql", "postgresql+psycopg"}
                or url.host not in {"localhost", "127.0.0.1", "::1"}
                or url.port not in {None, 5432} or url.database != DATABASE
                or not url.username or not url.username.strip() or url.query):
            raise ValueError()
        return url.set(drivername="postgresql+psycopg")
    except (ValueError, TypeError, SQLAlchemyError):
        raise _unavailable() from None


@lru_cache(maxsize=2)
def _session_factory(url):
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True,
                           connect_args={"connect_timeout": 5})
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def open_py07_session(*, admin=False):
    """Open and verify a dedicated session, including the actual database name.

    Caller owns cleanup; FastAPI uses get_py07_db and governed execution uses
    the Session context manager. No schema creation or migration occurs here.
    """
    session = None
    try:
        session = _session_factory(_configured_url(admin=admin))()
        if session.execute(text("SELECT current_database()")).scalar() != DATABASE:
            raise _unavailable()
        return session
    except Exception as exc:
        if session is not None:
            session.close()
        if isinstance(exc, (SQLAlchemyError, ValueError, TypeError)):
            raise _unavailable() from None
        raise


def get_py07_db():
    session = open_py07_session()
    try:
        yield session
    finally:
        session.close()


def get_py07_admin_db():
    session = open_py07_session(admin=True)
    try:
        yield session
    finally:
        session.close()
