"""Actual API/transaction tests on a migrated, synthetic SQLite database only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone, date
from threading import Barrier
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, func, select, text, update, delete
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.py08_api import py08_app, get_py08_clock, get_py08_source_provider, get_py08_policy_provider
from app.modules.payer_preidr.py08_db import get_py08_db
from app.modules.payer_preidr.py08_persistence_models import (
    PY08Assessment, PY08AssessmentHead, PY08AuditEvent, PY08DeadlineResult, PY08EventSnapshot,
    PY08Idempotency, PY08AccessGrant,
)
from app.modules.payer_preidr.py08_persistence_service import DeadlineSourceSnapshot, DeadlineRuntimePolicy, scope_key
from app.modules.payer_preidr.py07_canonical_models import CanonicalClaim, CanonicalLine, CanonicalDocument, CanonicalDispute
from app.modules.payer_preidr.agents.py08_deadline_compliance.lifecycle_schemas import DeadlineMilestone
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import DeadlineRuleRegistry, CalendarRegistry, restore_snapshot, snapshot_digest
from test_py07_secure_api import api_db, CASE, OTHER_CASE, ACTOR, headers
from test_py07_canonical_alignment import claim_id, line_id
from test_py08_rule_governance import environment, NOW

PREFIX = "/api/v1/py08"
MODELS = (PY08Assessment, PY08DeadlineResult, PY08EventSnapshot, PY08AssessmentHead, PY08AuditEvent, PY08Idempotency)


def body(**changes):
    return dict(claim_id=str(claim_id()), line_id=str(line_id()), negotiation_cycle_id="synthetic-cycle", **changes)


def counts(engine):
    with Session(engine) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in MODELS)


def grant(engine, *, actor=ACTOR, claim=None, line=None, cycle="synthetic-cycle", permission=None):
    claim, line = claim or claim_id(), line or line_id()
    with Session(engine) as session:
        for capability in ([permission] if permission else ("deadline.assess", "deadline.read", "deadline.monitor")):
            session.add(PY08AccessGrant(subject_reference=actor, dispute_id=CASE, claim_id=claim, line_id=line,
                cycle_id=cycle, scope_key=scope_key(claim, line, cycle), permission=capability, role="ASSESSOR",
                policy_reference="synthetic-stage5b-policy", valid_until=NOW + timedelta(days=365), active=True))
        session.commit()


@pytest.fixture
def deadline_api(api_db):
    client, engine = api_db
    with engine.begin() as connection:
        cfg = Config("backend/alembic_py08.ini")
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")
        command.check(cfg)
    grant(engine)
    previous = dict(py08_app.dependency_overrides)
    def sessions():
        with Session(engine, autoflush=False) as session:
            yield session
    py08_app.dependency_overrides[get_py08_db] = sessions
    py08_app.dependency_overrides[get_py08_clock] = lambda: lambda: NOW
    try:
        yield client, engine
    finally:
        py08_app.dependency_overrides.clear()
        py08_app.dependency_overrides.update(previous)


def assess(client, key="deadline-1", data=None, actor=ACTOR):
    return client.post(f"{PREFIX}/disputes/{CASE}/assessments", json=data or body(), headers=headers(key, actor))


def monitor(client, **params):
    return client.get(f"{PREFIX}/disputes/{CASE}/deadlines", headers=headers(), params={
        "claim_id": str(claim_id()), "line_id": str(line_id()), "negotiation_cycle_id": "synthetic-cycle", **params})


def install_sources_and_policy(*, completion=None, completeness=True, conflicting=False, mode="business_days"):
    _, bundle, calendar, context = environment(mode=mode)
    def policy(scope, now):
        return DeadlineRuntimePolicy(replace(context, evaluation_at=now), DeadlineRuleRegistry(bundles=(bundle,)),
            CalendarRegistry(calendars=(calendar,)), (DeadlineMilestone(milestone_id="synthetic-submission",
                rule_id=bundle.rules[0].rule.rule_id, completion_event_type="idr_submission_date"),))
    def sources(session, scope, now):
        events = [dict(record_id="synthetic-start", scope=scope, event_type="open_negotiation_start_date",
            event_date=date(2026, 11, 10), source_system="synthetic", source_reference="synthetic-start-source",
            evidence_references=["synthetic-start-proof"])]
        if conflicting:
            events.append({**events[0], "record_id": "synthetic-conflict", "event_date": date(2026, 11, 11)})
        if completion:
            events.append(dict(record_id="synthetic-submission", scope=scope, event_type="idr_submission_date",
                event_date=completion, source_system="synthetic", source_reference="synthetic-submission-source",
                evidence_references=["synthetic-submission-proof"]))
        return DeadlineSourceSnapshot(scope=scope, negotiation_events=events,
            coverage=[dict(source=source, status="available", complete=completeness, covered_through=now,
                source_reference=f"synthetic-{source}-snapshot", evidence_references=[f"synthetic-{source}-proof"])
                for source in ("negotiation", "payment")], jurisdiction_context={"state": "CA"},
            plan_context={"market": "synthetic-plan"})
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: sources
    py08_app.dependency_overrides[get_py08_policy_provider] = lambda: policy


def test_default_inactive_policy_persists_unknown_with_scoped_snapshots(deadline_api):
    client, engine = deadline_api
    result = assess(client)
    assert result.status_code == 201, result.text
    payload = result.json()
    assert payload["assessment"]["overall_assessment_status"] == "UNKNOWN"
    assert payload["lifecycle"]["overall_status"] == "UNKNOWN"
    assert counts(engine) == (1, 1, 1, 1, 1, 1)
    fetched = client.get(f"{PREFIX}/assessments/{payload['assessment_id']}", headers=headers())
    assert fetched.status_code == 200 and fetched.json() == payload
    with Session(engine) as session:
        retained = session.get(PY08EventSnapshot, UUID(payload["assessment_id"]))
        prepared, lifecycle = restore_snapshot(retained.preparation_snapshot), restore_snapshot(retained.lifecycle_snapshot)
        assert snapshot_digest((prepared, lifecycle)) == retained.payload_digest
        assert prepared["scope"]["claim_id"] == claim_id()
    assert monitor(client).json()[0]["status"] == "UNKNOWN"


def test_approved_governance_retains_calendar_rule_and_event_provenance(deadline_api):
    client, engine = deadline_api
    install_sources_and_policy()
    result = assess(client)
    assert result.status_code == 201, result.text
    payload = result.json()
    assert payload["assessment"]["deadline_results"][0]["calculated_due_date"] == "2026-11-13"
    assert payload["lifecycle"]["results"][0]["calendar_versions"] == [{"calendar_id": "synthetic-calendar", "version": "v1"}]
    with Session(engine) as session:
        stored = session.get(PY08Assessment, UUID(payload["assessment_id"]))
        assert restore_snapshot(stored.governance_snapshot)["selection_status"] == "SELECTED"
        event_row = session.get(PY08EventSnapshot, stored.id)
        assert "synthetic-start-proof" in event_row.preparation_snapshot
    monitored = monitor(client).json()[0]
    assert monitored["status"] == "UPCOMING" and monitored["rule_version"] == "fixture-v1"


@pytest.mark.parametrize("date_string,status", [("2026-11-12T12:00:00+00:00", "UPCOMING"),
    ("2026-11-13T12:00:00+00:00", "DUE"), ("2026-11-14T12:00:00+00:00", "OVERDUE"),
    ("2026-11-14T07:30:00+00:00", "DUE"), ("2026-11-14T08:30:00+00:00", "OVERDUE")])
def test_monitoring_is_read_only_and_uses_stored_governing_timezone(deadline_api, date_string, status):
    client, engine = deadline_api
    install_sources_and_policy()
    assert assess(client).status_code == 201
    before = counts(engine)
    py08_app.dependency_overrides[get_py08_clock] = lambda: lambda: datetime.fromisoformat(date_string)
    result = monitor(client)
    assert result.status_code == 200, result.text
    assert result.json()[0]["status"] == status
    assert result.json()[0]["lifecycle_status"] == "PENDING"  # No new missed/completion event inferred.
    assert result.json()[0]["requires_refresh"]
    assert counts(engine) == before
    assert len(monitor(client, status=status).json()) == 1
    assert monitor(client, status="COMPLETED").json() == []


@pytest.mark.parametrize("completion,lifecycle", [(date(2026, 11, 12), "MET"), (date(2026, 11, 14), "MISSED")])
def test_monitoring_distinguishes_completed_on_time_and_late(deadline_api, completion, lifecycle):
    client, _ = deadline_api
    py08_app.dependency_overrides[get_py08_clock] = lambda: lambda: datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
    install_sources_and_policy(completion=completion)
    result = assess(client)
    assert result.status_code == 201, result.text
    item = monitor(client).json()[0]
    assert item["status"] == "COMPLETED" and item["lifecycle_status"] == lifecycle
    assert item["completed_date"] == completion.isoformat()
    if lifecycle == "MISSED":
        assert item["human_review_required"]


@pytest.mark.parametrize("conflict,complete,state", [(True, True, "CONFLICT"), (False, False, "UNKNOWN")])
def test_conflicting_or_incomplete_evidence_is_never_a_healthy_deadline(deadline_api, conflict, complete, state):
    client, _ = deadline_api
    install_sources_and_policy(conflicting=conflict, completeness=complete)
    result = assess(client)
    assert result.status_code == 201, result.text
    assert monitor(client).json()[0]["status"] == state


def test_unauthenticated_and_py07_only_identity_have_no_py08_rights(deadline_api):
    client, engine = deadline_api
    url = f"{PREFIX}/disputes/{CASE}/assessments"
    assert client.post(url, json=body()).status_code == 401
    with Session(engine) as session:
        session.execute(delete(PY08AccessGrant))
        session.commit()
    assert assess(client).status_code == 403  # Existing PY-07 grants are still present.
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("field,value", [("actor", "forged"), ("rules", []), ("events", []),
    ("source_coverage", []), ("allow_test_fixtures", True), ("governing_timezone", "UTC")])
def test_http_cannot_supply_trust_or_events(deadline_api, field, value):
    client, engine = deadline_api
    data = body()
    data[field] = value
    assert assess(client, data=data).status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("change", [dict(claim_id=str(claim_id(OTHER_CASE))), dict(line_id=str(line_id(OTHER_CASE))),
    dict(negotiation_cycle_id="other-cycle")])
def test_scope_cannot_borrow_another_claim_line_or_cycle(deadline_api, change):
    client, engine = deadline_api
    data = body()
    data.update(change)
    assert assess(client, data=data).status_code == 403
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_provider_record_scope_mismatch_is_rejected_without_partial_writes(deadline_api):
    client, engine = deadline_api
    def provider(session, scope, now):
        wrong = scope.model_copy(update={"negotiation_cycle_id": "other-cycle"})
        return DeadlineSourceSnapshot(scope=scope, negotiation_events=[dict(record_id="wrong", scope=wrong,
            event_type="open_negotiation_start_date", event_date=now.date(), source_system="synthetic", source_reference="synthetic")])
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: provider
    assert assess(client).status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_reads_and_monitoring_check_current_exact_scope_permissions(deadline_api):
    client, engine = deadline_api
    identifier = assess(client).json()["assessment_id"]
    assert client.get(f"{PREFIX}/assessments/{identifier}", headers=headers(actor="foreign")).status_code == 404
    assert monitor(client, negotiation_cycle_id="foreign").status_code == 403
    with Session(engine) as session:
        session.execute(update(PY08AccessGrant).values(active=False))
        session.commit()
    assert client.get(f"{PREFIX}/assessments/{identifier}", headers=headers()).status_code == 404
    assert monitor(client).status_code == 403
    assert assess(client).status_code == 403  # Revocation also denies replay.


def test_retry_and_compare_and_swap_preserve_historical_snapshots(deadline_api):
    client, engine = deadline_api
    first = assess(client).json()
    assert assess(client).json() == first
    assert counts(engine) == (1, 1, 1, 1, 1, 1)
    assert assess(client, key="different").status_code == 409
    revised = body(expected_head_digest=first["digest"])
    assert assess(client, data=revised).status_code == 409  # Changed input under same key.
    second = assess(client, key="next", data=revised)
    assert second.status_code == 201, second.text
    assert second.json()["revision"] == 2
    assert counts(engine) == (2, 2, 2, 1, 2, 2)
    assert assess(client, key="stale", data=revised).status_code == 409
    assert client.get(f"{PREFIX}/assessments/{first['assessment_id']}", headers=headers()).json() == first
    assert monitor(client).json()[0]["assessment_id"] == second.json()["assessment_id"]


@pytest.mark.parametrize("model", [PY08AuditEvent, PY08EventSnapshot, PY08DeadlineResult])
def test_insert_failure_rolls_back_entire_assessment(deadline_api, model):
    client, engine = deadline_api
    def fail(*args):
        raise RuntimeError("private synthetic failure")
    event.listen(model, "before_insert", fail)
    try:
        result = assess(client)
    finally:
        event.remove(model, "before_insert", fail)
    assert result.status_code == 500 and "private" not in result.text
    assert counts(engine) == (0, 0, 0, 0, 0, 0)
    assert assess(client).status_code == 201


@pytest.mark.parametrize("model", [PY08Assessment, PY08AuditEvent, PY08EventSnapshot, PY08DeadlineResult])
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_database_snapshots_are_immutable(deadline_api, model, operation):
    client, engine = deadline_api
    assert assess(client).status_code == 201
    with engine.begin() as connection:
        statement = delete(model) if operation == "delete" else update(model).values(
            {list(model.__table__.primary_key.columns)[0].name: uuid4()})
        with pytest.raises(DBAPIError, match="PY08 immutable record"):
            connection.execute(statement)


@pytest.mark.parametrize("same_key", [False, True])
def test_concurrent_requests_have_one_head_and_no_duplicate_retry(deadline_api, same_key):
    client, engine = deadline_api
    barrier = Barrier(2)
    def send(index):
        barrier.wait(timeout=10)
        return assess(client, key="concurrent" if same_key else f"concurrent-{index}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    assert sorted(r.status_code for r in results) == ([201, 201] if same_key else [201, 409]), [r.text for r in results]
    assert counts(engine) == (1, 1, 1, 1, 1, 1)


def test_monitor_pagination_and_filters_are_bounded(deadline_api):
    client, _ = deadline_api
    assert assess(client).status_code == 201
    assert monitor(client, offset=1).json() == []
    assert monitor(client, limit=101).status_code == 422
    assert monitor(client, status="INVALID").status_code == 422
    assert monitor(client, offset=-1).status_code == 422


@pytest.mark.parametrize("changes", [{"active": False}, {"valid_until": NOW - timedelta(seconds=1)},
    {"role": "GRANT_ADMIN"}, {"policy_reference": ""}])
def test_invalid_database_grants_fail_closed(deadline_api, changes):
    client, engine = deadline_api
    with Session(engine) as session:
        session.execute(update(PY08AccessGrant).values(**changes))
        session.commit()
    assert assess(client).status_code == 403 and monitor(client).status_code == 403
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_canonical_ownership_is_checked_even_with_misconfigured_scope_grant(deadline_api):
    client, engine = deadline_api
    other_claim, other_line = uuid4(), uuid4()
    with Session(engine) as session:
        session.add(CanonicalClaim(dispute_claim_id=other_claim, dispute_id=CASE, claim_number="synthetic-other"))
        session.flush()
        session.add(CanonicalLine(line_item_id=other_line, dispute_claim_id=other_claim, dispute_id=CASE, line_number=2))
        session.commit()
    # The line belongs to the same dispute but not the selected claim.
    grant(engine, line=other_line)
    data = body()
    data["line_id"] = str(other_line)
    assert assess(client, data=data).status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("visibility,foreign,expected", [("PRIVATE", False, 403), ("SHARED", True, 403),
                                                        ("SHARED", False, 201)])
def test_document_evidence_cannot_cross_dispute_or_visibility_boundary(deadline_api, visibility, foreign, expected):
    client, engine = deadline_api
    identifier = uuid4()
    with Session(engine) as session:
        session.add(CanonicalDocument(document_id=identifier, dispute_id=OTHER_CASE if foreign else CASE,
            organization_id=session.scalar(select(CanonicalDispute.organization_id).where(CanonicalDispute.dispute_id == CASE)),
            visibility=visibility))
        session.commit()
    def sources(session, scope, now):
        return DeadlineSourceSnapshot(scope=scope, negotiation_events=[dict(record_id="synthetic-doc-event", scope=scope,
            event_type="open_negotiation_start_date", event_date=now.date(), source_system="synthetic",
            source_reference="synthetic", evidence_references=[str(identifier)])])
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: sources
    assert assess(client).status_code == expected
    if expected == 403:
        assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("dependency", [get_py08_source_provider, get_py08_policy_provider])
def test_trusted_provider_failure_is_sanitized_and_rolls_back(deadline_api, dependency):
    client, engine = deadline_api
    def fail(*args):
        raise RuntimeError("private-provider-secret")
    py08_app.dependency_overrides[dependency] = lambda: fail
    result = assess(client)
    assert result.status_code == 503 and "private-provider-secret" not in result.text
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_audit_failure_during_revision_preserves_prior_head_and_records(deadline_api):
    client, engine = deadline_api
    original = assess(client).json()
    before = counts(engine)
    def fail(*args):
        raise RuntimeError("synthetic revision audit failure")
    event.listen(PY08AuditEvent, "before_insert", fail)
    try:
        result = assess(client, key="revision", data=body(expected_head_digest=original["digest"]))
    finally:
        event.remove(PY08AuditEvent, "before_insert", fail)
    assert result.status_code == 500 and counts(engine) == before
    assert monitor(client).json()[0]["assessment_id"] == original["assessment_id"]


def test_competing_revisions_have_one_winner_and_retain_audit_history(deadline_api):
    client, engine = deadline_api
    original = assess(client).json()
    barrier = Barrier(2)
    def send(index):
        barrier.wait(timeout=10)
        return assess(client, key=f"revision-{index}", data=body(expected_head_digest=original["digest"]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, range(2)))
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert counts(engine) == (2, 2, 2, 1, 2, 2)
    with Session(engine) as session:
        assert session.scalar(select(PY08AssessmentHead.revision)) == 2


def test_canonical_source_rows_and_legacy_dashboard_are_preserved(deadline_api):
    client, engine = deadline_api
    def snapshot():
        with engine.connect() as connection:
            return {name: connection.exec_driver_sql(f"SELECT * FROM {name} ORDER BY 1").all()
                    for name in ("organization", "dispute_case", "dispute_claim", "dispute_line_item", "document")}
    before = snapshot()
    install_sources_and_policy()
    assert assess(client).status_code == 201
    assert monitor(client).status_code == 200
    assert snapshot() == before
    # The existing unprotected legacy route is not silently repurposed as PY-08.
    from app.modules.payer_preidr.api import router
    assert any(route.path == "/api/v1/dashboard/deadlines" for route in router.routes)


def test_corrupted_stored_governance_is_rejected_without_exposing_payload(deadline_api):
    client, engine = deadline_api
    original = assess(client).json()
    # Simulate owner-level corruption only on this disposable database.
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER py08_assessments_update")
        connection.execute(update(PY08Assessment).values(governance_snapshot="private-corrupt-payload"))
    result = client.get(f"{PREFIX}/assessments/{original['assessment_id']}", headers=headers())
    assert result.status_code == 503 and "private-corrupt-payload" not in result.text


def test_monitor_lineage_includes_exact_calendar_and_head_digest(deadline_api):
    client, _ = deadline_api
    install_sources_and_policy()
    assessment = assess(client).json()
    result = monitor(client).json()[0]
    assert result["calendar_versions"] == [{"calendar_id": "synthetic-calendar", "version": "v1"}]
    assert result["governance_digest"] == assessment["governance_digest"]
    assert result["assessment_digest"] == assessment["digest"]


def test_empty_monitor_does_not_create_assessment_or_events(deadline_api):
    client, engine = deadline_api
    assert monitor(client).json() == []
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("explicit_document,expected", [(False, 201), (True, 403)])
def test_opaque_uuid_evidence_is_distinct_from_declared_canonical_document(deadline_api, explicit_document, expected):
    client, _ = deadline_api
    identifier = uuid4()
    def sources(session, scope, now):
        return DeadlineSourceSnapshot(scope=scope, canonical_document_ids=[identifier] if explicit_document else [],
            coverage=[dict(source="payment", status="available", source_reference="synthetic", evidence_references=[str(identifier)])])
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: sources
    assert assess(client).status_code == expected


@pytest.mark.parametrize("operation", ["read", "replay", "monitor"])
def test_document_visibility_is_rechecked_for_historical_reads_and_retries(deadline_api, operation):
    client, engine = deadline_api
    identifier = uuid4()
    with Session(engine) as session:
        session.add(CanonicalDocument(document_id=identifier, dispute_id=CASE,
            organization_id=session.scalar(select(CanonicalDispute.organization_id).where(CanonicalDispute.dispute_id == CASE)),
            visibility="SHARED"))
        session.commit()
    def sources(session, scope, now):
        return DeadlineSourceSnapshot(scope=scope, negotiation_events=[dict(record_id="synthetic-doc-event", scope=scope,
            event_type="open_negotiation_start_date", event_date=now.date(), source_system="synthetic",
            source_reference="synthetic", evidence_references=[str(identifier)])])
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: sources
    original = assess(client).json()
    before = counts(engine)
    with Session(engine) as session:
        session.execute(update(CanonicalDocument).where(CanonicalDocument.document_id == identifier).values(visibility="PRIVATE"))
        session.commit()
    result = (client.get(f"{PREFIX}/assessments/{original['assessment_id']}", headers=headers()) if operation == "read"
              else assess(client) if operation == "replay" else monitor(client))
    assert result.status_code == 403 and result.json()["error"]["code"] == "evidence_access_denied"
    assert counts(engine) == before
