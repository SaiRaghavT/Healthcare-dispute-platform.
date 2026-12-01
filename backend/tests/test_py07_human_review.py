"""Synthetic PY-07 review workflow tests; no real reviewers or legal decisions."""
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import TrustedGovernanceContext, run_governed_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.pathway_service import screen_candidate_pathways
from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import (
    PY07HumanReviewPackage, ReviewAction, ReviewAuthorizationSnapshot, ReviewCommand,
    ReviewDisposition, ReviewIssueResolution, ReviewPermission, VerifiedReviewEvidence,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_service import (
    ReviewAuthorizationError, ReviewWorkflowError, TrustedReviewContext,
    prepare_py07_review, record_py07_review_action,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from app.modules.payer_preidr.graph import orchestrator


AS_OF = datetime(2026, 7, 1, 10, tzinfo=timezone.utc)
CREATED = AS_OF + timedelta(minutes=1)
EXPIRES = AS_OF + timedelta(days=1)
REVIEWER, VERIFIER, RESOLVER = "synthetic-reviewer", "synthetic-verifier", "synthetic-resolver"


def automated(**changes):
    return EligibilityAssessmentResponse.model_validate({
        "dispute_id": "SYNTH-REVIEW", "assessment_id": "00000000-0000-0000-0000-000000000601",
        "correlation_id": "synthetic-review-correlation", "assessment_status": "PASS",
        "potential_federal_idr_eligibility": True, "human_review_required": False,
        "assessment_timestamp": AS_OF, "ruleset_version": "synthetic-fixture-only",
        "evidence_references": ["evidence-1"], "rule_evaluations": [{
            "rule_id": "synthetic-rule", "rule_version": "fixture-v1", "source_reference": "test-fixture://not-a-legal-rule",
            "status": "PASS", "explanation": "Synthetic fixture", "human_review_required": False,
        }], **changes,
    })


def package(**changes):
    return prepare_py07_review(automated(**changes), review_id="synthetic-review-1", created_at=CREATED,
                                assessment_valid_until=EXPIRES)


def command(pkg, action="START", **changes):
    action = ReviewAction(action)
    disposition = {ReviewAction.COMPLETE: ReviewDisposition.REVIEW_RECORDED,
                   ReviewAction.REQUEST_INFORMATION: ReviewDisposition.NEEDS_MORE_INFORMATION,
                   ReviewAction.CANCEL: ReviewDisposition.CANCELLED}.get(action)
    return ReviewCommand.model_validate({
        "request_id": f"synthetic-request-{pkg.revision + 1}", "review_id": pkg.review_id,
        "assessment_digest": pkg.assessment.digest, "expected_revision": pkg.revision,
        "expected_package_digest": pkg.digest, "actor_reference": REVIEWER,
        "occurred_at": CREATED + timedelta(minutes=pkg.revision + 1), "action": action,
        "disposition": disposition, "rationale": "Explicit synthetic review action",
        "evidence_references": pkg.assessment.evidence_references if action == ReviewAction.COMPLETE else (),
        **changes,
    })


def context(pkg, cmd, *, verified=False, resolved=False, **changes):
    refs = pkg.assessment.evidence_references or ("new-supporting-evidence",)
    receipts = tuple(VerifiedReviewEvidence(
        review_id=pkg.review_id, assessment_digest=pkg.assessment.digest, evidence_reference=ref,
        content_sha256="a" * 64, verification_reference="synthetic-verification-record",
        verified_by_reference=VERIFIER, verified_at=CREATED + timedelta(seconds=10),
        valid_until=EXPIRES, available=True,
    ) for ref in refs) if verified else ()
    resolutions = tuple(ReviewIssueResolution(
        review_id=pkg.review_id, assessment_digest=pkg.assessment.digest, issue_id=issue.issue_id,
        resolver_reference=RESOLVER, resolved_at=CREATED + timedelta(minutes=1),
        rationale="Explicit synthetic resolution backed by verified evidence", evidence_references=refs,
    ) for issue in pkg.assessment.issues if issue.kind != "unverified_evidence") if resolved else ()
    authorization = ReviewAuthorizationSnapshot.model_validate({
        "authenticated_subject": cmd.actor_reference, "authorization_reference": "synthetic-policy-reference",
        "authorized_reviewer_references": frozenset({REVIEWER}), "permissions": frozenset(ReviewPermission),
        "authorized_review_ids": frozenset({pkg.review_id}), "current_assessment_digest": pkg.assessment.digest,
        "current_package_digest": pkg.digest, "current_revision": pkg.revision,
        "evaluated_at": cmd.occurred_at + timedelta(seconds=1),
        "authorized_evidence_verifier_references": frozenset({VERIFIER}),
        "authorized_resolver_references": frozenset({RESOLVER}),
        "evidence_receipts": receipts, "issue_resolutions": resolutions, **changes,
    })
    return TrustedReviewContext(authorization)


def start(pkg=None):
    pkg = pkg or package()
    cmd = command(pkg)
    return record_py07_review_action(pkg, cmd, context=context(pkg, cmd))


def test_preparation_contains_identifiers_versions_reasons_and_no_human_action():
    original = automated()
    snapshot = original.model_dump(mode="python")
    pkg = prepare_py07_review(original, review_id="synthetic-review-1", created_at=CREATED, assessment_valid_until=EXPIRES)
    assert pkg.state == "PENDING" and pkg.revision == 0
    assert pkg.active_reviewer is None and pkg.history == ()
    assert pkg.assessment.dispute_id == original.dispute_id
    assert pkg.assessment.assessment_id == original.assessment_id
    assert pkg.assessment.correlation_id == original.correlation_id
    assert pkg.assessment.eligibility_ruleset_version == original.ruleset_version
    assert pkg.assessment.rule_versions[0].version == "fixture-v1"
    assert pkg.assessment.evidence_references == ("evidence-1",)
    assert "evidence_verification_required" in pkg.assessment.review_reasons
    assert original.model_dump(mode="python") == snapshot
    assert not pkg.is_legal_determination


def test_complete_review_requires_start_and_explicit_verified_evidence():
    pending = package()
    active = start(pending)
    cmd = command(active, "COMPLETE")
    complete = record_py07_review_action(active, cmd, context=context(active, cmd, verified=True))
    assert pending.state == "PENDING" and active.state == "IN_REVIEW"
    assert complete.state == "COMPLETED" and complete.revision == 2
    assert complete.history[-1].command.disposition == "REVIEW_RECORDED"
    assert complete.history[-1].command.actor_reference == REVIEWER
    assert complete.assessment.digest == pending.assessment.digest
    assert complete.assessment.eligibility == pending.assessment.eligibility
    assert complete.history[-1].authorization.evidence_receipts[0].verification_reference == "synthetic-verification-record"


def test_observations_are_separate_from_decisions_and_never_edit_automation():
    active = start()
    cmd = command(active, "OBSERVE", observations=[{
        "note": "Synthetic reviewer observation", "fact_path": "plan.funding_type", "evidence_references": ["evidence-1"],
    }])
    result = record_py07_review_action(active, cmd, context=context(active, cmd))
    assert result.state == "IN_REVIEW" and result.revision == 2
    assert result.history[-1].command.disposition is None
    assert result.history[-1].command.observations[0].note == "Synthetic reviewer observation"
    assert result.assessment == active.assessment


def test_request_information_resume_and_complete():
    active = start()
    ask = command(active, "REQUEST_INFORMATION")
    waiting = record_py07_review_action(active, ask, context=context(active, ask))
    assert waiting.state == "NEEDS_MORE_INFORMATION"
    resume = command(waiting)
    resumed = record_py07_review_action(waiting, resume, context=context(waiting, resume))
    assert resumed.state == "IN_REVIEW"
    done = command(resumed, "COMPLETE")
    result = record_py07_review_action(resumed, done, context=context(resumed, done, verified=True))
    assert result.state == "COMPLETED"
    assert [e.sequence for e in result.history] == [1, 2, 3, 4]


@pytest.mark.parametrize("initial", ["PENDING", "IN_REVIEW", "NEEDS_MORE_INFORMATION"])
def test_authorized_cancellation_is_explicit_and_terminal(initial):
    pkg = package()
    if initial != "PENDING": pkg = start(pkg)
    if initial == "NEEDS_MORE_INFORMATION":
        ask = command(pkg, "REQUEST_INFORMATION")
        pkg = record_py07_review_action(pkg, ask, context=context(pkg, ask))
    cmd = command(pkg, "CANCEL")
    cancelled = record_py07_review_action(pkg, cmd, context=context(pkg, cmd))
    assert cancelled.state == "CANCELLED"
    assert cancelled.history[-1].command.disposition == "CANCELLED"
    retry = command(cancelled)
    with pytest.raises(ReviewWorkflowError, match="not valid"):
        record_py07_review_action(cancelled, retry, context=context(cancelled, retry))


@pytest.mark.parametrize("updates", [
    {"authorized_reviewer_references": frozenset()}, {"permissions": frozenset()},
    {"authorized_review_ids": frozenset()}, {"authenticated_subject": "other"},
    {"authorized_review_ids": frozenset({"other-review"})},
])
def test_identity_alone_and_incomplete_authorization_fail_closed(updates):
    pkg, cmd = package(), command(package())
    with pytest.raises(ReviewAuthorizationError):
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, **updates))
    assert pkg.state == "PENDING"


