"""Stage 5B offline PostgreSQL DDL, disposable SQLite migration cycle, trigger, and py13_db safety tests."""
from __future__ import annotations

from datetime import datetime, timezone
from io import StringIO
from unittest.mock import Mock
from uuid import UUID

from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from pydantic import SecretStr
import pytest
from sqlalchemy import create_engine, inspect, text

from app.modules.payer_preidr import py13_db
from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py13_grant_audit import verify_grant_audit_event
from app.modules.payer_preidr.py13_persistence_models import PY13AuditEvent, PY13Base
from app.modules.payer_preidr.py13_security import lock_dispute


def cfg(connection=None, output=None) -> Config:
    result = Config("backend/alembic_py13.ini", output_buffer=output)
    if connection is not None:
        result.attributes["connection"] = connection
    return result


def test_migration_cycle_drift_and_canonical_preservation(tmp_path):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "py13_migration.sqlite").as_posix(),
        execution_options={"schema_translate_map": {"public": None, "pre_idr_payer": None}},
    )
    with engine.begin() as conn:
        CanonicalBase.metadata.create_all(conn)
        conn.exec_driver_sql("CREATE UNIQUE INDEX uq_test_claim_disp ON dispute_claim (dispute_claim_id, dispute_id)")
        conn.exec_driver_sql("CREATE UNIQUE INDEX uq_test_line_disp ON dispute_line_item (line_item_id, dispute_id)")
        conn.exec_driver_sql("CREATE TABLE unrelated_ledger (note TEXT)")
        conn.exec_driver_sql("INSERT INTO unrelated_ledger VALUES ('synthetic-preserved')")
        before = {name: inspect(conn).get_columns(name) for name in inspect(conn).get_table_names()}

        command.upgrade(cfg(conn), "head")
        assert len(PY13Base.metadata.tables) == 15
        assert conn.exec_driver_sql("SELECT version_num FROM py13_alembic_version").scalar() == "20261201_01_py13_storage"
        command.check(cfg(conn))

        command.downgrade(cfg(conn), "base")
        assert set(inspect(conn).get_table_names()) == {*before, "py13_alembic_version"}
        for name, cols in before.items():
            assert [(c["name"], str(c["type"])) for c in inspect(conn).get_columns(name)] == [
                (c["name"], str(c["type"])) for c in cols
            ]
        assert conn.exec_driver_sql("SELECT note FROM unrelated_ledger").scalar() == "synthetic-preserved"

        command.upgrade(cfg(conn), "head")
        command.check(cfg(conn))
    engine.dispose()


def test_sqlite_triggers_enforce_payer_ownership_member_immutability_and_grant_audit(tmp_path):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "py13_triggers.sqlite").as_posix(),
        execution_options={"schema_translate_map": {"public": None, "pre_idr_payer": None}},
    )
    org_payer = UUID("44444444-4444-4444-4444-444444444444").hex
    org_other = UUID("44444444-4444-4444-4444-444444444445").hex
    dispute_id = UUID("11111111-1111-1111-1111-111111111111").hex
    claim_id = UUID("22222222-2222-2222-2222-222222222222").hex
    line_id = UUID("33333333-3333-3333-3333-333333333331").hex
    assess_id = UUID("99999999-9999-9999-9999-999999999999").hex
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc).isoformat()

    with engine.begin() as conn:
        CanonicalBase.metadata.create_all(conn)
        conn.exec_driver_sql("CREATE UNIQUE INDEX uq_test_claim_disp ON dispute_claim (dispute_claim_id, dispute_id)")
        conn.exec_driver_sql("CREATE UNIQUE INDEX uq_test_line_disp ON dispute_line_item (line_item_id, dispute_id)")
        command.upgrade(cfg(conn), "head")
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        conn.execute(text("INSERT INTO organization VALUES (:id, 'Payer Co', 'PAYER', 1)"), {"id": org_payer})
        conn.execute(text("INSERT INTO organization VALUES (:id, 'Other Co', 'PAYER', 1)"), {"id": org_other})
        conn.execute(
            text("INSERT INTO dispute_case VALUES (:d, :org, NULL, 'PAYER', NULL, 'PAYER', 'test')"),
            {"d": dispute_id, "org": org_payer},
        )
        conn.execute(
            text("INSERT INTO dispute_claim VALUES (:c, :d, 'CLM-1', 'test')"),
            {"c": claim_id, "d": dispute_id},
        )
        conn.execute(
            text("INSERT INTO dispute_line_item VALUES (:l, :c, :d, 1, '2026-06-15', '99284', 'CPT', NULL, 100.00, 'USD', 'test')"),
            {"l": line_id, "c": claim_id, "d": dispute_id},
        )

        # Wrong payer organization aborted by trigger
        with pytest.raises(Exception, match="payer ownership mismatch"):
            conn.execute(
                text(
                    "INSERT INTO py13_assessments VALUES (:id, :d, :bad_org, :sk, 1, 'sub', :ts, 'UNKNOWN', 'UNKNOWN', NULL, 'UNCONFIGURED', NULL, 0, 1, :sk, '{}', '{}', :sk, :sk, :sk, NULL, NULL, NULL, NULL, '[]')"
                ),
                {"id": assess_id, "d": dispute_id, "bad_org": org_other, "sk": "a" * 64, "ts": now},
            )

        # Wrong line ownership aborted by trigger
        with pytest.raises(Exception, match="member ownership mismatch"):
            conn.execute(
                text(
                    "INSERT INTO py13_access_grants VALUES ('sub-1', :d, :org, :mk, 'assessment.read', :c, :bad_l, NULL, 'ASSESSOR', 'pol-1', :ts, 1)"
                ),
                {"d": dispute_id, "org": org_payer, "mk": "b" * 64, "c": claim_id, "bad_l": UUID(int=999).hex, "ts": now},
            )

        # Raw grant INSERT triggers immutable database grant audit row verifiable by verify_grant_audit_event
        conn.execute(
            text(
                "INSERT INTO py13_access_grants VALUES ('sub-1', :d, :org, :mk, 'assessment.read', :c, :l, NULL, 'ASSESSOR', 'pol-1', :ts, 1)"
            ),
            {"d": dispute_id, "org": org_payer, "mk": "b" * 64, "c": claim_id, "l": line_id, "ts": now},
        )
        raw_audit = conn.execute(text("SELECT id, dispute_id, assessment_id, review_id, queue_entry_id, revision, actor_reference, operation, occurred_at, payload_snapshot, payload_digest FROM py13_audit_events")).mappings().one()
        audit_obj = PY13AuditEvent(
            id=UUID(str(raw_audit["id"])),
            dispute_id=UUID(str(raw_audit["dispute_id"])),
            assessment_id=raw_audit["assessment_id"],
            review_id=raw_audit["review_id"],
            queue_entry_id=raw_audit["queue_entry_id"],
            revision=raw_audit["revision"],
            actor_reference=raw_audit["actor_reference"],
            operation=raw_audit["operation"],
            occurred_at=datetime.fromisoformat(raw_audit["occurred_at"]),
            payload_snapshot=raw_audit["payload_snapshot"],
            payload_digest=raw_audit["payload_digest"],
        )
        decoded = verify_grant_audit_event(audit_obj)
        assert decoded["action"] == "create"

        # Valid assessment row cannot be UPDATED or DELETED
        conn.execute(
            text(
                "INSERT INTO py13_assessments VALUES (:id, :d, :org, :sk, 1, 'sub', :ts, 'UNKNOWN', 'UNKNOWN', NULL, 'UNCONFIGURED', NULL, 0, 1, :sk, '{}', '{}', :sk, :sk, :sk, NULL, NULL, NULL, NULL, '[]')"
            ),
            {"id": assess_id, "d": dispute_id, "org": org_payer, "sk": "a" * 64, "ts": now},
        )
        with pytest.raises(Exception, match="immutable record"):
            conn.execute(text("UPDATE py13_assessments SET selection_status = 'SELECTED' WHERE id = :id"), {"id": assess_id})
        with pytest.raises(Exception, match="immutable record"):
            conn.execute(text("DELETE FROM py13_assessments WHERE id = :id"), {"id": assess_id})
    engine.dispose()


