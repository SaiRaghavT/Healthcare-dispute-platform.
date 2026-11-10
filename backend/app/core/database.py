import os
from pathlib import Path
from threading import Lock

import psycopg2
from dotenv import load_dotenv
from psycopg2.pool import PoolError, ThreadedConnectionPool
from psycopg2.extras import register_uuid


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = PROJECT_ROOT / ".env"

load_dotenv(ENV_FILE)
register_uuid()

_pool: ThreadedConnectionPool | None = None
_pool_lock = Lock()


class _PooledConnection:
    def __init__(self, pool: ThreadedConnectionPool, connection):
        self._pool = pool
        self._connection = connection
        self._returned = False

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)

    def close(self):
        if self._returned:
            return
        self._returned = True
        discard = bool(self._connection.closed)
        if not discard:
            try:
                self._connection.rollback()
            except psycopg2.Error:
                discard = True
        self._pool.putconn(
            self._connection,
            close=discard or bool(self._connection.closed),
        )


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    with _pool_lock:
        if _pool is not None:
            return _pool

        required_settings = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
        missing_settings = [setting for setting in required_settings if not os.getenv(setting)]
        if missing_settings:
            raise RuntimeError(
                f"Missing database configuration: {', '.join(missing_settings)}"
            )

        try:
            min_connections = int(os.getenv("DB_POOL_MIN", "1"))
            max_connections = int(os.getenv("DB_POOL_MAX", "10"))
            if min_connections < 1 or max_connections < min_connections:
                raise ValueError
            _pool = ThreadedConnectionPool(
                min_connections,
                max_connections,
                host=os.getenv("DB_HOST"),
                port=int(os.getenv("DB_PORT")),
                dbname=os.getenv("DB_NAME"),
                user=os.getenv("DB_USER"),
                password=os.getenv("DB_PASSWORD"),
                connect_timeout=5,
            )
        except (psycopg2.Error, PoolError, ValueError) as exc:
            raise RuntimeError(
                "Unable to establish the PostgreSQL connection pool."
            ) from exc
        return _pool


def get_db_connection():
    """Borrow a thread-safe pooled PostgreSQL connection."""
    pool = _get_pool()
    try:
        return _PooledConnection(pool, pool.getconn())
    except (psycopg2.Error, PoolError) as exc:
        raise RuntimeError("Unable to borrow a PostgreSQL connection.") from exc


def close_db_pool() -> None:
    """Close all pooled connections during application shutdown."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None