@pytest.mark.parametrize("invalid_context", [None, {}, {"authenticated_subject": REVIEWER}])
def test_untrusted_context_is_not_accepted(invalid_context):
    pkg = package()
    with pytest.raises(ReviewAuthorizationError):
        record_py07_review_action(pkg, command(pkg), context=invalid_context)


def test_assigned_reviewer_cannot_be_silently_replaced():
    pkg = start()
    cmd = command(pkg, "REQUEST_INFORMATION", actor_reference="another-authorized-reviewer")
    policy = context(pkg, cmd, authorized_reviewer_references=frozenset({REVIEWER, cmd.actor_reference}))
    with pytest.raises(ReviewAuthorizationError, match="active reviewer"):
        record_py07_review_action(pkg, cmd, context=policy)


def test_missing_evidence_cannot_complete_even_when_automation_passed():
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd))
    assert error.value.code == "evidence_incomplete"
    assert pkg.state == "IN_REVIEW"


@pytest.mark.parametrize("field,value", [
    ("available", False), ("verified_by_reference", "unauthorized-verifier"),
    ("assessment_digest", "b" * 64), ("review_id", "other-review"),
    ("verified_at", AS_OF - timedelta(seconds=1)), ("valid_until", CREATED + timedelta(seconds=20)),
])
def test_unavailable_unverified_stale_or_mismatched_evidence_blocks_completion(field, value):
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    valid = context(pkg, cmd, verified=True)
    receipt = valid.authorization.evidence_receipts[0].model_copy(update={field: value})
    changed = context(pkg, cmd, evidence_receipts=(receipt,))
    with pytest.raises(ReviewWorkflowError):
        record_py07_review_action(pkg, cmd, context=changed)


