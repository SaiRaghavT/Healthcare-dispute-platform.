"""Isolated SQLite migration execution and credential-free PostgreSQL compilation."""
from io import StringIO
from unittest.mock import Mock
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from pydantic import SecretStr
import pytest
from sqlalchemy import create_engine, inspect

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py08_persistence_models import PY08Base
from app.modules.payer_preidr import py08_db
from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.py08_security import lock_py08_dispute


def cfg(connection=None, output=None):
    result = Config("backend/alembic_py08.ini", output_buffer=output)
    if connection is not None:
        result.attributes["connection"] = connection
    return result


def test_isolated_migration_cycle_and_drift_preserve_existing_sources(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path/'py08_migration.sqlite').as_posix()}",
        execution_options={"schema_translate_map": {"public": None, "pre_idr_payer": None}})
    with engine.begin() as connection:
        CanonicalBase.metadata.create_all(connection)
        connection.exec_driver_sql("CREATE TABLE unrelated_ledger (note TEXT)")
        connection.exec_driver_sql("INSERT INTO unrelated_ledger VALUES ('synthetic-existing')")
        before = {name: [(c['name'], str(c['type'])) for c in inspect(connection).get_columns(name)]
                  for name in inspect(connection).get_table_names()}
        command.upgrade(cfg(connection), "head")
        command.check(cfg(connection))
        assert len([name for name in inspect(connection).get_table_names() if name.startswith('py08_')]) == 8
        assert connection.exec_driver_sql("SELECT version_num FROM py08_alembic_version").scalar() == "20261125_01_py08_storage"
        command.downgrade(cfg(connection), "base")
        assert set(inspect(connection).get_table_names()) == {*before, "py08_alembic_version"}
        for name, columns in before.items():
            assert [(c['name'], str(c['type'])) for c in inspect(connection).get_columns(name)] == columns
        assert connection.exec_driver_sql("SELECT note FROM unrelated_ledger").scalar() == "synthetic-existing"
        command.upgrade(cfg(connection), "head")
        command.check(cfg(connection))
    engine.dispose()


def test_migration_refuses_missing_canonical_parents(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path/'missing.sqlite').as_posix()}")
    with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="canonical parents"):
            command.upgrade(cfg(connection), "head")
        connection.rollback()
        assert not {table.name for table in PY08Base.metadata.tables.values()}.intersection(inspect(connection).get_table_names())
    engine.dispose()


def test_online_migration_has_no_configured_or_shared_engine_fallback():
    with pytest.raises(RuntimeError, match="injected isolated test connection"):
        command.upgrade(cfg(), "head")


def test_postgres_offline_ddl_owns_only_py08_objects_and_immutability_hooks():
    output = StringIO()
    command.upgrade(cfg(output=output), "head", sql=True)
    ddl = output.getvalue()
    assert "REFERENCES public.dispute_case" in ddl
    assert "REFERENCES public.dispute_claim" in ddl and "REFERENCES public.dispute_line_item" in ddl
    assert "CREATE TABLE public." not in ddl and "ALTER TABLE public." not in ddl
    assert "py07_" not in ddl and "pre_idr_payer.disputes" not in ddl
    assert ddl.count("CREATE TRIGGER") == 9
    assert "BEFORE TRUNCATE" in ddl and "py08/dispute/" in ddl


def test_runtime_models_never_reference_legacy_dispute_objects():
    targets = {fk.target_fullname for table in PY08Base.metadata.tables.values() for fk in table.foreign_keys}
    assert "public.dispute_case.dispute_id" in targets
    assert "public.dispute_claim.dispute_claim_id" in targets
    assert "public.dispute_line_item.line_item_id" in targets
    assert "pre_idr_payer.disputes.id" not in targets


@pytest.mark.parametrize("url", [None, "sqlite:///:memory:",
    "postgresql+psycopg://synthetic@unapproved.example:5432/healthcare_dispute_db_1",
    "postgresql+psycopg://synthetic@127.0.0.1:5433/healthcare_dispute_db_1",
    "postgresql+psycopg://synthetic@127.0.0.1:5432/other",
    "postgresql+psycopg://synthetic@127.0.0.1:5432/healthcare_dispute_db_1?host=other"])
def test_dedicated_routing_rejects_unapproved_targets_before_engine_creation(monkeypatch, url):
    monkeypatch.setattr(settings, "py08_database_url", SecretStr(url) if url is not None else None)
    factory = Mock()
    monkeypatch.setattr(py08_db, "_session_factory", factory)
    with pytest.raises(HTTPException) as exc:
        next(py08_db.get_py08_db())
    assert exc.value.status_code == 503
    factory.assert_not_called()


@pytest.mark.parametrize("actual", ["healthcare_dispute_db_1", "wrong_database"])
def test_session_identity_check_and_cleanup(monkeypatch, actual):
    monkeypatch.setattr(settings, "py08_database_url", SecretStr("postgresql://synthetic@127.0.0.1:5432/healthcare_dispute_db_1"))
    session = Mock()
    session.execute.return_value.scalar.return_value = actual
    monkeypatch.setattr(py08_db, "_session_factory", Mock(return_value=Mock(return_value=session)))
    dependency = py08_db.get_py08_db()
    if actual == "wrong_database":
        with pytest.raises(HTTPException):
            next(dependency)
    else:
        assert next(dependency) is session
        dependency.close()
    session.close.assert_called_once()


@pytest.mark.parametrize("isolation,installed", [("repeatable read", True), ("read committed", False)])
def test_postgres_write_lock_fails_closed_without_required_protocol(isolation, installed):
    session = Mock()
    session.get_bind.return_value.dialect.name = "postgresql"
    session.execute.side_effect = [Mock(scalar=lambda: isolation), Mock(scalar=lambda: installed)]
    with pytest.raises(HTTPException) as exc:
        lock_py08_dispute(session, uuid4())
    assert exc.value.status_code == 503


def test_postgres_lock_namespace_matches_grant_trigger():
    session = Mock()
    session.get_bind.return_value.dialect.name = "postgresql"
    session.execute.side_effect = [Mock(scalar=lambda: "read committed"), Mock(scalar=lambda: True), Mock(), Mock()]
    identifier = uuid4()
    lock_py08_dispute(session, identifier)
    assert session.execute.call_args.args[1] == {"key": f"py08/dispute/{identifier}"}