def test_postgresql_offline_ddl_owns_only_py13_objects():
    up_buf = StringIO()
    command.upgrade(cfg(output=up_buf), "head", sql=True)
    ddl = up_buf.getvalue()

    for parent in ("organization", "dispute_case", "dispute_claim", "dispute_line_item"):
        assert f"REFERENCES public.{parent}" in ddl
    for table in PY13Base.metadata.tables.values():
        assert f"CREATE TABLE pre_idr_payer.{table.name}" in ddl
    assert "CREATE TABLE public." not in ddl
    assert "ALTER TABLE public." not in ddl
    assert "py07_" not in ddl and "py08_" not in ddl and "py11_" not in ddl and "py12_" not in ddl
    assert "py13_validate_payer_ownership" in ddl
    assert "py13_validate_member" in ddl
    assert "py13_immutable_row" in ddl
    assert "py13_lock_grant_change" in ddl
    assert "py13_no_grant_truncate" in ddl
    assert "py13_audit_grant_change" in ddl
    assert "BEFORE TRUNCATE" in ddl
    assert "py13/dispute/" in ddl
    assert "py13_runtime" in ddl and "py13_grant_admin" in ddl
    assert "REVOKE ALL ON pre_idr_payer.py13_assessments FROM PUBLIC" in ddl
    assert "py13_alembic_version" in ddl

    down_buf = StringIO()
    command.downgrade(cfg(output=down_buf), "20261201_01_py13_storage:base", sql=True)
    down_ddl = down_buf.getvalue()
    assert "DROP TABLE pre_idr_payer.py13_assessments" in down_ddl
    assert "DROP FUNCTION pre_idr_payer.py13_validate_payer_ownership()" in down_ddl


def test_migration_and_db_reject_missing_parents_and_untrusted_pg_fallback(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + (tmp_path / "empty.sqlite").as_posix())
    with engine.connect() as conn:
        with pytest.raises(RuntimeError, match="canonical parent tables"):
            command.upgrade(cfg(conn), "head")
        conn.rollback()
        assert not {t.name for t in PY13Base.metadata.tables.values()} & set(inspect(conn).get_table_names())
    engine.dispose()

    with pytest.raises(RuntimeError, match="injected isolated SQLite"):
        command.upgrade(cfg(), "head")

    pg_conn = Mock()
    pg_conn.dialect.name = "postgresql"
    with pytest.raises(RuntimeError, match="Stage 5C"):
        command.upgrade(cfg(pg_conn), "head")

    monkeypatch.setattr(settings, "py13_database_url", SecretStr("postgresql://user:pass@localhost:5432/other_db"))
    with pytest.raises(HTTPException) as exc_info:
        next(py13_db.get_py13_db())
    assert exc_info.value.status_code == 503

    monkeypatch.setattr(settings, "py13_database_url", None)
    with pytest.raises(HTTPException) as exc_none:
        next(py13_db.get_py13_db())
    assert exc_none.value.status_code == 503

    bad_session = Mock()
    bad_session.get_bind.return_value.dialect.name = "postgresql"
    bad_session.execute.return_value.scalar.return_value = "serializable"
    with pytest.raises(HTTPException) as lock_exc:
        lock_dispute(bad_session, UUID("11111111-1111-1111-1111-111111111111"))
    assert lock_exc.value.status_code == 503