def test_unknown_evidence_reference_is_not_invented_from_a_reviewer_note():
    pkg = start()
    cmd = command(pkg, "OBSERVE", observations=[{"note": "needs support", "evidence_references": ["invented"]}])
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd))
    assert error.value.code == "unknown_review_evidence"


@pytest.mark.parametrize("kind", ["missing", "conflict"])
def test_unresolved_facts_require_authorized_resolution_and_preserve_original_result(kind):
    kwargs = {"assessment_status": "UNKNOWN" if kind == "missing" else "CONFLICT",
              "potential_federal_idr_eligibility": None, "human_review_required": True,
              "missing_information" if kind == "missing" else "conflicting_information": ["plan.funding_type"]}
    pkg = start(package(**kwargs))
    cmd = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True))
    assert error.value.code == "unresolved_review_issue"
    done = record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, resolved=True))
    assert done.state == "COMPLETED"
    assert done.assessment.eligibility.assessment_status == kwargs["assessment_status"]
    assert done.assessment.eligibility.human_review_required is True
    assert done.assessment == pkg.assessment


def test_notes_do_not_resolve_a_conflict_or_authorize_completion():
    pkg = start(package(assessment_status="CONFLICT", potential_federal_idr_eligibility=None,
                        conflicting_information=["plan.funding_type"]))
    note = command(pkg, "OBSERVE", observations=[{"note": "Reviewer claims this is resolved"}])
    pkg = record_py07_review_action(pkg, note, context=context(pkg, note))
    done = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError, match="unresolved"):
        record_py07_review_action(pkg, done, context=context(pkg, done, verified=True))


