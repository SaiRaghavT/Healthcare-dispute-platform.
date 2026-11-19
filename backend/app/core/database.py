import os
from collections.abc import Generator
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.base import Base


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = PROJECT_ROOT / ".env"

REQUIRED_DB_SETTINGS = (
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
)


@lru_cache(maxsize=1)
def get_database_url() -> URL:
    """Load application DB settings only when a database URL is requested.

    Importing API and schema modules no longer reads the repository .env or
    creates an application engine. Integration tests must use the separate
    explicit disposable target guard in tests/support/postgres_isolation.py.
    """
    load_dotenv(ENV_FILE)
    missing_settings = [
        setting
        for setting in REQUIRED_DB_SETTINGS
        if os.getenv(setting) is None or os.getenv(setting) == ""
    ]
    if missing_settings:
        raise RuntimeError(f"Missing database environment settings: {missing_settings}")

    return URL.create(
        drivername="postgresql+psycopg2",
        username=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT")),
        database=os.getenv("DB_NAME"),
    )


@lru_cache(maxsize=1)
def get_engine():
    """Create the shared application engine on first database use."""
    return create_engine(get_database_url(), pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_session_factory():
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def get_db() -> Generator[Session, None, None]:
    """Provide a database session and always close it."""
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


def __getattr__(name: str):
    if name == "engine":
        return get_engine()
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")

