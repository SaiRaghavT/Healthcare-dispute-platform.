"""Offline PY-16 Stage 5A ORM, API contract, review/queue lifecycle, reassessment, and handoff tests."""
from datetime import timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

import test_py13_rule_governance as source
from test_py16_idr_readiness import config as py16_config, passing_context, run_py16
from test_py16_rule_governance import (  # noqa: F401
    make_governance_context,
    make_bundle,
    readiness_governed,
    scoped_stack,
    governed,
    example,
    trusted_stack,
    _execute_governed,
)

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
)
from app.modules.payer_preidr.py15_security import scope_key as compute_scope_key
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import StrategyClass
from app.modules.payer_preidr.agents.py16_idr_readiness import (
    PRODUCTION_READINESS_REGISTRY,
    PY16BlockerState,
    PY16DownstreamHandoffPackage,
    PY16HandoffError,
    PY16HandoffStatus,
    PY16QueueAction,
    PY16QueueState,
    PY16QueueType,
    PY16QueueWorkflowError,
    PY16ReviewAction,
    PY16ReviewDisposition,
    PY16ReviewPackage,
    PY16ReviewState,
    PY16ReviewWorkflowError,
    REQUIRED_UPSTREAM_PIN_SOURCES,
    apply_py16_queue_transition,
    apply_py16_review_transition,
    build_py16_corrective_action,
    build_py16_reassessment_event,
    create_py16_queue_package,
    create_py16_review_package,
    extract_py16_blockers,
    prepare_py16_downstream_handoff,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import ReadinessStatus
from app.modules.payer_preidr.py16_api_schemas import (
    PY16_ROLE_PERMISSIONS,
    CreateReadinessAssessmentBody,
    CreateReviewPackageBody,
    PrepareDownstreamHandoffBody,
    QueueTransitionBody,
    RecordCorrectiveActionBody,
    RequestReassessmentBody,
    TransitionReviewBody,
)
from app.modules.payer_preidr.py16_persistence_models import (
    IMMUTABLE_TABLES,
    MUTABLE_HEAD_TABLES,
    PY16Base,
    SCHEMA,
)


def _approved_audit_and_review(stack):
    audit = _execute_governed(stack)
    assert audit.status == "SELECTED", audit.explanation
    scope = stack["context"].scope
    sk = compute_scope_key(scope)
    shared_ref = str(source.DOC_SHARED)
    review0 = create_py16_review_package(
        audit,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope_key=sk,
        assessment_revision=1,
        assessment_digest=audit.scoped.assessment_digest,
        assessment_actor_reference="maker-assessor",
        verified_evidence_references=(shared_ref,),
    )
    t1 = source.NOW + timedelta(minutes=1)
    t2 = source.NOW + timedelta(minutes=2)
    review1 = apply_py16_review_transition(
        review0,
        actor_reference="independent-reviewer",
        actor_role="REVIEWER",
        occurred_at=t1,
        expected_revision=0,
        expected_package_digest=review0.package_digest,
        assessment_id=review0.assessment_id,
        assessment_revision=1,
        assessment_digest=review0.assessment_digest,
        action=PY16ReviewAction.START,
        rationale="Starting independent readiness review.",
        evidence_references=(shared_ref,),
        current_head_revision=1,
    )
    review2 = apply_py16_review_transition(
        review1,
        actor_reference="independent-reviewer",
        actor_role="REVIEWER",
        occurred_at=t2,
        expected_revision=1,
        expected_package_digest=review1.package_digest,
        assessment_id=review1.assessment_id,
        assessment_revision=1,
        assessment_digest=review1.assessment_digest,
        action=PY16ReviewAction.COMPLETE,
        disposition=PY16ReviewDisposition.APPROVED_FOR_HANDOFF,
        rationale="Verified canonical, upstream, policy, and evidence bindings.",
        evidence_references=(shared_ref,),
        current_head_revision=1,
        evidence_verifier=lambda actor, refs, ts: shared_ref in refs,
    )
    pins = {pin.source: pin.payload_digest for pin in stack["context"].pins}
    return audit, scope, sk, pins, review2


def test_orm_metadata_schema_boundaries_and_constraints():
    expected_tables = {
        f"{SCHEMA}.py16_access_grants",
        f"{SCHEMA}.py16_grant_audit_events",
        f"{SCHEMA}.py16_policy_bundles",
        f"{SCHEMA}.py16_release_records",
        f"{SCHEMA}.py16_assessments",
        f"{SCHEMA}.py16_scope_members",
        f"{SCHEMA}.py16_source_pins",
        f"{SCHEMA}.py16_evaluation_snapshots",
        f"{SCHEMA}.py16_assessment_heads",
        f"{SCHEMA}.py16_evidence_records",
        f"{SCHEMA}.py16_review_packages",
        f"{SCHEMA}.py16_review_events",
        f"{SCHEMA}.py16_readiness_blockers",
        f"{SCHEMA}.py16_corrective_actions",
        f"{SCHEMA}.py16_reassessment_events",
        f"{SCHEMA}.py16_escalation_queues",
        f"{SCHEMA}.py16_escalation_queue_events",
        f"{SCHEMA}.py16_handoff_records",
        f"{SCHEMA}.py16_idempotency",
        f"{SCHEMA}.py16_audit_events",
    }
    assert set(PY16Base.metadata.tables) == expected_tables
    assert MUTABLE_HEAD_TABLES == frozenset(
        {
            "py16_access_grants",
            "py16_assessment_heads",
            "py16_review_packages",
            "py16_escalation_queues",
        }
    )
    assert len(IMMUTABLE_TABLES) == 16
    assert not (IMMUTABLE_TABLES & MUTABLE_HEAD_TABLES)

    # Check non-submission-authorization constraints exist on both assessments and handoffs
    assess_checks = {c.name for c in PY16Base.metadata.tables[f"{SCHEMA}.py16_assessments"].constraints}
    handoff_checks = {c.name for c in PY16Base.metadata.tables[f"{SCHEMA}.py16_handoff_records"].constraints}
    assert "ck_py16_assessment_no_auto_submit" in assess_checks
    assert "ck_py16_handoff_no_auto_submit" in handoff_checks


@pytest.mark.parametrize(
    "injected",
    ["actor_reference", "policy", "registry", "handling_tier", "is_submission_authorization"],
)
def test_api_schemas_reject_client_authority_and_unpaired_cas(injected):
    claim = dict(claim_id=uuid4(), claim_number="CLM-1", line_ids=())
    with pytest.raises(ValidationError):
        CreateReadinessAssessmentBody.model_validate(
            dict(
                claims=[claim],
                negotiation_cycle_id="cyc-1",
                correlation_id="corr-1",
                **{injected: "untrusted"},
            )
        )
    for rev, dig in [(0, "a" * 64), (1, None)]:
        with pytest.raises(ValidationError):
            CreateReadinessAssessmentBody.model_validate(
                dict(
                    claims=[claim],
                    negotiation_cycle_id="cyc-1",
                    correlation_id="corr-1",
                    expected_head_revision=rev,
                    expected_head_digest=dig,
                )
            )

    # Duplicate claim / evidence rejection and role segregation
    with pytest.raises(ValidationError):
        CreateReadinessAssessmentBody.model_validate(
            dict(claims=[claim, claim], negotiation_cycle_id="cyc-1", correlation_id="corr-1")
        )
    assert PY16_ROLE_PERMISSIONS["GRANT_ADMIN"] == frozenset({"grant.manage", "audit.read"})
    assert "review.complete" not in PY16_ROLE_PERMISSIONS["ASSESSOR"]
    assert "assessment.execute" not in PY16_ROLE_PERMISSIONS["REVIEWER"]
    assert "handoff.prepare" not in PY16_ROLE_PERMISSIONS["REVIEWER"]

    # Queue ASSIGN/REASSIGN require explicit target_assignee_reference
    with pytest.raises(ValidationError):
        QueueTransitionBody.model_validate(
            dict(
                expected_revision=0,
                expected_package_digest="a" * 64,
                assessment_id=uuid4(),
                assessment_revision=1,
                assessment_digest="b" * 64,
                action=PY16QueueAction.ASSIGN,
                rationale="Missing assignee",
                evidence_references=["doc-1"],
            )
        )
    # CreateReviewPackageBody / PrepareDownstreamHandoffBody reject extra fields
    with pytest.raises(ValidationError):
        CreateReviewPackageBody.model_validate(
            dict(assessment_id=uuid4(), assessment_revision=1, assessment_digest="a" * 64, state="COMPLETED")
        )
    with pytest.raises(ValidationError):
        PrepareDownstreamHandoffBody.model_validate(
            dict(
                assessment_id=uuid4(),
                assessment_revision=1,
                assessment_digest="a" * 64,
                review_id=uuid4(),
                review_package_digest="b" * 64,
                expected_head_revision=1,
                expected_head_digest="a" * 64,
                rationale="ok",
                is_submission_authorization=True,
            )
        )
    assert TransitionReviewBody is not None
    assert RecordCorrectiveActionBody is not None
    assert RequestReassessmentBody is not None


def test_review_lifecycle_maker_checker_stale_revision_and_evidence_revocation(readiness_governed):
    audit, scope, sk, _, review2 = _approved_audit_and_review(readiness_governed)
    assert review2.state == PY16ReviewState.COMPLETED
    assert review2.disposition == PY16ReviewDisposition.APPROVED_FOR_HANDOFF
    assert review2.is_submission_authorization is False

    shared_ref = str(source.DOC_SHARED)
    review0 = create_py16_review_package(
        audit,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope_key=sk,
        assessment_revision=1,
        assessment_digest=audit.scoped.assessment_digest,
        assessment_actor_reference="maker-assessor",
        verified_evidence_references=(shared_ref,),
    )
    assert review0.state == PY16ReviewState.PENDING

    # Invalid direct COMPLETE from PENDING rejected
    with pytest.raises(PY16ReviewWorkflowError) as exc_jump:
        apply_py16_review_transition(
            review0,
            actor_reference="independent-reviewer",
            actor_role="REVIEWER",
            occurred_at=source.NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=review0.package_digest,
            assessment_id=review0.assessment_id,
            assessment_revision=1,
            assessment_digest=review0.assessment_digest,
            action=PY16ReviewAction.COMPLETE,
            disposition=PY16ReviewDisposition.APPROVED_FOR_HANDOFF,
            rationale="Skipping IN_REVIEW",
            evidence_references=(shared_ref,),
        )
    assert exc_jump.value.code == "invalid_transition"

    # Maker-checker blocks assessment creator across reviewer actions
    with pytest.raises(PY16ReviewWorkflowError) as exc_mc:
        apply_py16_review_transition(
            review0,
            actor_reference="maker-assessor",
            actor_role="SUPERVISOR",
            occurred_at=source.NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=review0.package_digest,
            assessment_id=review0.assessment_id,
            assessment_revision=1,
            assessment_digest=review0.assessment_digest,
            action=PY16ReviewAction.START,
            rationale="Self-review blocked",
            evidence_references=(shared_ref,),
        )
    assert exc_mc.value.code == "maker_checker_violation"

    # ASSESSOR or GRANT_ADMIN cannot complete reviews
    with pytest.raises(PY16ReviewWorkflowError) as exc_role:
        apply_py16_review_transition(
            review0,
            actor_reference="other-assessor",
            actor_role="ASSESSOR",
            occurred_at=source.NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=review0.package_digest,
            assessment_id=review0.assessment_id,
            assessment_revision=1,
            assessment_digest=review0.assessment_digest,
            action=PY16ReviewAction.START,
            rationale="Assessor cannot review",
            evidence_references=(shared_ref,),
        )
    assert exc_role.value.code == "forbidden_role"

    # Evidence revocation blocks COMPLETE
    review1 = apply_py16_review_transition(
        review0,
        actor_reference="independent-reviewer",
        actor_role="REVIEWER",
        occurred_at=source.NOW + timedelta(minutes=1),
        expected_revision=0,
        expected_package_digest=review0.package_digest,
        assessment_id=review0.assessment_id,
        assessment_revision=1,
        assessment_digest=review0.assessment_digest,
        action=PY16ReviewAction.START,
        rationale="Started review",
        evidence_references=(shared_ref,),
        current_head_revision=1,
    )
    with pytest.raises(PY16ReviewWorkflowError) as exc_ev:
        apply_py16_review_transition(
            review1,
            actor_reference="independent-reviewer",
            actor_role="REVIEWER",
            occurred_at=source.NOW + timedelta(minutes=2),
            expected_revision=1,
            expected_package_digest=review1.package_digest,
            assessment_id=review1.assessment_id,
            assessment_revision=1,
            assessment_digest=review1.assessment_digest,
            action=PY16ReviewAction.COMPLETE,
            disposition=PY16ReviewDisposition.APPROVED_FOR_HANDOFF,
            rationale="Approve without valid evidence",
            evidence_references=(shared_ref,),
            current_head_revision=1,
            evidence_verifier=lambda *_a: False,
        )
    assert exc_ev.value.code == "evidence_access_denied"

    # Stale revision cannot approve older review package
    with pytest.raises(PY16ReviewWorkflowError) as exc_stale:
        apply_py16_review_transition(
            review1,
            actor_reference="independent-reviewer",
            actor_role="REVIEWER",
            occurred_at=source.NOW + timedelta(minutes=2),
            expected_revision=1,
            expected_package_digest=review1.package_digest,
            assessment_id=review1.assessment_id,
            assessment_revision=1,
            assessment_digest=review1.assessment_digest,
            action=PY16ReviewAction.COMPLETE,
            disposition=PY16ReviewDisposition.APPROVED_FOR_HANDOFF,
            rationale="Head already moved to revision 2",
            evidence_references=(shared_ref,),
            current_head_revision=2,
            evidence_verifier=lambda *_a: True,
        )
    assert exc_stale.value.code == "stale_assessment_revision"

    # Reject terminal state blocks further transitions, REQUEST_INFORMATION returns IN_REVIEW -> PENDING
    back_to_pending = apply_py16_review_transition(
        review1,
        actor_reference="independent-reviewer",
        actor_role="REVIEWER",
        occurred_at=source.NOW + timedelta(minutes=2),
        expected_revision=1,
        expected_package_digest=review1.package_digest,
        assessment_id=review1.assessment_id,
        assessment_revision=1,
        assessment_digest=review1.assessment_digest,
        action=PY16ReviewAction.REQUEST_INFORMATION,
        rationale="Need supplemental remittance document",
        evidence_references=(shared_ref,),
        current_head_revision=1,
    )
    assert back_to_pending.state == PY16ReviewState.PENDING
    rejected = apply_py16_review_transition(
        back_to_pending,
        actor_reference="independent-reviewer",
        actor_role="REVIEWER",
        occurred_at=source.NOW + timedelta(minutes=3),
        expected_revision=2,
        expected_package_digest=back_to_pending.package_digest,
        assessment_id=back_to_pending.assessment_id,
        assessment_revision=1,
        assessment_digest=back_to_pending.assessment_digest,
        action=PY16ReviewAction.REJECT,
        rationale="Readiness rejected after supplemental check",
        evidence_references=(shared_ref,),
    )
    assert rejected.state == PY16ReviewState.REJECTED
    with pytest.raises(PY16ReviewWorkflowError):
        apply_py16_review_transition(
            rejected,
            actor_reference="independent-reviewer",
            actor_role="REVIEWER",
            occurred_at=source.NOW + timedelta(minutes=4),
            expected_revision=3,
            expected_package_digest=rejected.package_digest,
            assessment_id=rejected.assessment_id,
            assessment_revision=1,
            assessment_digest=rejected.assessment_digest,
            action=PY16ReviewAction.START,
            rationale="Cannot reopen terminal rejected review",
            evidence_references=(shared_ref,),
        )

    # Tampered review digest rejected
    with pytest.raises(ValidationError):
        PY16ReviewPackage(**{**review2.model_dump(), "handling_tier": "TIER_3"})


def test_escalation_queue_cas_single_assignee_and_grant_checks(readiness_governed):
    audit, scope, sk, _, _ = _approved_audit_and_review(readiness_governed)
    shared_ref = str(source.DOC_SHARED)
    queue0 = create_py16_queue_package(
        audit,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope_key=sk,
        assessment_revision=1,
        assessment_digest=audit.scoped.assessment_digest,
        assessment_actor_reference="maker-assessor",
        blocker_count=1,
    )
    assert queue0.queue_type == PY16QueueType.HUMAN_REVIEW
    assert queue0.queue_state == PY16QueueState.UNASSIGNED

    # Creator cannot be assigned to HUMAN_REVIEW queue; expired assignee grant blocked
    with pytest.raises(PY16QueueWorkflowError) as exc_creator:
        apply_py16_queue_transition(
            queue0,
            actor_reference="supervisor-1",
            occurred_at=source.NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=queue0.package_digest,
            assessment_id=queue0.assessment_id,
            assessment_revision=1,
            assessment_digest=queue0.assessment_digest,
            action=PY16QueueAction.ASSIGN,
            target_assignee_reference="maker-assessor",
            rationale="Cannot self-review",
            evidence_references=(shared_ref,),
        )
    assert exc_creator.value.code == "maker_checker_violation"

    with pytest.raises(PY16QueueWorkflowError) as exc_exp:
        apply_py16_queue_transition(
            queue0,
            actor_reference="supervisor-1",
            occurred_at=source.NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=queue0.package_digest,
            assessment_id=queue0.assessment_id,
            assessment_revision=1,
            assessment_digest=queue0.assessment_digest,
            action=PY16QueueAction.ASSIGN,
            target_assignee_reference="expired-reviewer",
            assignee_verifier=lambda *_a: False,
            rationale="Grant expired",
            evidence_references=(shared_ref,),
        )
    assert exc_exp.value.code == "unauthorized_assignee"

    q1 = apply_py16_queue_transition(
        queue0,
        actor_reference="supervisor-1",
        occurred_at=source.NOW + timedelta(minutes=1),
        expected_revision=0,
        expected_package_digest=queue0.package_digest,
        assessment_id=queue0.assessment_id,
        assessment_revision=1,
        assessment_digest=queue0.assessment_digest,
        action=PY16QueueAction.ASSIGN,
        target_assignee_reference="reviewer-a",
        assignee_verifier=lambda *_a: True,
        rationale="Assigned independent reviewer",
        evidence_references=(shared_ref,),
    )
    assert q1.queue_state == PY16QueueState.ASSIGNED
    assert q1.assigned_to_reference == "reviewer-a"

    # Stale CAS fails when updating advanced queue q1 with old revision 0
    with pytest.raises(PY16QueueWorkflowError) as exc_cas:
        apply_py16_queue_transition(
            q1,
            actor_reference="supervisor-1",
            occurred_at=source.NOW + timedelta(minutes=2),
            expected_revision=0,
            expected_package_digest=queue0.package_digest,
            assessment_id=queue0.assessment_id,
            assessment_revision=1,
            assessment_digest=queue0.assessment_digest,
            action=PY16QueueAction.ASSIGN,
            target_assignee_reference="reviewer-b",
            rationale="Concurrent race must fail",
            evidence_references=(shared_ref,),
        )
    assert exc_cas.value.code == "stale_queue"

    q2 = apply_py16_queue_transition(
        q1,
        actor_reference="supervisor-1",
        occurred_at=source.NOW + timedelta(minutes=2),
        expected_revision=1,
        expected_package_digest=q1.package_digest,
        assessment_id=q1.assessment_id,
        assessment_revision=1,
        assessment_digest=q1.assessment_digest,
        action=PY16QueueAction.REASSIGN,
        target_assignee_reference="reviewer-b",
        assignee_verifier=lambda *_a: True,
        rationale="Reassigned single active owner",
        evidence_references=(shared_ref,),
    )
    assert q2.assigned_to_reference == "reviewer-b"


def test_corrective_action_reassessment_invalidation_and_handoff_restrictions(readiness_governed):
    audit, scope, sk, pins, review2 = _approved_audit_and_review(readiness_governed)
    shared_ref = str(source.DOC_SHARED)

    # Blocked readiness evaluation extracts deterministic blockers and blocks APPROVED_FOR_HANDOFF
    no_ev_audit = _execute_governed(readiness_governed, payload={**readiness_governed["payload"], "evidence": []})
    blockers = extract_py16_blockers(no_ev_audit, assessment_digest=no_ev_audit.scoped.assessment_digest)
    assert len(blockers) >= 1
    action = build_py16_corrective_action(
        blocker=blockers[0],
        dispute_id=scope.dispute_id,
        actor_reference="maker-assessor",
        actor_role="ASSESSOR",
        occurred_at=source.NOW + timedelta(minutes=5),
        action_summary="Attached verified canonical remittance proof for reassessment.",
        target_status=PY16BlockerState.RESOLVED,
        evidence_references=(shared_ref,),
    )
    assert action.requires_reassessment is True

    # Approved review + current bindings prepare valid non-authorizing handoff
    handoff_time = source.NOW + timedelta(minutes=10)
    handoff = prepare_py16_downstream_handoff(
        audit,
        scope=scope,
        scope_key=sk,
        assessment_revision=1,
        assessment_digest=audit.scoped.assessment_digest,
        current_head_revision=1,
        current_head_digest=audit.scoped.assessment_digest,
        review_package=review2,
        upstream_pins=pins,
        prepared_by_reference="maker-assessor",
        prepared_by_role="ASSESSOR",
        prepared_at=handoff_time,
        rationale="Prepared for downstream human IDR submission review queue.",
        grant_verifier=lambda *_a: True,
        policy_verifier=lambda *_a: True,
        evidence_verifier=lambda *_a: True,
        provider_verifier=lambda *_a: True,
    )
    assert handoff.status == PY16HandoffStatus.PREPARED
    assert handoff.is_submission_authorization is False
    assert handoff.is_filing_authorization is False
    assert handoff.is_legal_determination is False
    assert handoff.is_payment_authorization is False
    assert set(handoff.upstream_pin_digests) == REQUIRED_UPSTREAM_PIN_SOURCES

    # Tampered handoff digest rejected
    with pytest.raises(ValidationError):
        PY16DownstreamHandoffPackage(**{**handoff.model_dump(), "bundle_version": "forged"})

    # Triggering reassessment invalidates COMPLETED review into REASSESSMENT_REQUIRED and blocks handoff
    reassessment, invalidated_review = build_py16_reassessment_event(
        dispute_id=scope.dispute_id,
        scope_key=sk,
        prior_assessment_id=audit.assessment.assessment_id,
        prior_assessment_revision=1,
        prior_assessment_digest=audit.scoped.assessment_digest,
        requested_by_reference="maker-assessor",
        requested_by_role="ASSESSOR",
        requested_at=source.NOW + timedelta(minutes=11),
        trigger_reason="New supplemental EOB uploaded; full reassessment required.",
        evidence_references=(shared_ref,),
        prior_review=review2,
        corrective_action_ids=(action.action_id,),
    )
    assert reassessment.prior_review_digest == review2.package_digest
    assert invalidated_review.state == PY16ReviewState.REASSESSMENT_REQUIRED

    for kw_override, expected_code in [
        ({"review_package": invalidated_review}, "review_not_approved"),
        ({"current_head_revision": 2}, "stale_assessment"),
        ({"grant_verifier": lambda *_a: False}, "grant_invalid"),
        ({"policy_verifier": lambda *_a: False}, "policy_revoked"),
        ({"evidence_verifier": lambda *_a: False}, "evidence_revoked"),
        ({"provider_verifier": lambda *_a: False}, "provider_revoked"),
        ({"has_active_reassessment": True}, "reassessment_pending"),
        ({"open_blocker_count": 1}, "unresolved_blockers"),
        ({"upstream_pins": {k: v for k, v in pins.items() if k != "PY-15-HISTORY"}}, "missing_upstream_pins"),
    ]:
        kwargs = dict(
            scope=scope,
            scope_key=sk,
            assessment_revision=1,
            assessment_digest=audit.scoped.assessment_digest,
            current_head_revision=1,
            current_head_digest=audit.scoped.assessment_digest,
            review_package=review2,
            upstream_pins=pins,
            prepared_by_reference="maker-assessor",
            prepared_by_role="ASSESSOR",
            prepared_at=source.NOW + timedelta(minutes=12),
            rationale="Hostile prerequisite check",
            grant_verifier=lambda *_a: True,
            policy_verifier=lambda *_a: True,
            evidence_verifier=lambda *_a: True,
            provider_verifier=lambda *_a: True,
        )
        kwargs.update(kw_override)
        with pytest.raises(PY16HandoffError) as exc_h:
            prepare_py16_downstream_handoff(audit, **kwargs)
        assert exc_h.value.code == expected_code


def test_production_registry_inactive_and_legacy_run_py16_compatible():
    assert PRODUCTION_READINESS_REGISTRY.version == "py16-empty-production-v1"
    assert PRODUCTION_READINESS_REGISTRY.bundles == ()
    py15_result = run_py15({"dispute_id": "D-16", "claim_id": "CL-16", "claim_number": "CL-16"}).model_copy(
        update={
            "recommendation_status": "RECOMMENDED",
            "strategy": StrategyClass.NEGOTIATE,
            "should_consider_negotiating": True,
            "human_review_required": False,
            "human_review_reasons": [],
            "missing_information": [],
        }
    )
    legacy = run_py16(
        {
            "dispute_id": "D-16",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00",
            **passing_context(
                py15_negotiation_result=py15_result,
                evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "ev://1"}],
            ),
        },
        config=py16_config(),
    )
    assert legacy.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert legacy.is_submission_authorization is False