@pytest.mark.parametrize("updates", [
    {"authorized_resolver_references": frozenset()}, {"authorized_evidence_verifier_references": frozenset()},
])
def test_reviewer_membership_does_not_grant_verifier_or_resolver_authority(updates):
    pkg = start(package(assessment_status="UNKNOWN", potential_federal_idr_eligibility=None, missing_information=["plan.funding_type"]))
    cmd = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError):
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, resolved=True, **updates))


def test_processing_error_cannot_be_overridden_by_resolution_receipts():
    pkg = start(package(assessment_status="UNKNOWN", potential_federal_idr_eligibility=None,
                        validation_errors=["assessment_execution_failed"]))
    cmd = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, resolved=True))
    assert error.value.code == "reassessment_required"


def test_stale_assessment_hash_and_expired_assessment_are_blocked():
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, current_assessment_digest="c" * 64))
    assert error.value.code == "stale_assessment"
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, evaluated_at=EXPIRES))
    assert error.value.code == "stale_assessment"


@pytest.mark.parametrize("field,value", [("expected_revision", 999), ("expected_package_digest", "d" * 64),
                                        ("assessment_digest", "d" * 64), ("review_id", "wrong-review")])
def test_stale_or_mismatched_command_is_rejected(field, value):
    pkg = package()
    cmd = command(pkg, **{field: value})
    with pytest.raises(ReviewWorkflowError):
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd))


def test_concurrent_stale_snapshot_is_rejected_against_trusted_current_revision():
    old = package()
    first = command(old)
    current = record_py07_review_action(old, first, context=context(old, first))
    competing = command(old, request_id="concurrent-request")
    policy = context(current, competing, evaluated_at=CREATED + timedelta(minutes=2))
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(old, competing, context=policy)
    assert error.value.code == "stale_review_update"
    assert old.revision == 0 and current.revision == 1


def test_exact_duplicate_is_idempotent_but_changed_payload_is_rejected():
    old = package()
    cmd = command(old)
    current = record_py07_review_action(old, cmd, context=context(old, cmd))
    retry = record_py07_review_action(current, cmd, context=context(current, cmd))
    assert retry == current and len(retry.history) == 1
    changed = cmd.model_copy(update={"rationale": "Different payload"})
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(current, changed, context=context(current, changed))
    assert error.value.code == "idempotency_conflict"


def test_duplicate_retry_still_requires_current_authorization():
    pkg = package()
    cmd = command(pkg)
    current = record_py07_review_action(pkg, cmd, context=context(pkg, cmd))
    with pytest.raises(ReviewAuthorizationError):
        record_py07_review_action(current, cmd, context=context(current, cmd, permissions=frozenset()))


def test_repeated_transition_under_new_request_id_is_not_idempotent():
    pkg = start()
    cmd = command(pkg)
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd))
    assert error.value.code == "invalid_review_transition"


def test_completed_review_cannot_be_reopened():
    pkg = start()
    done = command(pkg, "COMPLETE")
    pkg = record_py07_review_action(pkg, done, context=context(pkg, done, verified=True))
    reopen = command(pkg)
    with pytest.raises(ReviewWorkflowError):
        record_py07_review_action(pkg, reopen, context=context(pkg, reopen))


