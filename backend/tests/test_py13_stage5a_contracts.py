"""Offline Stage 5A persistence, security, API, review, and queue contract tests for PY-13."""
from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import GovernanceState, snapshot_digest
from app.modules.payer_preidr.agents.py13_dispute_triage import (
    PRODUCTION_TRIAGE_REGISTRY,
    TrustedTriageGovernanceContext,
    run_governed_py13,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.governance_schemas import HandlingTier
from app.modules.payer_preidr.agents.py13_dispute_triage.queue_schemas import (
    PY13QueueAction,
    PY13QueuePackage,
    PY13QueueState,
    PY13QueueType,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.queue_service import (
    PY13QueueWorkflowError,
    apply_py13_queue_transition,
    create_py13_queue_package,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.review_schemas import (
    PY13ReviewAction,
    PY13ReviewDisposition,
    PY13ReviewPackage,
    PY13ReviewState,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.review_service import (
    PY13ReviewWorkflowError,
    apply_py13_review_transition,
    create_py13_review_package,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.schemas import PriorityLevel
from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py13_api_schemas import (
    AssessTriageBody,
    CreateTriageReviewBody,
    PY13_CONCEAL_HTTP_STATUS,
    PY13_ROLE_PERMISSIONS,
    TriageAuditEventView,
    TriageQueueQueryParams,
    TriageQueueTransitionBody,
    TriageReviewTransitionBody,
)
from app.modules.payer_preidr.py13_persistence_models import PY13Base, SCHEMA

from test_py13_rule_governance import (
    CLAIM_ID,
    DISPUTE_ID,
    LINE_1,
    NOW,
    PAYER_ORG,
    _approved_registry_and_policy,
    _build_bundle,
    _handling_inputs,
    _request_payload,
    _upstream_stack,
    _verifiers,
)


def _governed_case(*, low_score: int = 10, effort: str = "high", overdue_py08: bool = False, empty_registry: bool = False):
    scope, records, values, ctx, auths = _upstream_stack(overdue_py08=overdue_py08)
    pv, ev = _verifiers(auths)
    if empty_registry:
        reg = PRODUCTION_TRIAGE_REGISTRY
        gov = TrustedTriageGovernanceContext(
            evaluation_at=NOW,
            governing_timezone="America/Chicago",
            expected_registry_digest=reg.digest,
            canonical_scope_digest=snapshot_digest(scope),
        )
    else:
        b = _build_bundle(low_score=low_score)
        reg, _, gov = _approved_registry_and_policy(scope, b)
    res = run_governed_py13(
        _request_payload(),
        governance=gov,
        context=ctx,
        registry=reg,
        handling_inputs=_handling_inputs(effort=effort),
        records=records,
        py05=values["PY-05"],
        py07=values["PY-07"],
        py08=values["PY-08"],
        py11=values["PY-11"],
        py12=values["PY-12"],
        provider_verifier=pv,
        evidence_verifier=ev,
    )
    return res


def test_py13_persistence_models_compile_offline_for_postgres_and_sqlite():
    expected_tables = {
        f"{SCHEMA}.py13_access_grants",
        f"{SCHEMA}.py13_rule_bundles",
        f"{SCHEMA}.py13_release_records",
        f"{SCHEMA}.py13_assessments",
        f"{SCHEMA}.py13_scope_members",
        f"{SCHEMA}.py13_assessment_pins",
        f"{SCHEMA}.py13_handling_signals",
        f"{SCHEMA}.py13_evaluation_snapshots",
        f"{SCHEMA}.py13_assessment_heads",
        f"{SCHEMA}.py13_reviews",
        f"{SCHEMA}.py13_review_revisions",
        f"{SCHEMA}.py13_queue_entries",
        f"{SCHEMA}.py13_queue_revisions",
        f"{SCHEMA}.py13_audit_events",
        f"{SCHEMA}.py13_idempotency",
    }
    assert set(PY13Base.metadata.tables) == expected_tables

    # Offline PostgreSQL DDL compilation only (zero DB connection)
    dialect = postgresql.dialect()
    ddls = [str(sa.schema.CreateTable(table).compile(dialect=dialect)) for table in PY13Base.metadata.sorted_tables]
    assert len(ddls) == 15
    assert any("UNIQUE (assessment_id)" in ddl or "uq_py13_queue_assessment" in ddl for ddl in ddls)

    # Verify read-only FK parents in SQLite in-memory with schema translation
    engine = sa.create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {SCHEMA: None, "public": None}})
    with engine.begin() as conn:
        for tbl_name in ("public.organization", "public.dispute_case", "public.dispute_claim", "public.dispute_line_item"):
            CanonicalBase.metadata.tables[tbl_name].create(conn)
        PY13Base.metadata.create_all(conn)
        inspector = sa.inspect(conn)
        created = set(inspector.get_table_names())
        assert {name.split(".", 1)[1] for name in expected_tables} <= created


def test_py13_api_schemas_and_role_matrix_reject_client_authority_and_enforce_segregation():
    # Role matrix separation & 404 concealment
    assert PY13_CONCEAL_HTTP_STATUS == 404
    assert "assessment.execute" in PY13_ROLE_PERMISSIONS["ASSESSOR"]
    assert "review.complete" not in PY13_ROLE_PERMISSIONS["ASSESSOR"]
    assert "queue.assign" not in PY13_ROLE_PERMISSIONS["ASSESSOR"]
    assert "queue.assign" not in PY13_ROLE_PERMISSIONS["REVIEWER"]
    assert {"queue.assign", "queue.reassign", "queue.escalate", "review.reject", "audit.read"} <= PY13_ROLE_PERMISSIONS["SUPERVISOR"]
    assert "assessment.execute" not in PY13_ROLE_PERMISSIONS["GRANT_ADMIN"]
    assert "queue.assign" not in PY13_ROLE_PERMISSIONS["GRANT_ADMIN"]

    body = AssessTriageBody(
        claims=({"claim_id": CLAIM_ID, "claim_number": "CLM-1", "line_ids": (LINE_1,)},),
        negotiation_cycle_id="cycle-1",
        correlation_id="corr-5a",
        prepare_review=True,
        enqueue=True,
    )
    assert body.expected_head_revision == 0 and body.expected_head_digest is None

    # Rejects client-injected rules/priority/tier/actor fields, duplicate claims, and unpaired CAS
    for bad in (
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"},), "correlation_id": "c1", "priority": "CRITICAL"},
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"},), "correlation_id": "c1", "handling_tier": "TIER_1"},
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"},), "correlation_id": "c1", "actor_reference": "spoof"},
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"}, {"claim_id": CLAIM_ID, "claim_number": "CLM-1"}), "correlation_id": "c1"},
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"},), "correlation_id": "c1", "expected_head_revision": 1},
        {"claims": ({"claim_id": CLAIM_ID, "claim_number": "CLM-1"},), "correlation_id": "c1", "caller_scope_hints": {"unknown.field": "x"}},
    ):
        with pytest.raises(ValidationError):
            AssessTriageBody.model_validate(bad)

    qparams = TriageQueueQueryParams(priority=PriorityLevel.LOW, handling_tier=HandlingTier.TIER_1)
    assert qparams.priority == PriorityLevel.LOW and qparams.handling_tier == HandlingTier.TIER_1

    dig = "a" * 64
    evt = TriageAuditEventView(
        event_id=uuid4(),
        dispute_id=DISPUTE_ID,
        assessment_id=None,
        actor_reference="grant-admin",
        operation="grant.provision",
        occurred_at=NOW,
        payload_digest=dig,
    )
    assert evt.operation == "grant.provision"

    with pytest.raises(ValidationError):
        TriageQueueTransitionBody(
            expected_revision=0,
            expected_package_digest=dig,
            assessment_digest=dig,
            action=PY13QueueAction.ASSIGN,
            target_assignee_reference=None,
            rationale="Missing assignee",
            evidence_references=("ev-1",),
        )


def test_py13_review_lifecycle_cas_maker_checker_and_evidence_revalidation():
    res = _governed_case(low_score=10, effort="high")
    assert res.assessment.priority == PriorityLevel.LOW and res.handling_tier == HandlingTier.TIER_1
    assessor = "assessor-1@payer.example"
    reviewer = "reviewer-1@payer.example"
    supervisor = "supervisor-1@payer.example"
    a_dig = snapshot_digest(res.assessment)

    pkg0 = create_py13_review_package(
        res,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        assessment_digest=a_dig,
        assessment_actor_reference=assessor,
    )
    assert pkg0.state == PY13ReviewState.PENDING
    assert pkg0.priority == PriorityLevel.LOW and pkg0.handling_tier == HandlingTier.TIER_1
    assert not pkg0.is_financial_decision and not pkg0.is_settlement_authorization

    # Maker-checker violation: assessor cannot start/complete own review
    with pytest.raises(PY13ReviewWorkflowError) as exc_mc:
        apply_py13_review_transition(
            pkg0,
            actor_reference=assessor,
            occurred_at=NOW + timedelta(minutes=1),
            expected_revision=pkg0.revision,
            expected_package_digest=pkg0.package_digest,
            assessment_digest=a_dig,
            action=PY13ReviewAction.START,
            rationale="Self start",
            evidence_references=("ev-r1",),
        )
    assert exc_mc.value.code == "maker_checker_violation"

    # Revoked evidence fails transition
    with pytest.raises(PY13ReviewWorkflowError) as exc_ev:
        apply_py13_review_transition(
            pkg0,
            actor_reference=reviewer,
            occurred_at=NOW + timedelta(minutes=1),
            expected_revision=pkg0.revision,
            expected_package_digest=pkg0.package_digest,
            assessment_digest=a_dig,
            action=PY13ReviewAction.START,
            rationale="Start review",
            evidence_references=("ev-revoked",),
            evidence_verifier=lambda actor, refs, ts: "ev-revoked" not in refs,
        )
    assert exc_ev.value.code == "evidence_access_denied"

    pkg1 = apply_py13_review_transition(
        pkg0,
        actor_reference=reviewer,
        occurred_at=NOW + timedelta(minutes=2),
        expected_revision=pkg0.revision,
        expected_package_digest=pkg0.package_digest,
        assessment_digest=a_dig,
        action=PY13ReviewAction.START,
        rationale="Begin operational triage review",
        evidence_references=("ev-1",),
        evidence_verifier=lambda actor, refs, ts: True,
    )
    assert pkg1.state == PY13ReviewState.IN_REVIEW and pkg1.revision == 1

    # CAS stale revision fails
    with pytest.raises(PY13ReviewWorkflowError) as exc_cas:
        apply_py13_review_transition(
            pkg1,
            actor_reference=reviewer,
            occurred_at=NOW + timedelta(minutes=3),
            expected_revision=0,
            expected_package_digest=pkg0.package_digest,
            assessment_digest=a_dig,
            action=PY13ReviewAction.COMPLETE,
            disposition=PY13ReviewDisposition.ACKNOWLEDGED,
            rationale="Stale CAS",
            evidence_references=("ev-1",),
        )
    assert exc_cas.value.code == "stale_review"

    pkg2 = apply_py13_review_transition(
        pkg1,
        actor_reference=reviewer,
        occurred_at=NOW + timedelta(minutes=3),
        expected_revision=pkg1.revision,
        expected_package_digest=pkg1.package_digest,
        assessment_digest=a_dig,
        action=PY13ReviewAction.REQUEST_INFORMATION,
        rationale="Need clarified remit",
        evidence_references=("ev-1",),
    )
    assert pkg2.state == PY13ReviewState.PENDING

    pkg3 = apply_py13_review_transition(
        pkg2,
        actor_reference=supervisor,
        occurred_at=NOW + timedelta(minutes=4),
        expected_revision=pkg2.revision,
        expected_package_digest=pkg2.package_digest,
        assessment_digest=a_dig,
        action=PY13ReviewAction.REJECT,
        rationale="Rejected pending missing remittance clarification",
        evidence_references=("ev-2",),
    )
    assert pkg3.state == PY13ReviewState.REJECTED
    # Priority/tier bindings remain strictly un-overwritten on review completion/rejection
    assert pkg3.priority == PriorityLevel.LOW and pkg3.handling_tier == HandlingTier.TIER_1

    # Terminal state rejects transitions
    with pytest.raises(PY13ReviewWorkflowError) as exc_term:
        apply_py13_review_transition(
            pkg3,
            actor_reference=reviewer,
            occurred_at=NOW + timedelta(minutes=5),
            expected_revision=pkg3.revision,
            expected_package_digest=pkg3.package_digest,
            assessment_digest=a_dig,
            action=PY13ReviewAction.START,
            rationale="Cannot reopen",
            evidence_references=("ev-2",),
        )
    assert exc_term.value.code == "invalid_transition"

    # Digest tampering detection
    tampered = pkg3.model_dump(mode="python")
    tampered["priority"] = PriorityLevel.CRITICAL
    with pytest.raises(ValueError):
        PY13ReviewPackage.model_validate(tampered)


def test_py13_queue_assignment_routing_and_priority_tier_independence():
    # 1. LOW urgency + TIER_1 handling stays cleanly separated
    res_low_t1 = _governed_case(low_score=10, effort="high")
    q0 = create_py13_queue_package(
        res_low_t1,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        assessment_digest=snapshot_digest(res_low_t1.assessment),
    )
    assert q0.priority == PriorityLevel.LOW and q0.handling_tier == HandlingTier.TIER_1
    assert q0.queue_type == PY13QueueType.HUMAN_REVIEW and q0.queue_state == PY13QueueState.UNASSIGNED
    assert q0.assigned_to_reference is None

    # 2. HIGH urgency + TIER_3 handling proves orthogonal axes in queue metadata
    res_high_t3 = _governed_case(low_score=75, effort="low")
    q_h3 = create_py13_queue_package(
        res_high_t3,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        assessment_digest=snapshot_digest(res_high_t3.assessment),
    )
    assert q_h3.priority == PriorityLevel.HIGH and q_h3.handling_tier == HandlingTier.TIER_3

    # 3. Overdue blocked evaluation with empty registry -> ESCALATION queue with priority=None, handling_tier=None
    res_overdue = _governed_case(overdue_py08=True, empty_registry=True)
    q_ov = create_py13_queue_package(
        res_overdue,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        assessment_digest=snapshot_digest(res_overdue.assessment),
    )
    assert q_ov.queue_type == PY13QueueType.ESCALATION and q_ov.queue_state == PY13QueueState.ESCALATED
    assert q_ov.priority is None and q_ov.handling_tier is None and q_ov.assigned_to_reference is None

    # 4. Assignment -> duplicate-assign guard -> reassignment -> review -> complete -> close
    sup = "supervisor@payer.example"
    rev_a = "reviewer-a@payer.example"
    rev_b = "reviewer-b@payer.example"
    a_dig = q0.assessment_digest
    grants = {sup, rev_a, rev_b}

    # Ungranted target assignee denied
    with pytest.raises(PY13QueueWorkflowError) as exc_auth:
        apply_py13_queue_transition(
            q0,
            actor_reference=sup,
            occurred_at=NOW + timedelta(minutes=1),
            expected_revision=q0.revision,
            expected_package_digest=q0.package_digest,
            assessment_digest=a_dig,
            action=PY13QueueAction.ASSIGN,
            target_assignee_reference="outsider@other.example",
            rationale="Unauthorized target",
            evidence_references=("ev-q1",),
            assignee_verifier=lambda target, ts: target in grants,
        )
    assert exc_auth.value.code == "assignee_not_authorized"

    q1 = apply_py13_queue_transition(
        q0,
        actor_reference=sup,
        occurred_at=NOW + timedelta(minutes=1),
        expected_revision=q0.revision,
        expected_package_digest=q0.package_digest,
        assessment_digest=a_dig,
        action=PY13QueueAction.ASSIGN,
        target_assignee_reference=rev_a,
        rationale="Assign specialist triage reviewer",
        evidence_references=("ev-q1",),
        assignee_verifier=lambda target, ts: target in grants,
    )
    assert q1.queue_state == PY13QueueState.ASSIGNED and q1.assigned_to_reference == rev_a

    # Cannot ASSIGN again when already assigned (must REASSIGN)
    with pytest.raises(PY13QueueWorkflowError) as exc_already:
        apply_py13_queue_transition(
            q1,
            actor_reference=sup,
            occurred_at=NOW + timedelta(minutes=2),
            expected_revision=q1.revision,
            expected_package_digest=q1.package_digest,
            assessment_digest=a_dig,
            action=PY13QueueAction.ASSIGN,
            target_assignee_reference=rev_b,
            rationale="Duplicate active assignment attempt",
            evidence_references=("ev-q2",),
        )
    assert exc_already.value.code == "already_assigned"

    # Cannot REASSIGN to same assignee
    with pytest.raises(PY13QueueWorkflowError) as exc_dup:
        apply_py13_queue_transition(
            q1,
            actor_reference=sup,
            occurred_at=NOW + timedelta(minutes=2),
            expected_revision=q1.revision,
            expected_package_digest=q1.package_digest,
            assessment_digest=a_dig,
            action=PY13QueueAction.REASSIGN,
            target_assignee_reference=rev_a,
            rationale="Redundant self-reassign",
            evidence_references=("ev-q2",),
        )
    assert exc_dup.value.code == "redundant_reassignment"

    # Reassign to reviewer B
    q2 = apply_py13_queue_transition(
        q1,
        actor_reference=sup,
        occurred_at=NOW + timedelta(minutes=2),
        expected_revision=q1.revision,
        expected_package_digest=q1.package_digest,
        assessment_digest=a_dig,
        action=PY13QueueAction.REASSIGN,
        target_assignee_reference=rev_b,
        rationale="Reassign due to specialist caseload",
        evidence_references=("ev-q2",),
        assignee_verifier=lambda target, ts: target in grants,
    )
    assert q2.assigned_to_reference == rev_b

    # Non-assignee cannot start review
    with pytest.raises(PY13QueueWorkflowError) as exc_who:
        apply_py13_queue_transition(
            q2,
            actor_reference=rev_a,
            occurred_at=NOW + timedelta(minutes=3),
            expected_revision=q2.revision,
            expected_package_digest=q2.package_digest,
            assessment_digest=a_dig,
            action=PY13QueueAction.START_REVIEW,
            rationale="Wrong reviewer",
            evidence_references=("ev-q3",),
        )
    assert exc_who.value.code == "assignee_mismatch"

    # Escalate + complete + close cleanly
    q3 = apply_py13_queue_transition(
        q2,
        actor_reference=rev_b,
        occurred_at=NOW + timedelta(minutes=3),
        expected_revision=q2.revision,
        expected_package_digest=q2.package_digest,
        assessment_digest=a_dig,
        action=PY13QueueAction.START_REVIEW,
        rationale="Review started",
        evidence_references=("ev-q3",),
    )
    q4 = apply_py13_queue_transition(
        q3,
        actor_reference=rev_b,
        occurred_at=NOW + timedelta(minutes=4),
        expected_revision=q3.revision,
        expected_package_digest=q3.package_digest,
        assessment_digest=a_dig,
        action=PY13QueueAction.COMPLETE,
        rationale="Queue review finished",
        evidence_references=("ev-q4",),
    )
    q5 = apply_py13_queue_transition(
        q4,
        actor_reference=sup,
        occurred_at=NOW + timedelta(minutes=5),
        expected_revision=q4.revision,
        expected_package_digest=q4.package_digest,
        assessment_digest=a_dig,
        action=PY13QueueAction.CLOSE,
        rationale="Closed after triage review",
        evidence_references=("ev-q5",),
    )
    assert q5.queue_state == PY13QueueState.CLOSED and q5.assigned_to_reference is None
    assert len(q5.history) == 5

    # Tampered queue package fails integrity check
    raw_q = q5.model_dump(mode="python")
    raw_q["handling_tier"] = HandlingTier.TIER_3
    with pytest.raises(ValueError):
        PY13QueuePackage.model_validate(raw_q)
