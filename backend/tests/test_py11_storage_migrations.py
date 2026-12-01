"""Offline PostgreSQL compilation and real disposable SQLite migration cycles."""
from io import StringIO
from unittest.mock import Mock

from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from pydantic import SecretStr
import pytest
from sqlalchemy import create_engine, inspect

from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr import py11_db
from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py11_persistence_models import PY11Base
from app.modules.payer_preidr.py11_security import lock_dispute


def cfg(connection=None, output=None):
    result = Config('backend/alembic_py11.ini', output_buffer=output)
    if connection is not None:
        result.attributes['connection'] = connection
    return result


def test_migration_cycle_drift_and_canonical_preservation(tmp_path):
    engine = create_engine('sqlite:///' + (tmp_path/'migration.sqlite').as_posix(),
        execution_options={'schema_translate_map': {'public': None, 'pre_idr_payer': None}})
    with engine.begin() as connection:
        CanonicalBase.metadata.create_all(connection)
        connection.exec_driver_sql('CREATE TABLE unrelated_ledger (note TEXT)')
        connection.exec_driver_sql("INSERT INTO unrelated_ledger VALUES ('synthetic-preserved')")
        before = {name: inspect(connection).get_columns(name) for name in inspect(connection).get_table_names()}
        command.upgrade(cfg(connection), 'head')
        assert len(PY11Base.metadata.tables) == 8
        assert connection.exec_driver_sql('SELECT version_num FROM py11_alembic_version').scalar() == '20261126_01_py11_storage'
        command.check(cfg(connection))
        command.downgrade(cfg(connection), 'base')
        assert set(inspect(connection).get_table_names()) == {*before, 'py11_alembic_version'}
        for name, columns in before.items():
            assert [(c['name'],str(c['type'])) for c in inspect(connection).get_columns(name)] == [(c['name'],str(c['type'])) for c in columns]
        assert connection.exec_driver_sql('SELECT note FROM unrelated_ledger').scalar() == 'synthetic-preserved'
        command.upgrade(cfg(connection), 'head')
        command.check(cfg(connection))
    engine.dispose()


def test_postgresql_offline_ddl_owns_only_py11_objects():
    output = StringIO()
    command.upgrade(cfg(output=output), 'head', sql=True)
    ddl = output.getvalue()
    for parent in ('dispute_case','dispute_claim','dispute_line_item'):
        assert f'REFERENCES public.{parent}' in ddl
    assert 'CREATE TABLE public.' not in ddl and 'ALTER TABLE public.' not in ddl
    assert 'py07_' not in ddl and 'py08_' not in ddl and 'pre_idr_payer.disputes' not in ddl
    assert ddl.count('CREATE TRIGGER') == 14
    assert 'BEFORE TRUNCATE' in ddl and 'py11/dispute/' in ddl and 'py11_alembic_version' in ddl
    output = StringIO()
    command.downgrade(cfg(output=output), '20261126_01_py11_storage:base', sql=True)
    assert 'DROP TABLE pre_idr_payer.py11_assessments' in output.getvalue()


def test_migration_rejects_missing_parents_without_creating_agent_tables(tmp_path):
    engine = create_engine('sqlite:///' + (tmp_path/'empty.sqlite').as_posix())
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match='canonical parents'):
            command.upgrade(cfg(connection), 'head')
        connection.rollback()
        assert not set(table.name for table in PY11Base.metadata.tables.values()) & set(inspect(connection).get_table_names())
    engine.dispose()


def test_no_online_migration_engine_fallback():
    with pytest.raises(RuntimeError, match='injected isolated SQLite'):
        command.upgrade(cfg(), 'head')


def test_postgresql_online_migration_is_reserved_for_separate_approval():
    connection = Mock()
    connection.dialect.name = 'postgresql'
    with pytest.raises(RuntimeError, match='Stage 5C'):
        command.upgrade(cfg(connection), 'head')


@pytest.mark.parametrize('url', [None, 'sqlite:///:memory:',
    'postgresql://user:synthetic@remote/healthcare_dispute_db_1',
    'postgresql://user:synthetic@127.0.0.1:5433/py11_test',
    'postgresql://user:synthetic@127.0.0.1:5432/other',
    'postgresql://user:synthetic@127.0.0.1/healthcare_dispute_db_1?options=x',
    'postgresql://user:synthetic@127.0.0.1/healthcare_dispute_db_1?host=remote'])
def test_dedicated_route_rejects_unapproved_target_without_connecting(monkeypatch, url):
    monkeypatch.setattr(settings, 'py11_database_url', SecretStr(url) if url else None)
    connect = Mock(side_effect=AssertionError('must not connect'))
    monkeypatch.setattr(py11_db, 'create_engine', connect)
    with pytest.raises(HTTPException) as error:
        py11_db._configured_url()
    assert error.value.status_code == 503
    connect.assert_not_called()


def test_dedicated_route_accepts_only_explicit_current_target_without_connecting(monkeypatch):
    monkeypatch.setattr(settings, 'py11_database_url', SecretStr('postgresql://synthetic:synthetic@127.0.0.1:5432/healthcare_dispute_db_1'))
    assert py11_db._configured_url().drivername == 'postgresql+psycopg'


def test_postgres_writer_refuses_missing_grant_lock_trigger():
    session = Mock()
    session.get_bind.return_value.dialect.name = 'postgresql'
    session.execute.return_value.scalar.side_effect = ['read committed', False]
    with pytest.raises(HTTPException) as error:
        lock_dispute(session, '00000000-0000-0000-0000-000000000001')
    assert error.value.status_code == 503


def test_postgres_writer_refuses_wrong_isolation():
    session = Mock()
    session.get_bind.return_value.dialect.name = 'postgresql'
    session.execute.return_value.scalar.return_value = 'repeatable read'
    with pytest.raises(HTTPException):
        lock_dispute(session, '00000000-0000-0000-0000-000000000001')
