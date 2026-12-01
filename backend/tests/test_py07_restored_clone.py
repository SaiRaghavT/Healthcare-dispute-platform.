"""Opt-in runtime checks on the verified Stage 8D-1 restored clone only.

No source records are printed or modified. Set PY07_RESTORED_CLONE_MANIFEST to
the protected manifest produced by backend/scripts/validate_py07_restored_clone.py.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
import json
import os
from pathlib import Path
import re
from threading import Barrier
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select, text, func
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.py07_db import get_py07_db
from app.modules.payer_preidr.main import app
from app.modules.payer_preidr.py07_api import py07_app
from py07_test_identity import create_access_token, configure_identity
from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine
from app.modules.payer_preidr.py07_execution_service import PY07ExecutionContext, execute_controlled_py07
from app.modules.payer_preidr import py07_persistence_service as storage
from app.modules.payer_preidr.py07_persistence_models import (
    PY07AccessGrant, PY07Assessment, PY07CandidateResult, PY07AssessmentHead,
    PY07Review, PY07ReviewRevision, PY07AuditEvent, PY07Idempotency,
)

PREFIX = "/api/v1/py07"


def check(condition, label):
    if not condition:
        raise AssertionError(label)


def private_failure(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            detail = str(exc) if type(exc) is AssertionError else type(exc).__name__
            pytest.fail(function.__name__ + ": " + detail, pytrace=False)
    return wrapped


@pytest.fixture(scope="module")
def clone():
    path = os.environ.get("PY07_RESTORED_CLONE_MANIFEST")
    if not path:
        pytest.skip("Requires an explicitly verified restored Stage 8D-1 clone.")
    metadata = json.loads(Path(path).read_text(encoding="utf-8"))
    database = metadata.get("clone", "")
    check(metadata.get("stage") == "PY07_8D1" and metadata.get("phase") == "upgraded", "verified_migrated_clone_required")
    check(bool(re.fullmatch(r"py07_8d1_clone_\d{14}_[a-f0-9]{8}", database)), "clone_name_required")
    synthetic = metadata.get("synthetic_fixtures", {})
    check(synthetic.get("status") == "ready" and synthetic.get("tag", "").startswith("SYNTH-PY07-8D1-"), "isolated_synthetic_fixtures_required")
    case, claim, line = (UUID(synthetic["ids"][name]) for name in ("case", "claim", "line"))
    url = make_url(settings.database_url)
    check(url.host in {"localhost", "127.0.0.1", "::1"}, "local_database_required")
    engine = create_engine(url.set(database=database), pool_pre_ping=True)

    @contextmanager
    def sessions():
        with Session(engine, autoflush=False) as session:
            check(session.execute(text("SELECT current_database()")).scalar() == database, "write_database_mismatch")
            yield session

    with sessions() as session:
        connection = session.connection()
        had_lock_hook = connection.exec_driver_sql("SELECT EXISTS(SELECT FROM pg_trigger WHERE tgname='py07_access_grants_lock')").scalar()
        if not had_lock_hook:
            connection.execute(text("SELECT set_config('py07_admin.target_database',:db,true)"), {"db": database})
            connection.exec_driver_sql(Path("backend/scripts/py07_admin/grant_lock.sql").read_text())
        row = session.execute(select(CanonicalDispute.dispute_id, CanonicalClaim.dispute_claim_id,
            CanonicalLine.line_item_id).select_from(CanonicalDispute)
            .join(CanonicalClaim, CanonicalClaim.dispute_id == CanonicalDispute.dispute_id)
            .join(CanonicalLine, (CanonicalLine.dispute_claim_id == CanonicalClaim.dispute_claim_id)
                                & (CanonicalLine.dispute_id == CanonicalDispute.dispute_id))
            .where(CanonicalDispute.dispute_id == case, CanonicalClaim.dispute_claim_id == claim,
                   CanonicalLine.line_item_id == line, CanonicalDispute.workflow_side == "PAYER",
                   CanonicalLine.service_date.is_not(None), CanonicalDispute.source_system == synthetic["tag"],
                   CanonicalClaim.source_system == synthetic["tag"], CanonicalLine.source_system == synthetic["tag"])).one_or_none()
        check(row is not None, "synthetic_claim_line_relationship_missing")
        patient = session.execute(text("SELECT patient_id,patient_reference FROM public.dispute_claim WHERE dispute_claim_id=:id"), {"id": claim}).one()
        check(patient[0] is None and patient[1] is None, "patient_data_forbidden_in_fixture")
        actor = "synthetic-stage8d1-" + uuid4().hex
        permissions = {"assessment.execute", "assessment.read", "review.create", "review.read", "review.start",
                       "review.observe", "review.request_information", "review.complete", "review.cancel"}
        for permission in permissions:
            session.add(PY07AccessGrant(subject_reference=actor, dispute_id=case, permission=permission,
                role="ASSESSOR" if permission.startswith("assessment.") else "SUPERVISOR",
                policy_reference="synthetic-stage8d1-policy", active=True, valid_until=datetime.now(timezone.utc) + timedelta(days=1)))
        session.commit()
    previous = dict(py07_app.dependency_overrides)
    old_secret = settings.jwt_secret
    from pytest import MonkeyPatch
    trust_patch=MonkeyPatch()
    configure_identity(trust_patch)
    settings.jwt_secret = "synthetic-stage8d1-test-signing-key-not-production"
    def dependency():
        with sessions() as session:
            yield session
    py07_app.dependency_overrides[get_py07_db] = dependency
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield {"engine": engine, "sessions": sessions, "database": database,
                   "case": case, "claim": claim, "line": line, "actor": actor, "client": client}
    finally:
        py07_app.dependency_overrides.clear(); py07_app.dependency_overrides.update(previous)
        settings.jwt_secret = old_secret
        trust_patch.undo()
        if not had_lock_hook:
            with sessions() as session:
                session.execute(text("DROP TRIGGER py07_access_grants_lock ON pre_idr_payer.py07_access_grants"))
                session.execute(text("DROP FUNCTION pre_idr_payer.py07_lock_grant_change()"))
                session.commit()
        engine.dispose()


def run(clone, *, request=None, body=None, key=None):
    request = request or {"dispute_id": str(clone["case"]), "assessment_id": uuid4(), "correlation_id": "stage8d1-" + uuid4().hex}
    body = body if body is not None else {"dispute_claim_id": clone["claim"], "line_item_id": clone["line"]}
    context = PY07ExecutionContext(token=create_access_token(clone["actor"]), session_factory=clone["sessions"],
                                    clock=lambda: datetime.now(timezone.utc))
    return execute_controlled_py07(request, mode="GOVERNED", submission=body, context=context, idempotency_key=key or uuid4().hex)


def totals(clone):
    with clone["sessions"]() as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in
            (PY07Assessment, PY07CandidateResult, PY07AssessmentHead, PY07Review, PY07ReviewRevision, PY07AuditEvent, PY07Idempotency))


def headers(clone, key=None, actor=None):
    return {"Authorization": "Bearer " + create_access_token(actor or clone["actor"]), "Idempotency-Key": key or uuid4().hex}


def transition(clone, review, *, action="START", key=None):
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import PY07HumanReviewPackage
    body = {"expected_revision": review["revision"], "expected_package_digest": review["package_digest"],
            "assessment_digest": PY07HumanReviewPackage.model_validate(review["package"]).assessment.digest,
            "action": action, "rationale": "Explicit synthetic clone validation action"}
    if action == "REQUEST_INFORMATION":
        body["disposition"] = "NEEDS_MORE_INFORMATION"
    elif action == "COMPLETE":
        body.update(disposition="REVIEW_RECORDED", evidence_references=["unverified-synthetic-artifact"])
    return clone["client"].post(f"{PREFIX}/reviews/{review['review_id']}/transitions", json=body, headers=headers(clone, key))


@private_failure
def test_01_canonical_assessment_candidate_and_pending_review_persist(clone):
    result = run(clone)
    check(result.persisted.assessment.dispute_claim_id == clone["claim"], "claim_not_preserved")
    check(result.persisted.assessment.line_item_id == clone["line"], "line_not_preserved")
    check(result.eligibility.assessment_status == "UNKNOWN", "false_eligibility_pass")
    check(result.candidate_pathways.status in {"UNKNOWN", "CONFLICT"}, "false_pathway_pass")
    check(result.persisted.review.package.state == "PENDING", "automatic_review_action")


@private_failure
def test_02_provenance_versions_and_snapshot_readback(clone):
    result = run(clone)
    facts = result.persisted.assessment.preparation.facts
    check(any(o.original.provenance.source_reference.startswith("public.dispute_line_item/") for f in facts for o in f.observations), "canonical_lineage_missing")
    check(bool(result.eligibility.ruleset_version), "ruleset_version_missing")
    response = clone["client"].get(f"{PREFIX}/assessments/{result.eligibility.assessment_id}", headers=headers(clone))
    check(response.status_code == 200 and response.json() == result.persisted.assessment.model_dump(mode="json"), "snapshot_readback_mismatch")


@private_failure
def test_03_missing_and_invalid_tokens_are_denied(clone):
    review = run(clone).persisted.review
    before = totals(clone)
    for supplied in ({}, {"Authorization": "Bearer synthetic-invalid"}):
        response = clone["client"].get(f"{PREFIX}/reviews/{review.review_id}", headers=supplied)
        check(response.status_code == 401, "authentication_not_enforced")
    check(totals(clone) == before, "unauthorized_side_effect")


@private_failure
def test_04_dispute_grants_and_body_identity_cannot_be_bypassed(clone):
    assessment = run(clone).persisted.assessment
    before = totals(clone)
    response = clone["client"].post(f"{PREFIX}/assessments/{assessment.assessment_id}/reviews", json={},
        headers=headers(clone, actor="synthetic-no-grants"))
    check(response.status_code == 403, "missing_grants_not_enforced")
    response = clone["client"].post(f"{PREFIX}/disputes/{clone['case']}/assessments",
        json={"actor_reference": clone["actor"]}, headers=headers(clone))
    check(response.status_code == 422 and totals(clone) == before, "body_identity_or_side_effect")


@private_failure
def test_05_workflow_retries_are_idempotent(clone):
    request = {"dispute_id": str(clone["case"]), "assessment_id": uuid4(), "correlation_id": uuid4().hex}
    key = uuid4().hex
    first = run(clone, request=request, key=key)
    before = totals(clone)
    check(run(clone, request=request, key=key) == first and totals(clone) == before, "duplicate_workflow")
    try:
        run(clone, request=request, body={"dispute_claim_id": clone["claim"]}, key=key)
        raise AssertionError("changed_retry_was_accepted")
    except HTTPException as exc:
        check(exc.status_code == 409 and totals(clone) == before, "changed_retry_not_conflicting")


@private_failure
def test_06_claim_and_line_heads_are_independent(clone):
    claim = run(clone, body={"dispute_claim_id": clone["claim"]})
    line = run(clone)
    check(transition(clone, claim.persisted.review.model_dump(mode="json")).status_code == 200, "claim_head_staled_by_line")
    check(transition(clone, line.persisted.review.model_dump(mode="json")).status_code == 200, "line_head_missing")


@private_failure
def test_07_transitions_never_fabricate_completion(clone):
    review = run(clone).persisted.review.model_dump(mode="json")
    started = transition(clone, review)
    check(started.status_code == 200, "start_failed")
    before = totals(clone)
    check(transition(clone, started.json(), action="COMPLETE").status_code == 503, "unverified_completion_allowed")
    check(totals(clone) == before, "completion_failure_not_atomic")
    requested = transition(clone, started.json(), action="REQUEST_INFORMATION")
    check(requested.status_code == 200 and requested.json()["package"]["state"] == "NEEDS_MORE_INFORMATION", "information_transition_failed")


@private_failure
def test_08_concurrent_review_updates_have_one_winner(clone):
    review = run(clone).persisted.review.model_dump(mode="json")
    barrier = Barrier(2)
    def send(_):
        barrier.wait(timeout=15)
        return transition(clone, review).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    check(sorted(results) == [200, 409], "concurrent_revision_not_enforced")


@private_failure
def test_09_concurrent_identical_retry_has_one_revision(clone):
    review = run(clone).persisted.review.model_dump(mode="json")
    before = totals(clone); key = uuid4().hex; barrier = Barrier(2)
    def send(_):
        barrier.wait(timeout=15)
        return transition(clone, review, key=key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    check(all(r.status_code == 200 for r in results) and results[0].json() == results[1].json(), "concurrent_replay_mismatch")
    after = totals(clone)
    check(after[4] == before[4] + 1 and after[5] == before[5] + 1, "duplicate_revision_or_audit")


@private_failure
def test_10_audit_failure_rolls_back_entire_workflow(clone, monkeypatch):
    before = totals(clone); original = storage._audit
    def fail(*args, **kwargs):
        if args[3] == "review.create":
            raise RuntimeError("Synthetic audit failure")
        return original(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_audit", fail)
        try:
            run(clone)
            raise AssertionError("audit_failure_was_accepted")
        except HTTPException as exc:
            check(exc.status_code == 500, "incorrect_rollback_error")
    check(totals(clone) == before, "partial_workflow_writes")


@private_failure
def test_11_immutable_tables_reject_update_and_delete(clone):
    run(clone)
    for model in (PY07Assessment, PY07CandidateResult, PY07ReviewRevision, PY07AuditEvent):
        table = model.__table__; column = next(iter(table.c))
        for statement in (table.update().values({column: column}), table.delete()):
            rejected = False
            with clone["sessions"]() as session:
                try:
                    session.execute(statement)
                except DBAPIError as exc:
                    rejected = getattr(exc.orig, "sqlstate", None) == "P0001"
                finally:
                    session.rollback()
            check(rejected, "immutable_trigger_not_enforced")


@private_failure
def test_12_canonical_parent_foreign_key_is_enforced(clone):
    before = totals(clone); rejected = False
    with clone["sessions"]() as session:
        session.add(PY07AccessGrant(subject_reference="synthetic-orphan", dispute_id=uuid4(), permission="assessment.read",
            role="ASSESSOR", policy_reference="synthetic-policy", active=True, valid_until=datetime.now(timezone.utc) + timedelta(days=1)))
        try:
            session.flush()
        except DBAPIError as exc:
            rejected = getattr(exc.orig, "sqlstate", None) == "23503"
        finally:
            session.rollback()
    check(rejected and totals(clone) == before, "canonical_foreign_key_not_enforced")
