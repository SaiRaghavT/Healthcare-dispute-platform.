"""Stage 6 end-to-end PY-13 workflow, fail-closed integrity, orchestrator boundary, and downstream tests."""
from __future__ import annotations

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.payer_preidr import py13_api
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
)
from app.modules.payer_preidr.agents.py13_dispute_triage import (
    HandlingTier,
    PRODUCTION_TRIAGE_REGISTRY,
    TriageAssessmentResponse,
    TrustedTriageGovernanceContext,
    run_py13,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.schemas import PriorityLevel, TriageAssessmentRequest
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.graph.orchestrator import build_payer_orchestrator_graph
from app.modules.payer_preidr.py13_persistence_models import (
    PY13Assessment,
    PY13AssessmentHead,
    PY13AuditEvent,
    PY13EvaluationSnapshotRecord,
    PY13HandlingSignalRecord,
    PY13QueueEntry,
    PY13QueueRevision,
    PY13Review,
    PY13ReviewRevision,
    PY13UpstreamPin,
)
from app.modules.payer_preidr.py13_persistence_service import validated_evaluation_snapshot
from app.modules.payer_preidr.py13_providers import TriageRuntime

from test_py13_protected_api import (
    ASSESSOR,
    CLAIM_ID,
    CLAIM_NUM,
    DISPUTE_ID,
    DOC_SHARED,
    NOW,
    OUTSIDER,
    PAYER_ORG,
    REVIEWER_1,
    REVIEWER_2,
    SUPERVISOR,
    _assess_payload,
    _headers,
    env,
)
from test_py13_rule_governance import (
    _approved_registry_and_policy,
    _build_bundle,
    _handling_inputs,
    _upstream_stack,
)


def _counts(engine) -> dict[str, int]:
    with Session(engine) as s:
        return {
            "assessments": len(s.scalars(select(PY13Assessment)).all()),
            "reviews": len(s.scalars(select(PY13Review)).all()),
            "queues": len(s.scalars(select(PY13QueueEntry)).all()),
            "audit": len(s.scalars(select(PY13AuditEvent)).all()),
        }


@pytest.fixture
def e2e_env(env):
    """Wrap protected API fixture with controllable upstream/governance degradation modes."""
    e2e_mode = {
        "upstream_mode": "valid",
        "overdue": False,
        "empty_registry": False,
        "low_score": 10,
        "effort": "high",
    }
    cache: dict = {}

    def runtime_provider(_session, subject, scope, assessment_id, evaluation_at, checked_at, body):
        key = (
            e2e_mode["upstream_mode"],
            e2e_mode["overdue"],
            e2e_mode["empty_registry"],
            e2e_mode["low_score"],
            e2e_mode["effort"],
            str(scope),
            str(evaluation_at),
        )
        if key not in cache:
            upstream_scope, _, values, ctx, _ = _upstream_stack(overdue_py08=e2e_mode["overdue"])
            cache[key] = (upstream_scope, values, ctx)
        upstream_scope, values, ctx = cache[key]
        pins = ctx.pins
        if e2e_mode["upstream_mode"] == "missing_pin":
            pins = tuple(p for p in pins if p.source != "PY-12")
        elif e2e_mode["upstream_mode"] == "stale_pin":
            pins = tuple(
                p.model_copy(update={"valid_until": evaluation_at - timedelta(seconds=1)}) if p.source == "PY-05" else p
                for p in pins
            )
        elif e2e_mode["upstream_mode"] == "conflicting_pin":
            pins = tuple(
                p.model_copy(update={"payload_digest": "0" * 64}) if p.source == "PY-07" else p
                for p in pins
            )

        ctx_bound = ctx.model_copy(
            update={"subject_reference": subject, "scope": scope, "evaluation_at": evaluation_at, "pins": pins}
        )
        if e2e_mode["empty_registry"]:
            reg = PRODUCTION_TRIAGE_REGISTRY
            gov = TrustedTriageGovernanceContext(
                evaluation_at=evaluation_at,
                governing_timezone="America/Chicago",
                expected_registry_digest=reg.digest,
                canonical_scope_digest=snapshot_digest(scope),
                caller_scope_hints=body.caller_scope_hints,
            )
        else:
            bundle = _build_bundle(low_score=e2e_mode["low_score"])
            reg, _, gov = _approved_registry_and_policy(upstream_scope, bundle, evaluation_at=evaluation_at)
            gov = gov.model_copy(
                update={"canonical_scope_digest": snapshot_digest(scope), "caller_scope_hints": body.caller_scope_hints}
            )
        req = TriageAssessmentRequest(
            dispute_id=str(DISPUTE_ID),
            assessment_id=assessment_id,
            correlation_id=body.correlation_id,
            assessment_timestamp=evaluation_at,
            claim_id=str(CLAIM_ID),
            claim_number=CLAIM_NUM,
            payer_entity_reference=str(PAYER_ORG),
            dispute_created_at=NOW - timedelta(days=5),
            evidence={"required_count": 1, "available_count": 1, "verification_status": "verified"},
            operational={"workflow_status": "active"},
        )
        return TriageRuntime(
            request=req,
            context=ctx_bound,
            governance=gov,
            registry=reg,
            handling_inputs=_handling_inputs(effort=e2e_mode["effort"]),
            py05=values["PY-05"],
            py07=values["PY-07"],
            py08=values["PY-08"],
            py11=values["PY-11"],
            py12=values["PY-12"],
        )

    py13_api.py13_app.dependency_overrides[py13_api.get_py13_runtime_provider] = lambda: runtime_provider
    return {**env, "e2e_mode": e2e_mode}


def test_full_governed_e2e_assessment_review_queue_audit_and_downstream(e2e_env):
    c = e2e_env["client"]
    engine = e2e_env["engine"]

    # 1. Create governed assessment: LOW priority + TIER_1 handling + automatic review & queue
    created = c.post(
        f"/disputes/{DISPUTE_ID}/assessments",
        json=_assess_payload(correlation_id="corr-e2e-1"),
        headers=_headers(ASSESSOR, "e2e-create-1"),
    )
    assert created.status_code == 201, created.text
    v1 = created.json()
    aid = UUID(v1["assessment_id"])
    assert v1["priority"] == "LOW" and v1["handling_tier"] == "TIER_1"
    assert v1["selection_status"] == "SELECTED" and v1["tier_status"] == "ASSIGNED"
    assert not any(
        v1[flag]
        for flag in (
            "is_financial_decision",
            "is_settlement_authorization",
            "is_legal_determination",
            "is_filing_authorization",
            "is_payment_authorization",
        )
    )

    # Idempotent retry matches identically
    assert c.post(f"/disputes/{DISPUTE_ID}/assessments", json=_assess_payload(correlation_id="corr-e2e-1"), headers=_headers(ASSESSOR, "e2e-create-1")).json() == v1

    # Verify DB persistence: 5 upstream pins + CANONICAL, 5 handling signals, replayable snapshot
    with Session(engine) as s:
        pins = s.scalars(select(PY13UpstreamPin).where(PY13UpstreamPin.assessment_id == aid)).all()
        assert {p.source_agent for p in pins} == {"CANONICAL", "PY-05", "PY-07", "PY-08", "PY-11", "PY-12"}
        sigs = s.scalars(select(PY13HandlingSignalRecord).where(PY13HandlingSignalRecord.assessment_id == aid)).all()
        assert {sig.factor for sig in sigs} == {"outcome", "provider", "service", "precedent", "effort"}
        snap = s.get(PY13EvaluationSnapshotRecord, aid)
        audit = validated_evaluation_snapshot(snap)
        assert audit.selected_handling_tier == HandlingTier.TIER_1
        head = s.get(PY13AssessmentHead, (DISPUTE_ID, v1["scope_key"]))
        assert head.revision == 1 and head.assessment_id == aid

    # 2. Human review lifecycle with maker-checker & CAS
    rev0 = c.get(f"/reviews/{v1['review_id']}", headers=_headers(REVIEWER_1)).json()
    assert rev0["state"] == "PENDING"
    e2e_env["clock"]["now"] = NOW + timedelta(minutes=1)
    rev1 = c.post(
        f"/reviews/{v1['review_id']}/transitions",
        json={"expected_revision": 0, "expected_package_digest": rev0["package_digest"], "assessment_digest": v1["digest"], "action": "START", "rationale": "E2E review start", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(REVIEWER_1, "e2e-rev-start"),
    ).json()
    rev2 = c.post(
        f"/reviews/{v1['review_id']}/transitions",
        json={"expected_revision": 1, "expected_package_digest": rev1["package_digest"], "assessment_digest": v1["digest"], "action": "COMPLETE", "disposition": "REVIEW_RECORDED", "rationale": "E2E review recorded", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(REVIEWER_1, "e2e-rev-complete"),
    ).json()
    assert rev2["state"] == "COMPLETED"
    assert rev2["priority"] == "LOW" and rev2["handling_tier"] == "TIER_1"

    # 3. Queue lifecycle: ASSIGN -> concurrent ASSIGN denied (409) -> REASSIGN -> START_REVIEW -> COMPLETE -> CLOSE
    q0 = c.get(f"/disputes/{DISPUTE_ID}/queues?priority=LOW&handling_tier=TIER_1", headers=_headers(SUPERVISOR)).json()[0]
    e2e_env["clock"]["now"] = NOW + timedelta(minutes=2)
    q1 = c.post(
        f"/queues/{q0['queue_entry_id']}/transitions",
        json={"expected_revision": 0, "expected_package_digest": q0["package_digest"], "assessment_digest": v1["digest"], "action": "ASSIGN", "target_assignee_reference": REVIEWER_1, "rationale": "Assign E2E reviewer", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(SUPERVISOR, "e2e-q-assign"),
    ).json()
    assert q1["queue_state"] == "ASSIGNED" and q1["assigned_to_reference"] == REVIEWER_1
    assert c.post(
        f"/queues/{q0['queue_entry_id']}/transitions",
        json={"expected_revision": 1, "expected_package_digest": q1["package_digest"], "assessment_digest": v1["digest"], "action": "ASSIGN", "target_assignee_reference": REVIEWER_2, "rationale": "Duplicate active assignment blocked", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(SUPERVISOR, "e2e-q-dup"),
    ).status_code == 409
    q2 = c.post(
        f"/queues/{q0['queue_entry_id']}/transitions",
        json={"expected_revision": 1, "expected_package_digest": q1["package_digest"], "assessment_digest": v1["digest"], "action": "REASSIGN", "target_assignee_reference": REVIEWER_2, "rationale": "Reassign E2E", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(SUPERVISOR, "e2e-q-reassign"),
    ).json()
    assert q2["assigned_to_reference"] == REVIEWER_2

    # 4. Reassessment with CAS head update to HIGH priority + TIER_3 handling proves symmetric separation
    e2e_env["clock"]["now"] = NOW + timedelta(minutes=3)
    e2e_env["e2e_mode"].update(low_score=75, effort="low")
    r_second = c.post(
        f"/disputes/{DISPUTE_ID}/assessments",
        json=_assess_payload(expected_head_revision=1, expected_head_digest=v1["digest"], correlation_id="corr-e2e-2"),
        headers=_headers(ASSESSOR, "e2e-create-2"),
    )
    assert r_second.status_code == 201, r_second.text
    v2 = r_second.json()
    assert v2["revision"] == 2 and v2["priority"] == "HIGH" and v2["handling_tier"] == "TIER_3"

    # 5. Downstream PY-15/PY-16 compatibility and non-empty immutable audit chain
    persisted = TriageAssessmentResponse.model_validate(v2["assessment"])
    assert run_py15({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py13_triage_context": persisted}).dispute_id == str(DISPUTE_ID)
    assert run_py16({"dispute_id": str(DISPUTE_ID), "py13_triage_result": persisted}).dispute_id == str(DISPUTE_ID)
    aud = c.get(f"/disputes/{DISPUTE_ID}/audit-events", headers=_headers(SUPERVISOR))
    assert aud.status_code == 200 and len(aud.json()) >= 8
    with Session(engine) as s:
        assert len(s.scalars(select(PY13ReviewRevision)).all()) == 4
        assert len(s.scalars(select(PY13QueueRevision)).all()) == 4

    assert PRODUCTION_TRIAGE_REGISTRY.bundles == ()


@pytest.mark.parametrize("mode", ["missing_pin", "stale_pin", "conflicting_pin", "hint_conflict", "empty_registry"])
def test_e2e_degraded_or_blocked_inputs_never_fabricate_priority_tier_or_assignee(e2e_env, mode):
    c = e2e_env["client"]
    engine = e2e_env["engine"]
    before = _counts(engine)
    hints = {}
    if mode == "empty_registry":
        e2e_env["e2e_mode"]["empty_registry"] = True
    elif mode == "hint_conflict":
        hints = {"plan_context.plan_type": "HMO"}
    else:
        e2e_env["e2e_mode"]["upstream_mode"] = mode

    resp = c.post(
        f"/disputes/{DISPUTE_ID}/assessments",
        json=_assess_payload(caller_scope_hints=hints, correlation_id=f"corr-{mode}"),
        headers=_headers(ASSESSOR, f"e2e-{mode}"),
    )
    if mode == "stale_pin":
        assert resp.status_code == 409, resp.text
        assert _counts(engine) == before
    else:
        assert resp.status_code == 201, resp.text
        view = resp.json()
        assert view["priority"] is None and view["handling_tier"] is None
        assert view["assessment"]["human_review_required"] is True
        qs = c.get(f"/disputes/{DISPUTE_ID}/queues", headers=_headers(SUPERVISOR)).json()
        assert len(qs) == 1 and qs[0]["assigned_to_reference"] is None
        assert qs[0]["priority"] is None and qs[0]["handling_tier"] is None


def test_e2e_confirmed_overdue_routes_to_escalation_without_score_tier_or_staff_invention(e2e_env):
    c = e2e_env["client"]
    e2e_env["e2e_mode"].update(overdue=True, empty_registry=True)
    resp = c.post(
        f"/disputes/{DISPUTE_ID}/assessments",
        json=_assess_payload(prepare_review=True, correlation_id="corr-overdue-e2e"),
        headers=_headers(ASSESSOR, "e2e-overdue"),
    )
    assert resp.status_code == 201, resp.text
    view = resp.json()
    assert view["priority"] is None and view["handling_tier"] is None
    assert view["assessment"]["escalation_required"] is True

    qs = c.get(f"/disputes/{DISPUTE_ID}/queues?queue_type=ESCALATION", headers=_headers(SUPERVISOR)).json()
    assert len(qs) == 1 and qs[0]["queue_state"] == "ESCALATED" and qs[0]["assigned_to_reference"] is None

    # Authorized supervisor may still explicitly assign escalated item for operational handling
    e2e_env["clock"]["now"] = NOW + timedelta(minutes=1)
    assigned = c.post(
        f"/queues/{qs[0]['queue_entry_id']}/transitions",
        json={"expected_revision": 0, "expected_package_digest": qs[0]["package_digest"], "assessment_digest": view["digest"], "action": "ASSIGN", "target_assignee_reference": SUPERVISOR, "rationale": "Explicit overdue escalation triage", "evidence_references": [str(DOC_SHARED)]},
        headers=_headers(SUPERVISOR, "e2e-ov-assign"),
    )
    assert assigned.status_code == 200 and assigned.json()["assigned_to_reference"] == SUPERVISOR
    assert assigned.json()["priority"] is None and assigned.json()["handling_tier"] is None


def test_e2e_tampered_snapshot_or_queue_revision_fails_closed(e2e_env):
    c = e2e_env["client"]
    engine = e2e_env["engine"]
    v1 = c.post(f"/disputes/{DISPUTE_ID}/assessments", json=_assess_payload(), headers=_headers(ASSESSOR, "e2e-tamper-setup")).json()
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER py13_queue_revisions_update")
        conn.exec_driver_sql("UPDATE py13_queue_revisions SET queue_state = 'CLOSED'")
        conn.exec_driver_sql("DROP TRIGGER py13_review_revisions_update")
        conn.exec_driver_sql("UPDATE py13_review_revisions SET state = 'COMPLETED'")
    assert c.get(f"/disputes/{DISPUTE_ID}/queues", headers=_headers(SUPERVISOR)).status_code == 503
    assert c.get(f"/reviews/{v1['review_id']}", headers=_headers(REVIEWER_1)).status_code == 503
    assert c.get(f"/disputes/{DISPUTE_ID}/assessments", headers=_headers(OUTSIDER)).status_code == 404


def test_legacy_orchestrator_boundary_does_not_promote_unverified_results_into_governed_storage(e2e_env):
    # Legacy orchestrator consumes legacy run_py13 safely without inventing configured tiers or writing py13_* storage
    from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator

    before = _counts(e2e_env["engine"])
    resp = run_payer_orchestrator(
        {
            "dispute_id": str(DISPUTE_ID),
            "correlation_id": "orch-boundary-1",
            "py05_input": {"claim": {"claim_number": CLAIM_NUM}, "observations": []},
            "py07_input": {"dispute_id": str(DISPUTE_ID), "correlation_id": "orch-boundary-1"},
            "py08_input": {"dispute_id": str(DISPUTE_ID), "correlation_id": "orch-boundary-1", "events": []},
            "py11_input": {
                "dispute_id": str(DISPUTE_ID),
                "correlation_id": "orch-boundary-1",
                "line_items": [{"line_item_id": "line-101"}],
            },
            "py12_input": {
                "dispute_id": str(DISPUTE_ID),
                "correlation_id": "orch-boundary-1",
                "financials": {"currency": "USD"},
                "scenarios": [],
            },
            "py13_context": {"dispute_id": str(DISPUTE_ID), "correlation_id": "orch-boundary-1", "claim_number": CLAIM_NUM},
            "py15_context": {"dispute_id": str(DISPUTE_ID), "correlation_id": "orch-boundary-1", "claim_number": CLAIM_NUM},
            "py16_context": {"dispute_id": str(DISPUTE_ID), "correlation_id": "orch-boundary-1"},
        }
    )
    assert resp.dispute_id == str(DISPUTE_ID)
    assert resp.py13_result is None or resp.py13_result.priority is None
    assert run_py13({"dispute_id": str(DISPUTE_ID), "assessment_timestamp": NOW.isoformat()}).priority_status == "UNCONFIGURED"
    # Verify legacy orchestrator made zero writes to protected PY-13 database storage
    assert _counts(e2e_env["engine"]) == before