@pytest.mark.parametrize("change", [
    {"occurred_at": datetime(2026, 7, 1)}, {"rationale": " "}, {"actor_reference": ""},
    {"action": "APPROVE_ELIGIBILITY"}, {"disposition": "LEGAL_APPROVAL"},
    {"evidence_references": [""]}, {"expected_revision": True}, {"permissions": ["COMPLETE"]},
])
def test_malformed_commands_cannot_create_approvals(change):
    data = command(package()).model_dump(mode="python")
    data.update(change)
    with pytest.raises(ValidationError):
        ReviewCommand.model_validate(data)


@pytest.mark.parametrize("action", ["OBSERVE", "REQUEST_INFORMATION", "COMPLETE"])
def test_pending_review_does_not_allow_decisions_without_start(action):
    pkg = package()
    cmd = command(pkg, action, **({"observations": [{"note": "synthetic"}]} if action == "OBSERVE" else {}))
    with pytest.raises(ReviewWorkflowError):
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True))


def test_events_and_automated_snapshots_are_immutable_and_json_roundtrip():
    pending = package()
    active = start(pending)
    restored = PY07HumanReviewPackage.model_validate_json(active.model_dump_json())
    assert restored == active and restored.digest == active.digest
    with pytest.raises(ValidationError):
        active.history[0].command.rationale = "modified"
    with pytest.raises(ValidationError):
        active.assessment.automated_findings = ()
    copied = active.assessment.eligibility
    copied.assessment_status = "FAIL"
    assert active.assessment.eligibility.assessment_status == "PASS"
    assert pending.state == "PENDING"


def test_history_and_summary_tampering_are_detected():
    active = start()
    altered = active.model_dump(mode="python")
    altered["history"][0]["previous_package_digest"] = "e" * 64
    with pytest.raises(ValidationError):
        PY07HumanReviewPackage.model_validate(altered)
    altered = active.model_dump(mode="python")
    altered["assessment"]["review_reasons"] = ()
    with pytest.raises(ValidationError):
        PY07HumanReviewPackage.model_validate(altered)


def test_duplicate_or_conflicting_receipts_are_rejected():
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    policy = context(pkg, cmd, verified=True).authorization
    data = policy.model_dump(mode="python")
    data["evidence_receipts"] = (*policy.evidence_receipts, policy.evidence_receipts[0].model_copy(update={"available": False}))
    with pytest.raises(ValidationError):
        ReviewAuthorizationSnapshot.model_validate(data)


def test_pathway_preparation_and_governance_findings_are_preserved():
    scope = PreparationScope(dispute_id="SYNTH-REVIEW", claim_number="000123")
    prep = prepare_eligibility_request(scope)
    governed = run_governed_py07(prep.request, context=TrustedGovernanceContext(evaluation_at=AS_OF), preparation=prep, scope=scope)
    eligibility = governed.eligibility
    created = eligibility.assessment_timestamp + timedelta(seconds=1)
    pkg = prepare_py07_review(eligibility, review_id="synthetic-governance-review", created_at=created,
                              assessment_valid_until=created + timedelta(days=1), preparation=prep,
                              governance_audit=governed.audit)
    assert "service.service_date" in pkg.assessment.missing_facts
    assert pkg.assessment.governance_payload
    assert pkg.assessment.governance_registry_digest == governed.audit.registry_digest
    assert any(issue.requires_reassessment for issue in pkg.assessment.issues)
    assert any(f.origin == "governance" for f in pkg.assessment.automated_findings)
    pathways = screen_candidate_pathways(prep, scope)
    other = prepare_py07_review(eligibility, review_id="synthetic-pathway-review", created_at=created,
                                assessment_valid_until=created + timedelta(days=1), preparation=prep, pathway_screening=pathways)
    assert other.assessment.candidate_pathways[0].pathway == "UNDETERMINED"
    assert other.assessment.pathway_config_version == pathways.config_version


def test_mismatched_automated_source_dispute_is_rejected():
    scope = PreparationScope(dispute_id="OTHER", claim_number="000123")
    prep = prepare_eligibility_request(scope)
    path = screen_candidate_pathways(prep, scope)
    with pytest.raises(ValueError):
        prepare_py07_review(automated(), review_id="review", created_at=CREATED,
                             assessment_valid_until=EXPIRES, pathway_screening=path)


