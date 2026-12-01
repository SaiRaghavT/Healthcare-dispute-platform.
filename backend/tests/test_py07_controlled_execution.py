"""Controlled graph execution against isolated Stage 6B migrated storage."""
from datetime import datetime, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi import HTTPException
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_py07_secure_api import (
    api_db, ACTOR, CASE, PREFIX, counts, headers, synthetic_governed_executor,
)
from test_payer_preidr_orchestrator import request as orchestration_request
from app.modules.payer_preidr import py07_persistence_service as storage
from py07_test_identity import create_access_token, configure_identity
from app.modules.payer_preidr.py07_execution_schemas import PY07ExecutionMode
from app.modules.payer_preidr.py07_execution_service import PY07ExecutionContext, execute_controlled_py07
from app.modules.payer_preidr.py07_persistence_models import PY07AccessGrant, PY07AuditEvent, PY07AssessmentHead
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentRequest
from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import restore_snapshot
from app.modules.payer_preidr.graph import orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import AgentRunStatus


def base_request(**changes):
    return EligibilityAssessmentRequest.model_validate({"dispute_id": str(CASE),
        "assessment_id": "c0000000-0000-0000-0000-000000000703", "correlation_id": "controlled-test", **changes})


def trusted(engine, actor=ACTOR, token=None):
    return PY07ExecutionContext(token=token if token is not None else create_access_token(actor),
        session_factory=lambda: Session(engine, autoflush=False), clock=lambda: datetime.now(timezone.utc))


def governed(engine, *, request=None, **kwargs):
    options = {"mode": "GOVERNED", "context": trusted(engine), "idempotency_key": "workflow-1"}
    options.update(kwargs)
    return execute_controlled_py07(request or base_request(), **options)


def graph_request(**changes):
    payload = orchestration_request(dispute_id=str(CASE), correlation_id="controlled-test")
    for name in ("py07_input", "py08_input", "py11_input", "py12_input", "py13_context", "py15_context", "py16_context"):
        payload[name]["dispute_id"] = str(CASE)
    payload["py07_input"] = base_request().model_dump(mode="python")
    payload.update(py07_execution_mode="GOVERNED", py07_idempotency_key="graph-1")
    payload.update(changes)
    return payload


def test_legacy_service_preserves_contract_without_database_or_side_effects(api_db):
    _, engine = api_db
    result = execute_controlled_py07(base_request())
    expected = run_py07(base_request())
    assert result.mode == PY07ExecutionMode.LEGACY_COMPATIBLE
    assert result.eligibility.model_dump(exclude={"assessment_timestamp"}) == expected.model_dump(exclude={"assessment_timestamp"})
    assert result.persisted is None and result.candidate_pathways is None
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_governed_default_persists_unknown_pending_and_preserves_identity(api_db):
    client, engine = api_db
    result = governed(engine)
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.eligibility.human_review_required
    assert result.eligibility.assessment_id == base_request().assessment_id
    assert result.eligibility.correlation_id == "controlled-test"
    assert result.persisted.review.package.state == "PENDING"
    assert not result.persisted.review.package.history
    assert result.candidate_pathways.candidates[0].pathway == "UNDETERMINED"
    assert counts(engine) == (1, 1, 1, 1, 2, 1)
    stored = client.get(f"{PREFIX}/assessments/{result.eligibility.assessment_id}", headers=headers())
    assert stored.status_code == 200 and stored.json() == result.persisted.assessment.model_dump(mode="json")


def test_identical_retry_does_not_duplicate_any_snapshots_or_events(api_db):
    _, engine = api_db
    first, second = governed(engine), governed(engine)
    assert first == second
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


def test_changed_retry_is_409_without_partial_changes(api_db):
    _, engine = api_db
    governed(engine)
    with pytest.raises(HTTPException) as error:
        governed(engine, submission={"observations": [{"fact_path": "service.emergency", "raw_value": True}]})
    assert error.value.status_code == 409
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


