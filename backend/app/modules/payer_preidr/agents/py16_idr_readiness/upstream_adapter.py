"""Verify all seven protected upstream agent envelopes and PY-15 negotiation outcome history."""
from uuid import UUID

from ..py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py13_dispute_triage.integration_schemas import (
    IntegrationFinding,
    TrustedTriageContext,
)
from ..py13_dispute_triage.upstream_adapter import (
    clone,
    evidence_references,
    verify_upstream as _verify_py05_to_py12,
)
from ..py15_negotiation_strategy.governance_schemas import (
    NegotiationEvaluationSnapshot,
    NegotiationPolicyBundle,
    NegotiationPolicyRegistry,
    TrustedNegotiationGovernanceContext,
)
from ..py15_negotiation_strategy.schemas import ConcessionRequest, CounterofferRequest
from ...py13_security import scope_key as py13_scope_key
from ...py15_security import scope_key as py15_scope_key
from .integration_schemas import (
    PY13ReadinessContext,
    PY15OutcomeHistoryContext,
    PY15ReadinessContext,
    VerifiedNegotiationOutcome,
)

FIELDS = {
    "PY-05": "py05_qpa_result",
    "PY-07": "py07_eligibility_result",
    "PY-08": "py08_deadline_result",
    "PY-11": "py11_batching_result",
    "PY-12": "py12_financial_result",
    "PY-13": "py13_triage_result",
    "PY-15": "py15_negotiation_result",
}


def check_document_visibility(records, scope, refs: frozenset[str]) -> bool:
    docs = {doc.document_id: doc for doc in records.documents}
    for ref in refs:
        try:
            doc_id = UUID(ref)
        except ValueError:
            continue
        doc = docs.get(doc_id)
        if doc is None or doc.dispute_id != scope.dispute_id:
            return False
        if not (
            doc.visibility == "SHARED"
            or (
                doc.visibility == "ORGANIZATION_PRIVATE"
                and doc.organization_id == scope.caller_organization_id
            )
        ):
            return False
    return True


def verify_base_upstreams(context, records, selected_lines, supplied, provider_verifier, evidence_verifier):
    """Reuse strict PY-13 upstream verification for PY-05, PY-07, PY-08, PY-11, and PY-12."""
    base_context = TrustedTriageContext.model_validate(
        {
            **context.model_dump(exclude={"pins", "verified_evidence_references"}),
            "pins": [p.model_dump() for p in context.pins if p.source in {"PY-05", "PY-07", "PY-08", "PY-11", "PY-12"}],
        }
    )
    return _verify_py05_to_py12(base_context, records, selected_lines, supplied, provider_verifier, evidence_verifier)