def test_review_does_not_change_legacy_downstream_contract_or_orchestrator(monkeypatch):
    original = automated()
    pkg = prepare_py07_review(original, review_id="review", created_at=CREATED, assessment_valid_until=EXPIRES)
    active = start(pkg)
    cmd = command(active, "COMPLETE")
    done = record_py07_review_action(active, cmd, context=context(active, cmd, verified=True))
    assert done.assessment.eligibility.model_dump() == original.model_dump()
    identity = {"dispute_id": original.dispute_id, "correlation_id": original.correlation_id}
    inputs = {
        **identity, "py05_input": {"claim": {"claim_number": "000123"}}, "py07_input": identity,
        "py08_input": {**identity, "events": []}, "py11_input": {**identity, "line_items": [{"line_item_id": "synthetic"}]},
        "py12_input": {**identity, "financials": {"currency": "USD"}},
        "py13_context": {**identity, "claim_number": "000123"}, "py15_context": {**identity, "claim_number": "000123"},
        "py16_context": identity,
    }
    monkeypatch.setattr(orchestrator, "run_py07", lambda *args: done.assessment.eligibility)
    result = orchestrator.run_payer_orchestrator(inputs)
    assert result.py07_result == original and not result.agent_errors
    assert result.py13_result is not None and result.py15_result is not None and result.py16_result is not None
    assert "review_state" not in result.py07_result.model_dump()


def test_completed_request_retry_is_idempotent_without_new_approval():
    active = start()
    cmd = command(active, "COMPLETE")
    done = record_py07_review_action(active, cmd, context=context(active, cmd, verified=True))
    repeated = record_py07_review_action(done, cmd, context=context(done, cmd))
    assert repeated == done and repeated.revision == 2 and len(repeated.history) == 2


def test_reviewer_can_record_an_observation_while_waiting_for_information():
    active = start()
    ask = command(active, "REQUEST_INFORMATION")
    waiting = record_py07_review_action(active, ask, context=context(active, ask))
    note = command(waiting, "OBSERVE", observations=[{"note": "Awaiting sourced clarification"}])
    result = record_py07_review_action(waiting, note, context=context(waiting, note))
    assert result.state == "NEEDS_MORE_INFORMATION"
    assert result.assessment == active.assessment


def test_resuming_information_request_cannot_reassign_reviewer():
    active = start()
    ask = command(active, "REQUEST_INFORMATION")
    waiting = record_py07_review_action(active, ask, context=context(active, ask))
    resume = command(waiting, actor_reference="another-reviewer")
    policy = context(waiting, resume, authorized_reviewer_references=frozenset({"another-reviewer"}))
    with pytest.raises(ReviewAuthorizationError):
        record_py07_review_action(waiting, resume, context=policy)


def test_separately_authorized_cancel_actor_is_recorded_without_changing_assessment():
    active = start()
    cancel = command(active, "CANCEL", actor_reference="synthetic-supervisor")
    policy = context(active, cancel, authorized_reviewer_references=frozenset({"synthetic-supervisor"}),
                      permissions=frozenset({ReviewPermission.CANCEL}))
    result = record_py07_review_action(active, cancel, context=policy)
    assert result.state == "CANCELLED"
    assert result.history[-1].command.actor_reference == "synthetic-supervisor"
    assert result.assessment.digest == active.assessment.digest


@pytest.mark.parametrize("case", ["before_creation", "future_event", "backwards"])
def test_invalid_or_backwards_event_time_cannot_append_history(case):
    active = start()
    when = CREATED - timedelta(seconds=1) if case == "before_creation" else active.history[0].command.occurred_at - timedelta(seconds=1)
    if case == "future_event": when = CREATED + timedelta(hours=3)
    note = command(active, "OBSERVE", occurred_at=when, observations=[{"note": "Synthetic note"}])
    evaluated = CREATED + timedelta(hours=2) if case == "future_event" else CREATED + timedelta(hours=4)
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(active, note, context=context(active, note, evaluated_at=evaluated))
    assert error.value.code == "invalid_review_time"
    assert active.revision == 1