@pytest.mark.parametrize("context_kind,status", [("missing", 401), ("bad_token", 401), ("no_grants", 403)])
def test_authorization_is_required_even_with_empty_production_rules(api_db, context_kind, status):
    _, engine = api_db
    context = {"missing": None, "bad_token": trusted(engine, token="invalid"),
               "no_grants": trusted(engine, actor="no-grants")}[context_kind]
    with pytest.raises(HTTPException) as error:
        governed(engine, context=context)
    assert error.value.status_code == status
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_review_permissions_required_before_any_assessment_is_written(api_db):
    _, engine = api_db
    with Session(engine) as session:
        grant = session.get(PY07AccessGrant, (ACTOR, CASE, "review.create"))
        grant.active = False
        session.commit()
    with pytest.raises(HTTPException) as error:
        governed(engine)
    assert error.value.status_code == 403
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("key", [None, "", " ", "x" * 129])
def test_governed_idempotency_key_is_mandatory(api_db, key):
    _, engine = api_db
    with pytest.raises(HTTPException) as error:
        governed(engine, idempotency_key=key)
    assert error.value.status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_governed_rejects_legacy_rule_configuration(api_db):
    _, engine = api_db
    with pytest.raises(HTTPException) as error:
        governed(engine, config={"rules": []})
    assert error.value.detail["code"] == "governed_configuration_rejected"
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("stage", ["_run_assessment", "_create_review_work", "review_audit"])
def test_processing_and_review_failures_roll_back_the_whole_workflow(api_db, monkeypatch, stage):
    _, engine = api_db
    def fail(*args, **kwargs):
        raise RuntimeError("private failure details")
    if stage == "review_audit":
        original = storage._audit
        def audit(*args, **kwargs):
            if args[3] == "review.create":
                fail()
            return original(*args, **kwargs)
        monkeypatch.setattr(storage, "_audit", audit)
    else:
        monkeypatch.setattr(storage, stage, fail)
    with pytest.raises(HTTPException) as error:
        governed(engine)
    assert error.value.status_code == 500 and "private" not in str(error.value.detail)
    assert counts(engine) == (0, 0, 0, 0, 0, 0)
    with Session(engine) as session:
        assert session.get(PY07AssessmentHead, CASE) is None


def test_base_request_findings_provenance_and_precision_survive_preparation(api_db):
    _, engine = api_db
    request = base_request(context={"negotiation": {"initial_payment_amount": {
        "availability": "available", "value": Decimal("000123.123456789123456789"),
        "source": "upstream-fixture", "evidence_refs": ["evidence-1"]}},
        "conflicts": [{"fact_path": "jurisdiction.state", "values": ["NY", "CA"],
                       "explanation": "Original unresolved disagreement", "evidence_refs": ["evidence-2"]}]},
        evidence_references=["original-upstream-ref"])
    result = governed(engine, request=request)
    assert "jurisdiction.state" in result.eligibility.conflicting_information
    assert "original-upstream-ref" in result.eligibility.evidence_references
    fact = next(f for f in result.persisted.assessment.preparation.facts if f.fact_path == "negotiation.initial_payment_amount")
    assert fact.value == Decimal("123.123456789123456789")
    assert fact.observations[0].original.provenance.source_reference == "upstream-fixture"
    assert result.candidate_pathways.status == "CONFLICT"
    with Session(engine) as session:
        audits = session.scalars(select(PY07AuditEvent)).all()
        assert {a.operation for a in audits} == {"assessment.execute", "review.create"}
        assert all(a.actor_reference == ACTOR for a in audits)
        assert all(restore_snapshot(a.payload_snapshot) for a in audits)


def test_unavailable_database_source_rolls_back(api_db, monkeypatch):
    _, engine = api_db
    original = storage.read_dispute_snapshot
    def unavailable(*args, **kwargs):
        return original(*args, **kwargs).model_copy(update={"status": "unavailable"})
    monkeypatch.setattr(storage, "read_dispute_snapshot", unavailable)
    with pytest.raises(HTTPException) as error:
        governed(engine)
    assert error.value.status_code == 503
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_graph_governed_sidecar_and_failure_isolation(api_db):
    _, engine = api_db
    result = orchestrator.run_payer_orchestrator(graph_request(), py07_context=trusted(engine))
    assert result.py07_execution.persisted.review.package.state == "PENDING"
    assert result.py07_result == result.py07_execution.eligibility
    assert result.py07_result.correlation_id == result.correlation_id
    assert result.py08_result is not None and result.py11_result is not None
    assert result.py13_result is None and result.py15_result is None and result.py16_result is None
    assert result.human_review_required
    retry = orchestrator.run_payer_orchestrator(graph_request(), py07_context=trusted(engine))
    assert retry.py07_execution == result.py07_execution
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