def verify_py13(context, records, raw, provider_verifier, evidence_verifier, expected_assessments):
    """Verify protected PY-13 assessment and governed HandlingTier without accepting tampered views."""
    findings: list[IntegrationFinding] = []
    if raw is None:
        return None, [IntegrationFinding(source="PY-13", status="UNKNOWN", code="upstream_assessment_missing")]
    try:
        envelope = clone(PY13ReadinessContext, raw)
    except Exception:
        return None, [IntegrationFinding(source="PY-13", status="CONFLICT", code="upstream_contract_or_snapshot_invalid")]

    view, audit = envelope.assessment, envelope.evaluation_snapshot
    pins = [p for p in context.pins if p.source == "PY-13"]
    if len(pins) != 1:
        code = "upstream_pin_missing" if not pins else "duplicate_upstream_pin"
        status = "UNKNOWN" if not pins else "CONFLICT"
        return None, [IntegrationFinding(source="PY-13", status=status, code=code)]
    pin = pins[0]
    refs = evidence_references(envelope)
    versions = {
        "registry": audit.registry_digest,
        "bundle": view.bundle_version or "UNSELECTED",
        "governance": view.governance_digest,
        "runtime": view.runtime_digest,
    }
    if (
        pin.contract_version != envelope.contract_version
        or pin.assessment_id != str(view.assessment_id)
        or pin.scope_digest != snapshot_digest(context.scope)
        or pin.payload_digest != snapshot_digest(envelope)
        or pin.snapshot_digest != view.digest
        or pin.versions != versions
    ):
        return None, [IntegrationFinding(source="PY-13", status="CONFLICT", code="py13_pin_mismatch", references=tuple(sorted(refs)))]

    if (
        view.scope != context.scope
        or view.scope_key != py13_scope_key(context.scope)
        or view.priority != view.assessment.priority
        or view.priority_status != view.assessment.priority_status
        or view.dispute_id != context.scope.dispute_id
        or view.payer_organization_id != context.scope.caller_organization_id
        or view.assessment.dispute_id != str(context.scope.dispute_id)
        or view.assessment.assessment_id != view.assessment_id
        or snapshot_digest(view.model_dump(mode="python", exclude={"digest"})) != view.digest
        or audit.result_digest != snapshot_digest(view.assessment)
        or audit.digest != view.governance_digest
        or audit.evaluation_at != view.assessment.assessment_timestamp
        or audit.selection_status != view.selection_status
        or audit.tier_status != view.tier_status
        or audit.selected_handling_tier != view.handling_tier
        or snapshot_digest(restore_snapshot(audit.explanation_snapshot)) != snapshot_digest(view.explanation)
        or audit.canonical_digest != view.canonical_digest
        or audit.upstream_digest != view.upstream_digest
    ):
        return None, [IntegrationFinding(source="PY-13", status="CONFLICT", code="py13_snapshot_or_scope_mismatch", references=tuple(sorted(refs)))]

    if (
        view.created_at > context.evaluation_at
        or audit.evaluation_at > context.evaluation_at
        or pin.valid_until <= context.evaluation_at
    ):
        return None, [IntegrationFinding(source="PY-13", status="UNKNOWN", code="upstream_stale_or_future", references=tuple(sorted(refs)))]

    scoped = restore_snapshot(audit.scoped_result_snapshot)
    dependencies = restore_snapshot(scoped["upstream_snapshot"]).get("assessments", {})
    if any(
        source not in dependencies or snapshot_digest(dependencies[source]) != snapshot_digest(value)
        for source, value in expected_assessments.items()
    ):
        return None, [IntegrationFinding(source="PY-13", status="CONFLICT", code="py13_upstream_dependency_mismatch", references=tuple(sorted(refs)))]

    if audit.selected_bundle_snapshot is not None:
        bundle = restore_snapshot(audit.selected_bundle_snapshot)
        if (
            view.bundle_id != bundle["bundle_id"]
            or view.bundle_version != bundle["version"]
            or view.bundle_digest != audit.selected_bundle_digest
            or view.release_digest != view.explanation.governance_lineage.release_digest
        ):
            return None, [IntegrationFinding(source="PY-13", status="CONFLICT", code="py13_bundle_lineage_mismatch", references=tuple(sorted(refs)))]

    if not refs or not refs <= pin.verified_evidence_references:
        return None, [IntegrationFinding(source="PY-13", status="UNKNOWN", code="upstream_evidence_unverified", references=tuple(sorted(refs)))]
    if not check_document_visibility(records, context.scope, refs) or evidence_verifier(
        context.subject_reference, context.scope, refs, context.evaluation_at
    ) is not True:
        return None, [IntegrationFinding(source="PY-13", status="UNKNOWN", code="upstream_evidence_access_denied", references=tuple(sorted(refs)))]
    if provider_verifier(
        context.subject_reference,
        "PY-13",
        pin.provider_reference,
        context.scope,
        str(view.assessment_id),
        pin.payload_digest,
        view.digest,
        context.evaluation_at,
    ) is not True:
        return None, [IntegrationFinding(source="PY-13", status="UNKNOWN", code="upstream_provider_not_authorized", references=tuple(sorted(refs)))]

    if view.selection_status != "SELECTED" or view.tier_status != "ASSIGNED" or view.handling_tier is None:
        status = "CONFLICT" if view.selection_status == "CONFLICT" or view.tier_status == "CONFLICT" else "UNKNOWN"
        findings.append(IntegrationFinding(source="PY-13", status=status, code="py13_governed_tier_unavailable", references=tuple(sorted(refs))))
    if view.assessment.human_review_required or view.assessment.escalation_required:
        findings.append(IntegrationFinding(source="PY-13", status="REVIEW", code="upstream_human_review_required", references=tuple(sorted(refs))))
    return envelope, findings


