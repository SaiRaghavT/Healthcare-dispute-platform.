"""Safe-lock protocol units and opt-in checks on the verified disposable clone.

Set PY07_PRIVILEGE_CLONE_MANIFEST to the existing protected Stage 8D-1 manifest.
No roles are created or granted privileges. Canonical records are never changed.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from threading import Barrier, Event
import time
from unittest.mock import Mock
from uuid import UUID, uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.py07_locking import lock_dispute
from app.modules.payer_preidr.py07_security import require_permissions
from app.modules.payer_preidr import py07_persistence_service as storage
from app.modules.payer_preidr.py07_api_schemas import ExecuteAssessmentBody, TransitionReviewBody
from app.modules.payer_preidr.py07_persistence_models import (
    PY07AccessGrant, PY07Assessment, PY07CandidateResult, PY07AssessmentHead,
    PY07Review, PY07ReviewRevision, PY07AuditEvent, PY07Idempotency,
)


def test_sqlite_does_not_use_postgres_locks():
    session = Mock()
    session.get_bind.return_value.dialect.name = "sqlite"
    lock_dispute(session, uuid4())
    session.execute.assert_not_called()


def postgres_mock(isolation="read committed", installed=True):
    session = Mock()
    session.get_bind.return_value.dialect.name = "postgresql"
    session.execute.side_effect = [Mock(scalar=lambda: isolation), Mock(scalar=lambda: installed), Mock(), Mock()]
    return session


def test_lock_uses_canonical_uuid_and_transaction_namespace():
    session = postgres_mock()
    identifier = uuid4()
    lock_dispute(session, str(identifier).upper())
    sql, params = session.execute.call_args.args
    assert "pg_advisory_xact_lock" in str(sql)
    assert params == {"key": f"py07/dispute/{identifier}"}


@pytest.mark.parametrize("isolation", ["repeatable read", "serializable"])
def test_stale_snapshot_isolation_fails_closed(isolation):
    with pytest.raises(HTTPException) as error:
        lock_dispute(postgres_mock(isolation=isolation), uuid4())
    assert error.value.status_code == 503 and error.value.detail["code"] == "locking_unavailable"


def test_missing_grant_trigger_fails_closed():
    with pytest.raises(HTTPException) as error:
        lock_dispute(postgres_mock(installed=False), uuid4())
    assert error.value.status_code == 503


def test_prepared_roles_do_not_provision_logins_or_credentials():
    sql = Path("backend/scripts/py07_admin/roles.sql").read_text()
    assert "NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS" in sql
    assert "PASSWORD" not in sql and "CREATE USER" not in sql
    assert "current_database() = :'target_db'" in sql


def test_runtime_script_has_no_canonical_updates_or_grant_updates():
    sql = Path("backend/scripts/py07_admin/runtime_access.sql").read_text()
    assert "GRANT UPDATE (revision, package_digest, state)" in sql
    assert "GRANT UPDATE (assessment_id, assessment_digest)" in sql
    assert "ON ALL TABLES" not in sql
    assert "FROM py07_runtime, py07_grant_admin" in sql
    assert "has_any_column_privilege('py07_runtime',item,'UPDATE')" in sql


@pytest.fixture(scope="module")
def pgclone():
    path = os.environ.get("PY07_PRIVILEGE_CLONE_MANIFEST")
    if not path:
        pytest.skip("Requires explicitly selected verified clone; no shared database fallback.")
    from scripts.validate_py07_restored_clone import engine, guard, fingerprint, verify_migration, public_writes
    m = json.loads(Path(path).read_text())
    assert m["stage"] == "PY07_8D1" and m["phase"] in {"cycled", "upgraded"}
    assert m["synthetic_fixtures"]["status"] == "ready"
    database = m["clone"]
    db = engine(database)
    def checked():
        c = db.connect()
        try:
            guard(c, database, clone=True)
            c.exec_driver_sql("SET LOCAL lock_timeout='5s'")
            c.exec_driver_sql("SET LOCAL statement_timeout='15s'")
            return c
        except Exception:
            c.close()
            raise
    with checked() as c:
        verify_migration(c)
        before = fingerprint(c, include_data=False)
        names = [r["name"] for r in before["relations"]]
        writes = public_writes(c, names)
        assert not c.exec_driver_sql("SELECT EXISTS(SELECT FROM pg_trigger WHERE tgname='py07_access_grants_lock')").scalar()
    sql = Path("backend/scripts/py07_admin/grant_lock.sql").read_text()
    def install():
        with checked() as c:
            c.execute(text("SELECT set_config('py07_admin.target_database',:db,true)"), {"db": database})
            c.exec_driver_sql(sql)
            c.commit()
    install()
    ids = m["synthetic_fixtures"]["ids"]
    actor = "synthetic-safe-lock-" + uuid4().hex
    case, claim, line = (UUID(ids[k]) for k in ("case", "claim", "line"))
    with checked() as c, Session(bind=c, autoflush=False) as session:
        assert session.execute(text("SELECT source_system FROM public.dispute_case WHERE dispute_id=:id"), {"id": case}).scalar() == m["synthetic_fixtures"]["tag"]
        for permission in ("assessment.execute", "assessment.read", "review.create", "review.read", "review.start"):
            session.add(PY07AccessGrant(subject_reference=actor, dispute_id=case, permission=permission,
                role="ASSESSOR" if permission.startswith("assessment.") else "REVIEWER",
                policy_reference="synthetic-lock-policy", active=True,
                valid_until=datetime.now(timezone.utc) + timedelta(days=1)))
        session.flush()
        c.commit()
    fixture = dict(engine=db, checked=checked, actor=actor, case=case, claim=claim, line=line, install=install)
    try:
        yield fixture
    finally:
        with checked() as c:
            assert fingerprint(c, before["relations"], include_data=False)["schema_sha256"] == before["schema_sha256"]
            assert public_writes(c, names) == writes, "Unexpected canonical/public writes"
            c.exec_driver_sql("DROP TRIGGER py07_access_grants_lock ON pre_idr_payer.py07_access_grants")
            c.exec_driver_sql("DROP FUNCTION pre_idr_payer.py07_lock_grant_change()")
            c.commit()
        with checked() as c:
            verify_migration(c)
        db.dispose()


def run(pgclone, key=None, session=None):
    def execute(s):
        return storage.execute_assessment(s, pgclone["actor"], pgclone["case"],
            ExecuteAssessmentBody(dispute_claim_id=pgclone["claim"], line_item_id=pgclone["line"]),
            key or uuid4().hex, lambda: datetime.now(timezone.utc), prepare_review=True)
    if session is not None:
        return execute(session)
    with pgclone["checked"]() as c, Session(bind=c, autoflush=False) as s:
        result = execute(s)
        c.commit()
        return result


def totals(pgclone):
    with pgclone["checked"]() as c, Session(bind=c) as s:
        return tuple(s.scalar(select(func.count()).select_from(t)) for t in
            (PY07Assessment, PY07CandidateResult, PY07AssessmentHead, PY07Review,
             PY07ReviewRevision, PY07AuditEvent, PY07Idempotency))


def wait_for_lock(pgclone, pid):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with pgclone["checked"]() as c:
            if c.execute(text("SELECT EXISTS(SELECT FROM pg_locks WHERE pid=:pid AND locktype='advisory' AND NOT granted)"), {"pid": pid}).scalar():
                return
        time.sleep(.02)
    pytest.fail("Expected advisory wait was not observed")


def test_pg_assessment_and_pending_review_preserve_scope(pgclone):
    result = run(pgclone)
    assert result.assessment.dispute_claim_id == pgclone["claim"]
    assert result.assessment.line_item_id == pgclone["line"]
    assert result.assessment.eligibility.assessment_status == "UNKNOWN"
    assert result.review.package.state == "PENDING"


def test_pg_existing_read_only_role_can_authorize_without_update_rights(pgclone):
    with pgclone["checked"]() as c, Session(bind=c) as s:
        c.exec_driver_sql("SET LOCAL ROLE pg_read_all_data")
        grants = require_permissions(s, pgclone["actor"], pgclone["case"], {"assessment.execute"},
            now=datetime.now(timezone.utc), write=True)
        assert grants and grants[0].active
        for table in ("public.dispute_case", "public.dispute_claim", "public.dispute_line_item", "pre_idr_payer.py07_access_grants"):
            assert not c.execute(text("SELECT has_any_column_privilege(current_user,:t,'UPDATE')"), {"t": table}).scalar()
        assert not c.exec_driver_sql("SELECT has_table_privilege(current_user,'pre_idr_payer.py07_access_grants','INSERT')").scalar()


@pytest.mark.parametrize("table,column", [("public.dispute_case","dispute_id"), ("public.dispute_claim","dispute_id"),
    ("public.dispute_line_item","dispute_id"), ("pre_idr_payer.py07_access_grants","active")])
@pytest.mark.parametrize("operation", ["UPDATE", "DELETE"])
def test_pg_unauthorized_updates_are_denied_even_without_matching_rows(pgclone, table, column, operation):
    with pgclone["checked"]() as c:
        c.exec_driver_sql("SET LOCAL ROLE pg_read_all_data")
        with pytest.raises(DBAPIError) as error:
            sql = f"UPDATE {table} SET {column}={column} WHERE false" if operation == "UPDATE" else f"DELETE FROM {table} WHERE false"
            c.exec_driver_sql(sql)
        assert error.value.orig.sqlstate == "42501"


@pytest.mark.parametrize("finish", ["commit", "rollback"])
def test_pg_transaction_locks_release_on_completion(pgclone, finish):
    waiting = Event()
    worker_pid = []
    with pgclone["checked"]() as c, Session(bind=c) as s, ThreadPoolExecutor(max_workers=1) as pool:
        lock_dispute(s, pgclone["case"])
        def worker():
            with pgclone["checked"]() as other, Session(bind=other) as second:
                worker_pid.append(other.exec_driver_sql("SELECT pg_backend_pid()").scalar())
                waiting.set()
                lock_dispute(second, pgclone["case"])
                return True
        future = pool.submit(worker)
        try:
            assert waiting.wait(5)
            wait_for_lock(pgclone, worker_pid[0])
            getattr(c, finish)()
            assert future.result(timeout=5)
        finally:
            c.rollback()


def test_pg_different_dispute_lock_is_independent(pgclone):
    with pgclone["checked"]() as c, Session(bind=c) as s, ThreadPoolExecutor(max_workers=1) as pool:
        lock_dispute(s, pgclone["case"])
        def other():
            with pgclone["checked"]() as d, Session(bind=d) as second:
                lock_dispute(second, uuid4())
            return True
        assert pool.submit(other).result(timeout=5)


def test_pg_concurrent_retries_produce_one_assessment(pgclone):
    barrier = Barrier(2)
    key = uuid4().hex
    before = totals(pgclone)
    def send(_):
        barrier.wait(timeout=5)
        return run(pgclone, key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    assert results[0] == results[1]
    after = totals(pgclone)
    assert after[0] == before[0] + 1 and after[5] == before[5] + 2


def test_pg_concurrent_review_cas_has_one_winner(pgclone):
    result = run(pgclone)
    review = result.review
    body = TransitionReviewBody(action="START", expected_revision=review.revision,
        expected_package_digest=review.package_digest, assessment_digest=review.package.assessment.digest,
        rationale="Synthetic concurrency verification")
    barrier = Barrier(2)
    def send(_):
        with pgclone["checked"]() as c, Session(bind=c, autoflush=False) as s:
            barrier.wait(timeout=5)
            try:
                storage.transition_review(s, pgclone["actor"], review.review_id, body, uuid4().hex,
                    lambda: datetime.now(timezone.utc), None)
                c.commit()
                return 200
            except HTTPException as exc:
                return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, range(2))) == [200, 409]


@pytest.mark.parametrize("admin_first", [False, True])
def test_pg_grant_revocation_is_serialized(pgclone, admin_first):
    ready, pid = Event(), []
    def revoke(c, active):
        c.execute(update(PY07AccessGrant).where(PY07AccessGrant.subject_reference == pgclone["actor"],
            PY07AccessGrant.dispute_id == pgclone["case"], PY07AccessGrant.permission == "assessment.execute").values(active=active))
    try:
        with pgclone["checked"]() as c, Session(bind=c, autoflush=False) as s, ThreadPoolExecutor(max_workers=1) as pool:
            if admin_first:
                revoke(c, False)
            else:
                require_permissions(s, pgclone["actor"], pgclone["case"], {"assessment.execute"},
                    now=datetime.now(timezone.utc), write=True)
            def other():
                with pgclone["checked"]() as d, Session(bind=d, autoflush=False) as second:
                    pid.append(d.exec_driver_sql("SELECT pg_backend_pid()").scalar()); ready.set()
                    if admin_first:
                        with pytest.raises(HTTPException) as error:
                            run(pgclone, session=second)
                        return error.value.status_code
                    revoke(d, False); d.commit(); return 200
            future = pool.submit(other)
            try:
                assert ready.wait(5)
                wait_for_lock(pgclone, pid[0])
                if not admin_first:
                    result = run(pgclone, session=s)
                    assert result.assessment.eligibility.assessment_status == "UNKNOWN"
                c.commit()
                assert future.result(timeout=5) == (403 if admin_first else 200)
            finally:
                c.rollback()
        with pytest.raises(HTTPException) as error:
            run(pgclone)
        assert error.value.status_code == 403
    finally:
        with pgclone["checked"]() as c:
            revoke(c, True); c.commit()


def test_pg_processing_failure_rolls_back_snapshots_and_audits(pgclone, monkeypatch):
    before = totals(pgclone)
    monkeypatch.setattr(storage, "_audit", Mock(side_effect=RuntimeError("synthetic failure")))
    with pytest.raises(HTTPException) as error:
        run(pgclone)
    assert error.value.status_code == 500 and totals(pgclone) == before


@pytest.mark.parametrize("model,key", [(PY07Assessment,"id"), (PY07CandidateResult,"assessment_id"),
                                      (PY07AuditEvent,"id"), (PY07ReviewRevision,"review_id")])
def test_pg_immutable_records_reject_owner_updates(pgclone, model, key):
    run(pgclone)
    with pgclone["checked"]() as c:
        column = getattr(model, key)
        with pytest.raises(DBAPIError) as error:
            c.execute(update(model).values({key: column}))
        assert error.value.orig.sqlstate == "P0001"


def test_pg_missing_hook_fails_closed_and_ddl_rolls_back(pgclone):
    with pgclone["checked"]() as c, Session(bind=c) as s:
        c.exec_driver_sql("DROP TRIGGER py07_access_grants_lock ON pre_idr_payer.py07_access_grants")
        with pytest.raises(HTTPException) as error:
            require_permissions(s, pgclone["actor"], pgclone["case"], {"assessment.execute"},
                now=datetime.now(timezone.utc), write=True)
        assert error.value.status_code == 503
        c.rollback()


def test_pg_trigger_installation_is_idempotent(pgclone):
    pgclone["install"](); pgclone["install"]()
    with pgclone["checked"]() as c:
        assert c.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname='py07_access_grants_lock'").scalar() == 1
