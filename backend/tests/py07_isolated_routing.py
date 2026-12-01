"""Explicit test-process routing; never imported by application configuration.

The operator must independently verify cluster isolation before using this
factory. An allowlisted URL alone cannot prove a separate cluster exists.
"""
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


HOST = "127.0.0.1"
PORT = 5433
DATABASE = "py07_stage8e5_test"


def isolated_url(value):
    """Accept exactly the reviewed synthetic target, with no libpq overrides."""
    try:
        url = make_url(value)
        if (url.drivername not in {"postgresql", "postgresql+psycopg"}
                or url.host != HOST or url.port != PORT or url.database != DATABASE
                or not url.username or not url.username.strip() or url.query):
            raise ValueError()
        return url.set(drivername="postgresql+psycopg")
    except Exception:
        raise ValueError("Unapproved isolated PY-07 test target") from None


class IsolatedSessionFactory:
    """Inject into PY07ExecutionContext or test-process API dependencies only.

    Construct separately for approved runtime and grant-admin login URLs. No
    environment settings, production caches, credentials or roles are changed.
    The caller closes sessions and disposes this factory after the test run.
    """

    def __init__(self, url):
        self._url = isolated_url(url)
        self._engine = create_engine(
            self._url, pool_pre_ping=True, hide_parameters=True,
            connect_args={"connect_timeout": 5},
        )
        self._sessions = sessionmaker(bind=self._engine, autoflush=False, autocommit=False)

    def __call__(self):
        session = self._sessions()
        try:
            identity = session.execute(text("""
                SELECT current_database(), inet_server_addr()::text,
                       inet_server_port(), current_user, session_user,
                       rolsuper, rolcreatedb, rolcreaterole, rolreplication,
                       rolbypassrls
                FROM pg_roles WHERE rolname = current_user
            """)).one()
            if (tuple(identity[:5]) != (
                    DATABASE, HOST, PORT, self._url.username, self._url.username)
                    or any(identity[5:])):
                raise ValueError("Unexpected isolated PostgreSQL identity")
            return session
        except Exception:
            session.close()
            raise RuntimeError("Isolated PY-07 test connection rejected") from None

    def dispose(self):
        self._engine.dispose()