def verify_py15(context, records, raw, provider_verifier, evidence_verifier, expected_assessments):
    """Verify protected PY-15 governed strategy assessment against canonical scope and PY-05..PY-13."""
    findings: list[IntegrationFinding] = []
    if raw is None:
        return None, [IntegrationFinding(source="PY-15", status="UNKNOWN", code="upstream_assessment_missing")]
    try:
        envelope = clone(PY15ReadinessContext, raw)
    except Exception:
        return None, [IntegrationFinding(source="PY-15", status="CONFLICT", code="upstream_contract_or_snapshot_invalid")]

    view, audit = envelope.assessment, envelope.evaluation_snapshot
    pins = [p for p in context.pins if p.source == "PY-15"]
    if len(pins) != 1:
        code = "upstream_pin_missing" if not pins else "duplicate_upstream_pin"
        status = "UNKNOWN" if not pins else "CONFLICT"
        return None, [IntegrationFinding(source="PY-15", status=status, code=code)]
    pin = pins[0]
    refs = evidence_references(envelope)
    versions = {
        "registry": audit.registry_digest,
        "governance": view.governance_digest,
        "bundle": audit.selected_bundle_digest or "UNSELECTED",
        "scoped": audit.scoped_digest,
    }
    if (
        pin.contract_version != envelope.contract_version
        or pin.assessment_id != str(view.assessment_id)
        or pin.scope_digest != snapshot_digest(context.scope)
        or pin.payload_digest != snapshot_digest(envelope)
        or pin.snapshot_digest != view.digest
        or pin.versions != versions
    ):
        return None, [IntegrationFinding(source="PY-15", status="CONFLICT", code="py15_pin_mismatch", references=tuple(sorted(refs)))]

    if (
        view.scope != context.scope
        or view.scope_key != py15_scope_key(context.scope)
        or view.dispute_id != context.scope.dispute_id
        or view.payer_organization_id != context.scope.caller_organization_id
        or view.assessment.dispute_id != str(context.scope.dispute_id)
        or view.assessment.assessment_id != view.assessment_id
        or snapshot_digest(view.model_dump(mode="python", exclude={"digest"})) != view.digest
        or audit.digest != view.governance_digest
        or audit.status != view.selection_status
        or audit.evaluation_at != view.assessment.assessment_timestamp
        or snapshot_digest(audit.assessment) != snapshot_digest(view.assessment)
    ):
        return None, [IntegrationFinding(source="PY-15", status="CONFLICT", code="py15_snapshot_or_scope_mismatch", references=tuple(sorted(refs)))]

    if (
        view.created_at > context.evaluation_at
        or audit.evaluation_at > context.evaluation_at
        or pin.valid_until <= context.evaluation_at
    ):
        return None, [IntegrationFinding(source="PY-15", status="UNKNOWN", code="upstream_stale_or_future", references=tuple(sorted(refs)))]

    canonical_scoped = restore_snapshot(audit.scoped.canonical_snapshot)
    if canonical_scoped.get("scope") != context.scope.model_dump(mode="python"):
        return None, [IntegrationFinding(source="PY-15", status="CONFLICT", code="py15_canonical_scope_mismatch", references=tuple(sorted(refs)))]

    dependencies = restore_snapshot(audit.scoped.upstream_snapshot).get("assessments", {})
    if any(
        source not in dependencies or snapshot_digest(dependencies[source]) != snapshot_digest(value)
        for source, value in expected_assessments.items()
    ):
        return None, [IntegrationFinding(source="PY-15", status="CONFLICT", code="py15_upstream_dependency_mismatch", references=tuple(sorted(refs)))]

    if not refs or not refs <= pin.verified_evidence_references:
        return None, [IntegrationFinding(source="PY-15", status="UNKNOWN", code="upstream_evidence_unverified", references=tuple(sorted(refs)))]
    if not check_document_visibility(records, context.scope, refs) or evidence_verifier(
        context.subject_reference, context.scope, refs, context.evaluation_at
    ) is not True:
        return None, [IntegrationFinding(source="PY-15", status="UNKNOWN", code="upstream_evidence_access_denied", references=tuple(sorted(refs)))]
    if provider_verifier(
        context.subject_reference,
        "PY-15",
        pin.provider_reference,
        context.scope,
        str(view.assessment_id),
        pin.payload_digest,
        view.digest,
        context.evaluation_at,
    ) is not True:
        return None, [IntegrationFinding(source="PY-15", status="UNKNOWN", code="upstream_provider_not_authorized", references=tuple(sorted(refs)))]

    if view.selection_status != "SELECTED":
        status = "CONFLICT" if view.selection_status == "CONFLICT" else "UNKNOWN"
        findings.append(IntegrationFinding(source="PY-15", status=status, code="py15_governed_policy_unavailable", references=tuple(sorted(refs))))
    return envelope, findings