@pytest.mark.parametrize("field,value", [("current_revision", 0), ("current_package_digest", "f" * 64)])
def test_trusted_stale_version_or_digest_cannot_authorize_even_a_current_command(field, value):
    pkg = start()
    cmd = command(pkg, "CANCEL")
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, **{field: value}))
    assert error.value.code == "stale_review_update"


def test_new_verified_support_can_be_recorded_without_fabricating_original_evidence():
    pkg = start(package(evidence_references=[]))
    cmd = command(pkg, "COMPLETE", evidence_references=["new-supporting-evidence"])
    done = record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True))
    assert done.state == "COMPLETED"
    assert done.assessment.evidence_references == ()
    assert done.history[-1].command.evidence_references == ("new-supporting-evidence",)
    assert done.history[-1].authorization.evidence_receipts[0].evidence_reference == "new-supporting-evidence"


def test_untrusted_resolution_identity_or_future_resolution_is_not_accepted():
    pkg = start(package(assessment_status="UNKNOWN", potential_federal_idr_eligibility=None, missing_information=["plan.funding_type"]))
    cmd = command(pkg, "COMPLETE")
    valid = context(pkg, cmd, verified=True, resolved=True).authorization
    first, *rest = valid.issue_resolutions
    altered = first.model_copy(update={"resolved_at": EXPIRES})
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, issue_resolutions=(altered, *rest)))
    assert error.value.code == "resolution_not_authorized"


def test_unknown_resolution_cannot_clear_an_existing_issue():
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    foreign = ReviewIssueResolution(review_id=pkg.review_id, assessment_digest=pkg.assessment.digest,
                                   issue_id="unknown-issue", resolver_reference=RESOLVER,
                                   resolved_at=CREATED + timedelta(minutes=1), rationale="Synthetic",
                                   evidence_references=["evidence-1"])
    with pytest.raises(ReviewWorkflowError) as error:
        record_py07_review_action(pkg, cmd, context=context(pkg, cmd, verified=True, issue_resolutions=(foreign,)))
    assert error.value.code == "unknown_issue_resolution"


def test_conflicting_receipt_for_same_id_on_another_assessment_is_rejected():
    pkg = start()
    cmd = command(pkg, "COMPLETE")
    valid = context(pkg, cmd, verified=True).authorization
    receipt = valid.evidence_receipts[0]
    with pytest.raises(ValidationError):
        ReviewAuthorizationSnapshot.model_validate({**valid.model_dump(mode="python"), "evidence_receipts": (
            receipt, receipt.model_copy(update={"assessment_digest": "b" * 64}),
        )})


def test_inconsistent_state_or_duplicate_history_events_are_rejected():
    active = start()
    for changes in ({"state": "COMPLETED"}, {"revision": 9}, {"history": (*active.history, *active.history)},
                    {"active_reviewer": "different-reviewer"}):
        with pytest.raises(ValidationError):
            PY07HumanReviewPackage.model_validate({**active.model_dump(mode="python"), **changes})


def test_package_validity_and_naive_automated_timestamp_are_rejected():
    with pytest.raises(ValidationError):
        prepare_py07_review(automated(), review_id="review", created_at=CREATED, assessment_valid_until=CREATED)
    with pytest.raises(ValidationError):
        prepare_py07_review(automated(assessment_timestamp=datetime(2026, 7, 1)), review_id="review",
                             created_at=CREATED, assessment_valid_until=EXPIRES)


def test_real_legacy_unknown_result_is_not_silently_changed_by_review_preparation():
    result = run_py07({"dispute_id": "SYNTH-LEGACY"})
    created = result.assessment_timestamp + timedelta(seconds=1)
    pkg = prepare_py07_review(result, review_id="legacy-review", created_at=created,
                              assessment_valid_until=created + timedelta(days=1))
    assert pkg.assessment.eligibility.assessment_status == "UNKNOWN"
    assert any(i.kind == "governance" and i.requires_reassessment for i in pkg.assessment.issues)
    assert pkg.assessment.eligibility == result
