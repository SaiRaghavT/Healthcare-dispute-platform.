from unittest.mock import Mock

from backend.app.core import database


def test_engine_is_cached_and_uses_shared_factory(monkeypatch):
    engine = object()
    create_engine = Mock(return_value=engine)
    monkeypatch.setattr(database, "get_database_url", lambda: "postgresql://test")
    monkeypatch.setattr(database, "create_engine", create_engine)
    database.get_engine.cache_clear()
    try:
        assert database.get_engine() is engine
        assert database.get_engine() is engine
        create_engine.assert_called_once_with("postgresql://test", pool_pre_ping=True)
    finally:
        database.get_engine.cache_clear()


def test_get_db_closes_session_after_request(monkeypatch):
    session = Mock()
    monkeypatch.setattr(database, "get_session_factory", lambda: lambda: session)

    dependency = database.get_db()
    assert next(dependency) is session
    try:
        next(dependency)
    except StopIteration:
        pass

    session.close.assert_called_once_with()


def test_session_factory_is_cached(monkeypatch):
    engine = object()
    factory = object()
    sessionmaker = Mock(return_value=factory)
    monkeypatch.setattr(database, "get_engine", lambda: engine)
    monkeypatch.setattr(database, "sessionmaker", sessionmaker)
    database.get_session_factory.cache_clear()
    try:
        assert database.get_session_factory() is factory
        assert database.get_session_factory() is factory
        sessionmaker.assert_called_once_with(
            bind=engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    finally:
        database.get_session_factory.cache_clear()