def verify_py15_history(context, records, raw, py15_envelope, provider_verifier, evidence_verifier):
    """Verify hash-chained protected PY-15 negotiation history, approvals, evidence, and outcomes."""
    findings: list[IntegrationFinding] = []
    if raw is None:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_history_missing")]
    try:
        history = clone(PY15OutcomeHistoryContext, raw)
    except Exception:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_contract_invalid")]

    pins = [p for p in context.pins if p.source == "PY-15-HISTORY"]
    if len(pins) != 1:
        code = "upstream_pin_missing" if not pins else "duplicate_upstream_pin"
        status = "UNKNOWN" if not pins else "CONFLICT"
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status=status, code=code)]
    pin = pins[0]

    expected_versions = {
        "session_revision": str(history.current_revision),
        "head_digest": history.head_digest,
        "assessment_id": str(history.assessment_id),
        "assessment_digest": history.assessment_digest,
    }
    if (
        pin.contract_version != history.contract_version
        or pin.assessment_id != str(history.session_id)
        or pin.scope_digest != snapshot_digest(context.scope)
        or pin.payload_digest != snapshot_digest(history)
        or pin.snapshot_digest != history.head_digest
        or pin.versions != expected_versions
    ):
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_pin_mismatch")]

    if (
        history.scope != context.scope
        or history.scope_key != py15_scope_key(context.scope)
        or history.dispute_id != context.scope.dispute_id
        or history.payer_organization_id != context.scope.caller_organization_id
        or history.assessment_id != py15_envelope.assessment.assessment_id
        or history.assessment_digest != py15_envelope.assessment.digest
    ):
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_scope_or_assessment_mismatch")]

    if history.created_at > context.evaluation_at or pin.valid_until <= context.evaluation_at:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_history_stale_or_future")]

    snapshot_map = {}
    for snap in history.evaluation_snapshots:
        digest = snap.digest
        if digest in snapshot_map:
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_duplicate_snapshot")]
        snap_scope = restore_snapshot(snap.scoped.canonical_snapshot).get("scope")
        if snap.status == "SELECTED" and snap_scope != context.scope.model_dump(mode="python"):
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_snapshot_scope_mismatch")]
        snapshot_map[digest] = snap

    if len(history.events) != history.current_revision:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_revision_count_mismatch")]

    prev_digest = "0" * 64
    prev_time = None
    all_refs: set[str] = set()
    financial_proposals: dict = {}
    human_decisions: dict = {}
    outcomes = []
    terminal_seen = False

    for expected_rev, event in enumerate(history.events, 1):
        unsigned = event.model_dump(mode="python", exclude={"digest"})
        if (
            event.session_id != history.session_id
            or event.dispute_id != history.dispute_id
            or event.assessment_id != history.assessment_id
            or event.revision != expected_rev
            or event.previous_digest != prev_digest
            or snapshot_digest(unsigned) != event.digest
            or event.created_at > context.evaluation_at
            or (prev_time is not None and event.created_at < prev_time)
        ):
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_hash_chain_tampered")]

        if expected_rev == 1:
            if (
                event.event_type != "SESSION_OPEN"
                or event.actor_reference != history.created_by
                or event.created_at != history.created_at
                or event.body.get("assessment_digest") != history.assessment_digest
            ):
                return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_session_open_invalid")]
        if terminal_seen:
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_post_terminal_mutation")]

        gov_digest = event.details.get("current_governance_digest")
        if not isinstance(gov_digest, str) or gov_digest not in snapshot_map:
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_snapshot_missing")]
        snap = snapshot_map[gov_digest]
        if snap.status != "SELECTED":
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_unapproved_snapshot")]

        ev_refs = event.body.get("evidence_references") or ()
        if not isinstance(ev_refs, (list, tuple)) or any(not isinstance(r, str) or not r.strip() for r in ev_refs):
            return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_invalid_evidence_refs")]
        all_refs.update(ev_refs)
        all_refs.update(evidence_references(snap))

        if event.event_type in {"OFFER_RECORDED", "CONCESSION_EVALUATED"}:
            financial_proposals[event.id] = event
        elif event.event_type == "HUMAN_DECISION":
            target_raw = event.body.get("target_event_id")
            try:
                target_id = target_raw if isinstance(target_raw, UUID) else UUID(str(target_raw))
            except Exception:
                return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_invalid_decision_target")]
            target_ev = financial_proposals.get(target_id)
            if target_ev is None:
                return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_invalid_decision_target")]
            if event.actor_reference in {py15_envelope.assessment.actor_reference, target_ev.actor_reference}:
                return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_maker_checker_violation")]
            if target_id in human_decisions:
                return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_duplicate_decision")]
            human_decisions[target_id] = event
        elif event.event_type == "OUTCOME_RECORDED":
            outcomes.append(event)
            if event.body.get("outcome") != "UNRESOLVED":
                terminal_seen = True

        prev_digest = event.digest
        prev_time = event.created_at

    if prev_digest != history.head_digest:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_history_head_digest_mismatch")]

    frozen_refs = frozenset(all_refs)
    if not frozen_refs or not frozen_refs <= pin.verified_evidence_references:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_history_evidence_unverified", references=tuple(sorted(frozen_refs)))]
    if not check_document_visibility(records, context.scope, frozen_refs) or evidence_verifier(
        context.subject_reference, context.scope, frozen_refs, context.evaluation_at
    ) is not True:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_history_evidence_access_denied", references=tuple(sorted(frozen_refs)))]
    if provider_verifier(
        context.subject_reference,
        "PY-15-HISTORY",
        pin.provider_reference,
        context.scope,
        str(history.session_id),
        pin.payload_digest,
        history.head_digest,
        context.evaluation_at,
    ) is not True:
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_history_provider_not_authorized", references=tuple(sorted(frozen_refs)))]

    if not outcomes:
        summary = VerifiedNegotiationOutcome(
            status="INCOMPLETE",
            outcome="NO_OUTCOME",
            session_id=history.session_id,
            missing_information=("py15_outcome_missing",),
            explanation="Protected PY-15 negotiation session exists, but no outcome event has been recorded yet.",
        )
        findings.append(IntegrationFinding(source="PY-15-HISTORY", status="UNKNOWN", code="py15_outcome_missing", references=tuple(sorted(frozen_refs))))
        return history, summary, findings

    final_outcome = outcomes[-1]
    outcome_val = final_outcome.body.get("outcome")
    ext_ref = final_outcome.body.get("external_reference")
    rationale = final_outcome.body.get("rationale")
    outcome_refs = tuple(final_outcome.body.get("evidence_references") or ())
    if (
        outcome_val not in {"UNRESOLVED", "HUMAN_REPORTED_AGREEMENT", "WITHDRAWN", "CLOSED"}
        or not isinstance(ext_ref, str)
        or not ext_ref.strip()
        or not isinstance(rationale, str)
        or not rationale.strip()
        or not outcome_refs
    ):
        return None, None, [IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="py15_outcome_metadata_invalid", references=tuple(sorted(frozen_refs)))]

    undecided = [eid for eid in financial_proposals if eid not in human_decisions]
    approved_ids = tuple(
        d.id for d in human_decisions.values() if d.body.get("decision") == "APPROVE"
    )
    rejected_ids = tuple(
        d.id for d in human_decisions.values() if d.body.get("decision") == "REJECT"
    )

    if outcome_val == "HUMAN_REPORTED_AGREEMENT":
        if undecided or not approved_ids or (rejected_ids and not approved_ids):
            summary = VerifiedNegotiationOutcome(
                status="CONFLICT",
                outcome=outcome_val,
                session_id=history.session_id,
                outcome_event_id=final_outcome.id,
                outcome_recorded_at=final_outcome.created_at,
                outcome_actor=final_outcome.actor_reference,
                external_reference=ext_ref.strip(),
                rationale=rationale.strip(),
                evidence_references=outcome_refs,
                independent_approval_event_ids=approved_ids,
                conflicts=("human_reported_agreement_lacks_independent_approval",),
                explanation="Reported negotiation agreement conflicts with missing or unapproved offer/concession decisions.",
            )
            findings.append(IntegrationFinding(source="PY-15-HISTORY", status="CONFLICT", code="human_reported_agreement_lacks_independent_approval", references=outcome_refs))
            return history, summary, findings
        summary = VerifiedNegotiationOutcome(
            status="REQUIRES_REVIEW",
            outcome=outcome_val,
            session_id=history.session_id,
            outcome_event_id=final_outcome.id,
            outcome_recorded_at=final_outcome.created_at,
            outcome_actor=final_outcome.actor_reference,
            external_reference=ext_ref.strip(),
            rationale=rationale.strip(),
            evidence_references=outcome_refs,
            independent_approval_event_ids=approved_ids,
            explanation="Protected PY-15 history recorded HUMAN_REPORTED_AGREEMENT with independent approval; human confirmation is required before IDR progression.",
        )
        findings.append(IntegrationFinding(source="PY-15-HISTORY", status="REVIEW", code="py15_outcome_human_reported_agreement", references=outcome_refs))
        return history, summary, findings

    if outcome_val in {"WITHDRAWN", "CLOSED"}:
        summary = VerifiedNegotiationOutcome(
            status="REQUIRES_REVIEW",
            outcome=outcome_val,
            session_id=history.session_id,
            outcome_event_id=final_outcome.id,
            outcome_recorded_at=final_outcome.created_at,
            outcome_actor=final_outcome.actor_reference,
            external_reference=ext_ref.strip(),
            rationale=rationale.strip(),
            evidence_references=outcome_refs,
            independent_approval_event_ids=approved_ids,
            explanation=f"Protected PY-15 history recorded {outcome_val}; human review is required because Stage 3 embeds no closure/exemption policy.",
        )
        findings.append(IntegrationFinding(source="PY-15-HISTORY", status="REVIEW", code=f"py15_outcome_{outcome_val.lower()}", references=outcome_refs))
        return history, summary, findings

    # UNRESOLVED outcome: negotiation completed without agreement.
    if undecided:
        summary = VerifiedNegotiationOutcome(
            status="REQUIRES_REVIEW",
            outcome="UNRESOLVED",
            session_id=history.session_id,
            outcome_event_id=final_outcome.id,
            outcome_recorded_at=final_outcome.created_at,
            outcome_actor=final_outcome.actor_reference,
            external_reference=ext_ref.strip(),
            rationale=rationale.strip(),
            evidence_references=outcome_refs,
            independent_approval_event_ids=approved_ids,
            missing_information=("undecided_negotiation_financial_proposals",),
            explanation="Protected PY-15 outcome is UNRESOLVED, but pending offers/concessions lack independent human decision records.",
        )
        findings.append(IntegrationFinding(source="PY-15-HISTORY", status="REVIEW", code="py15_undecided_financial_proposals", references=outcome_refs))
        return history, summary, findings

    summary = VerifiedNegotiationOutcome(
        status="COMPLETE_TERMINAL",
        outcome="UNRESOLVED",
        session_id=history.session_id,
        outcome_event_id=final_outcome.id,
        outcome_recorded_at=final_outcome.created_at,
        outcome_actor=final_outcome.actor_reference,
        external_reference=ext_ref.strip(),
        rationale=rationale.strip(),
        evidence_references=outcome_refs,
        independent_approval_event_ids=approved_ids,
        explanation="Protected PY-15 session outcome UNRESOLVED verified across immutable hash chain, evidence visibility, and maker-checker decisions.",
    )
    return history, summary, findings