def test_graph_cannot_obtain_trust_from_payload_or_fall_back_to_legacy(api_db):
    _, engine = api_db
    result = orchestrator.run_payer_orchestrator(graph_request())
    assert result.py07_result is None and result.py07_execution is None
    assert result.py08_result is not None and result.py11_result is not None
    assert next(m for m in result.agent_execution if m.agent == "PY-07").status == AgentRunStatus.EXECUTION_EXCEPTION
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_supported_synthetic_governance_propagates_only_legacy_downstream_contract(api_db, monkeypatch):
    _, engine = api_db
    monkeypatch.setattr(storage, "_run_assessment", synthetic_governed_executor)
    received = {}
    for name in ("run_py13", "run_py15", "run_py16"):
        original = getattr(orchestrator, name)
        def spy(payload, config=None, name=name, original=original):
            received[name] = payload
            return original(payload, config)
        monkeypatch.setattr(orchestrator, name, spy)
    result = orchestrator.run_payer_orchestrator(graph_request(), py07_context=trusted(engine))
    assert result.py07_result.assessment_status == "PASS"  # Artificial released fixtures only.
    assert result.py07_execution.candidate_pathways.status == "UNKNOWN"
    assert result.py07_execution.persisted.review.package.state == "PENDING"
    assert received["run_py13"].py07_eligibility_context == result.py07_result
    assert received["run_py15"].py07_eligibility_context == result.py07_result
    assert received["run_py16"].py07_eligibility_result == result.py07_result
    assert not hasattr(received["run_py13"], "py07_execution")


@pytest.mark.parametrize("field,value", [("py07_submission", {}), ("py07_idempotency_key", "accidental")])
def test_legacy_graph_rejects_governed_options_instead_of_ignoring_them(field, value):
    payload = graph_request(py07_execution_mode="LEGACY_COMPATIBLE", py07_idempotency_key=None)
    payload[field] = value
    result = orchestrator.run_payer_orchestrator(payload)
    assert result.py07_result is None
    assert any(e.code == "legacy_execution_options" for e in result.agent_errors)


def test_submission_correlation_cannot_replace_orchestration_identity(api_db):
    _, engine = api_db
    with pytest.raises(HTTPException) as error:
        governed(engine, submission={"correlation_id": "other"})
    assert error.value.status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("missing,code", [("manifest", "bundle_not_in_release_manifest"),
                                         ("source", "source_evidence_unavailable")])
def test_invalid_release_or_unavailable_rule_source_cannot_execute(api_db, monkeypatch, missing, code):
    _, engine = api_db
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import (
        TrustedGovernanceContext, run_governed_py07, PRODUCTION_RULE_BUNDLE_REGISTRY,
    )
    def blocked(prepared, now):
        fixture = synthetic_governed_executor(prepared, now)
        policy = restore_snapshot(fixture.audit.policy_snapshot)
        policy["approved_bundle_digests" if missing == "manifest" else "source_evidence"] = frozenset() if missing == "manifest" else ()
        return run_governed_py07(prepared.request, context=TrustedGovernanceContext(**policy),
                                registry=restore_snapshot(fixture.audit.registry_snapshot))
    monkeypatch.setattr(storage, "_run_assessment", blocked)
    result = governed(engine)
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.eligibility.validation_errors
    assert result.persisted.review.package.state == "PENDING"
    audit = restore_snapshot(result.persisted.review.package.assessment.governance_payload)
    assert code in {finding["code"] for finding in audit["findings"]}
    assert PRODUCTION_RULE_BUNDLE_REGISTRY.bundles == ()


def test_concurrent_workflow_retries_commit_one_review_and_one_assessment(api_db):
    _, engine = api_db
    barrier = Barrier(2)
    def invoke():
        barrier.wait(timeout=5)
        return governed(engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: invoke(), range(2)))
    assert results[0] == results[1]
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


def test_replayed_workflow_rechecks_current_grants(api_db):
    _, engine = api_db
    governed(engine)
    with Session(engine) as session:
        grant = session.get(PY07AccessGrant, (ACTOR, CASE, "assessment.execute"))
        grant.active = False
        session.commit()
    with pytest.raises(HTTPException) as error:
        governed(engine)
    assert error.value.status_code == 403
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


@pytest.mark.parametrize("via_graph", [False, True])
def test_retries_with_default_generated_assessment_ids_replay_original(api_db, via_graph):
    _, engine = api_db
    if via_graph:
        payload = graph_request()
        payload["py07_input"] = {"dispute_id": str(CASE)}
        first = orchestrator.run_payer_orchestrator(payload, py07_context=trusted(engine)).py07_execution
        second = orchestrator.run_payer_orchestrator(payload, py07_context=trusted(engine)).py07_execution
    else:
        first = governed(engine, request={"dispute_id": str(CASE)})
        second = governed(engine, request={"dispute_id": str(CASE)})
    assert first is not None and second == first
    assert counts(engine) == (1, 1, 1, 1, 2, 1)
