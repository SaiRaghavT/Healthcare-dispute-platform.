"""Transactional PY-13 persistence service with CAS review, queue assignment, and audit integrity."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .agents.py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection
from .agents.py13_dispute_triage.canonical_adapter import read_canonical_records, validate_canonical
from .agents.py13_dispute_triage.governance_schemas import (
    GovernedTriageResult,
    TriageEvaluationSnapshot,
    TriageHandlingInputs,
    TriageReleaseRecord,
    TriageRuleBundle,
    TrustedTriageGovernanceContext,
)
from .agents.py13_dispute_triage.governance_service import (
    PRODUCTION_TRIAGE_REGISTRY,
    run_governed_py13,
    verify_triage_evaluation_replay,
)
from .agents.py13_dispute_triage.integration_schemas import CanonicalTriageScope, TrustedTriageContext
from .agents.py13_dispute_triage.queue_schemas import PY13QueuePackage
from .agents.py13_dispute_triage.queue_service import (
    PY13QueueWorkflowError,
    apply_py13_queue_transition,
    create_py13_queue_package,
)
from .agents.py13_dispute_triage.review_schemas import PY13ReviewPackage
from .agents.py13_dispute_triage.review_service import (
    PY13ReviewWorkflowError,
    apply_py13_review_transition,
    create_py13_review_package,
)
from .agents.py13_dispute_triage.schemas import TriageAssessmentRequest
from .py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalDocument, CanonicalLine
from .py07_security import api_error, utc
from .py13_api_schemas import (
    CreateTriageReviewBody,
    TriageAssessmentView,
    TriageAuditEventView,
    TriageQueueQueryParams,
    TriageQueueTransitionBody,
    TriageQueueView,
    TriageReviewTransitionBody,
    TriageReviewView,
)
from .py13_grant_audit import verify_grant_audit_event
from .py13_persistence_models import (
    PY13AccessGrant,
    PY13Assessment,
    PY13AssessmentHead,
    PY13AuditEvent,
    PY13EvaluationSnapshotRecord,
    PY13HandlingSignalRecord,
    PY13Idempotency,
    PY13QueueEntry,
    PY13QueueRevision,
    PY13Review,
    PY13ReviewRevision,
    PY13RuleBundleRecord,
    PY13ScopeMember,
    PY13TriageReleaseRecord,
    PY13UpstreamPin,
)
from .py13_providers import TriageRuntime
from .py13_security import ROLE_PERMISSIONS, authorize, lock_dispute, member_key, scope_key, scope_members


def canonical_scope(
    dispute_id: UUID,
    claims,
    *,
    negotiation_cycle_id: str | None = None,
    payer_organization_id: UUID | None = None,
) -> CanonicalTriageScope:
    sorted_claims = tuple(
        item.model_copy(update={"line_ids": tuple(sorted(item.line_ids, key=str))})
        for item in sorted(claims, key=lambda c: str(c.claim_id))
    )
    return CanonicalTriageScope(
        dispute_id=dispute_id,
        claims=sorted_claims,
        negotiation_cycle_id=negotiation_cycle_id,
        caller_organization_id=payer_organization_id,
    )


def references(value) -> frozenset[str]:
    """Collect retained evidence references recursively, including embedded JSON snapshots."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    refs: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {
                "evidence_references",
                "source_references",
                "verified_evidence_references",
                "verified_scope_evidence_references",
            } and isinstance(item, (list, tuple, set, frozenset)):
                refs.update(v for v in item if isinstance(v, str) and v.strip())
            elif key == "source_reference" and isinstance(item, str) and item.strip():
                refs.add(item)
            if key.endswith("_snapshot") and isinstance(item, str):
                refs.update(references(restore_snapshot(item)))
            else:
                refs.update(references(item))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            refs.update(references(item))
    return frozenset(refs)


def _clean(session) -> None:
    if session.new or session.dirty or session.deleted:
        raise api_error(503, "provider_has_pending_writes", "Trusted providers must be read-only.")


def _key(key: str) -> str:
    if not isinstance(key, str) or not key.strip() or key != key.strip() or len(key) > 128:
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank Idempotency-Key header is required.")
    return key


def _replay(session, actor: str, operation: str, key: str, digest: str):
    row = session.get(PY13Idempotency, (actor, operation, key), populate_existing=True)
    if row is None:
        return None
    if row.request_digest != digest:
        raise api_error(409, "idempotency_conflict", "Idempotency-Key was reused with a different request.")
    if row.response_snapshot is None:
        raise api_error(409, "idempotency_in_progress", "Original request is still in progress.")
    return restore_snapshot(row.response_snapshot)


def _record_idempotency(session, actor: str, operation: str, key: str, dispute_id: UUID, digest: str, response, now) -> None:
    session.add(
        PY13Idempotency(
            actor_reference=actor,
            operation=operation,
            request_key=key,
            dispute_id=dispute_id,
            request_digest=digest,
            response_snapshot=snapshot_json(response),
            created_at=now,
        )
    )


def _audit(
    session,
    dispute_id: UUID,
    assessment_id: UUID | None,
    actor: str,
    operation: str,
    now,
    payload: dict,
    *,
    review_id: UUID | None = None,
    queue_entry_id: UUID | None = None,
    revision: int | None = None,
) -> None:
    session.add(
        PY13AuditEvent(
            id=uuid4(),
            dispute_id=dispute_id,
            assessment_id=assessment_id,
            review_id=review_id,
            queue_entry_id=queue_entry_id,
            revision=revision,
            actor_reference=actor,
            operation=operation,
            occurred_at=now,
            payload_snapshot=snapshot_json(payload),
            payload_digest=snapshot_digest(payload),
        )
    )


def evidence_access(session, actor: str, scope: CanonicalTriageScope, refs: frozenset[str], now, provider) -> None:
    for ref in refs:
        try:
            identifier = UUID(ref)
        except ValueError:
            continue
        doc = session.get(CanonicalDocument, identifier, populate_existing=True)
        if doc is not None and (doc.dispute_id != scope.dispute_id or doc.visibility != "SHARED"):
            raise api_error(403, "evidence_access_denied", "Referenced triage evidence is unavailable or private.")
    if refs:
        try:
            allowed = provider(session, actor, scope, frozenset(refs), now) if provider else False
        except Exception:
            raise api_error(503, "evidence_unavailable", "Trusted evidence visibility is unavailable.") from None
        if allowed is not True:
            raise api_error(403, "evidence_access_denied", "Trusted evidence visibility is unavailable or denied.")
    _clean(session)


def _default_runtime(scope: CanonicalTriageScope, actor: str, identifier: UUID, evaluation_at, body, correlation: str, rows) -> TriageRuntime:
    claim = next((c for c in rows.claims if c.dispute_claim_id == scope.claims[0].claim_id), None)
    request = TriageAssessmentRequest(
        dispute_id=str(scope.dispute_id),
        assessment_id=identifier,
        correlation_id=correlation,
        assessment_timestamp=evaluation_at,
        claim_id=str(scope.claims[0].claim_id),
        claim_number=claim.claim_number if claim else scope.claims[0].claim_number,
        payer_entity_reference=str(scope.caller_organization_id),
        operational={"workflow_status": "active"},
    )
    return TriageRuntime(
        request=request,
        context=TrustedTriageContext(
            scope=scope,
            subject_reference=actor,
            canonical_provider_reference="server-canonical",
            evaluation_at=evaluation_at,
            pins=(),
        ),
        governance=TrustedTriageGovernanceContext(
            evaluation_at=evaluation_at,
            governing_timezone="UTC",
            expected_registry_digest=PRODUCTION_TRIAGE_REGISTRY.digest,
            canonical_scope_digest=snapshot_digest(scope),
            caller_scope_hints=getattr(body, "caller_scope_hints", {}) if body is not None else {},
        ),
        registry=PRODUCTION_TRIAGE_REGISTRY,
    )


def _runtime(
    session,
    actor: str,
    scope: CanonicalTriageScope,
    identifier: UUID,
    evaluation_at,
    checked_at,
    correlation: str,
    body,
    provider,
    *,
    rows,
) -> TriageRuntime:
    if provider is None:
        raw = _default_runtime(scope, actor, identifier, evaluation_at, body, correlation, rows)
    else:
        try:
            raw = provider(session, actor, scope, identifier, evaluation_at, checked_at, body)
        except HTTPException:
            raise
        except Exception:
            raise api_error(503, "trusted_runtime_unavailable", "Trusted PY-13 runtime context is unavailable.") from None

    if not isinstance(raw, TriageRuntime):
        raise api_error(503, "trusted_runtime_unavailable", "Typed TriageRuntime is required.")
    result = TriageRuntime.model_validate(raw.model_dump(mode="python"))
    req = result.request
    if (
        req.dispute_id != str(scope.dispute_id)
        or req.assessment_id != identifier
        or req.assessment_timestamp != evaluation_at
        or result.context.scope != scope
        or result.context.subject_reference != actor
        or result.context.evaluation_at != evaluation_at
        or result.governance.evaluation_at != evaluation_at
    ):
        raise api_error(503, "trusted_scope_mismatch", "Trusted runtime identity does not match canonical scope.")
    for pin in result.context.pins:
        if pin.valid_until <= checked_at:
            raise api_error(409, "stale_upstream", "Upstream authority expired; reassess with current context.")
    for fact in result.governance.scope_facts:
        if fact.valid_until is not None and fact.valid_until <= checked_at:
            raise api_error(409, "stale_governance", "Applicability evidence expired.")
    for bundle in result.registry.bundles:
        if (
            bundle.digest in result.governance.released_bundle_digests
            and bundle.review_due_at is not None
            and bundle.review_due_at <= checked_at
        ):
            raise api_error(409, "stale_governance", "Released triage rule bundle review expired.")
    for sig in result.handling_inputs.signals:
        if sig.valid_until is not None and sig.valid_until <= checked_at:
            raise api_error(409, "stale_handling_signal", "Handling tier signal expired.")
    result = result.model_copy(update={"request": req.model_copy(update={"correlation_id": correlation})})
    _clean(session)
    return result


def _check_canonical(session, scope: CanonicalTriageScope, request: TriageAssessmentRequest):
    rows = read_canonical_records(session, scope)
    findings, _, _ = validate_canonical(request, scope, rows)
    if any(
        f.status == "CONFLICT"
        and f.code
        in {
            "canonical_dispute_not_found",
            "canonical_organization_unauthorized",
            "canonical_non_payer_workflow",
            "canonical_claim_ownership_invalid",
            "canonical_line_ownership_invalid",
            "canonical_duplicate_record",
        }
        for f in findings
    ):
        raise api_error(422, "canonical_scope_mismatch", "Canonical ownership or scope records are missing or invalid.")
    return rows


def validated_evaluation_snapshot(record: PY13EvaluationSnapshotRecord | None, expected_digest: str | None = None) -> TriageEvaluationSnapshot:
    if record is None:
        raise ValueError("triage evaluation snapshot missing")
    audit = TriageEvaluationSnapshot.model_validate(restore_snapshot(record.audit_snapshot))
    verify_triage_evaluation_replay(audit)
    if audit.digest != record.audit_digest or (expected_digest is not None and audit.digest != expected_digest):
        raise ValueError("triage evaluation snapshot digest mismatch")
    for component in (
        "input",
        "registry",
        "policy",
        "canonical",
        "upstream",
        "selected_bundle",
        "handling_inputs",
        "explanation",
        "scoped_result",
        "result",
    ):
        if getattr(record, component + "_digest") != getattr(audit, component + "_digest"):
            raise ValueError(f"triage evaluation component {component}_digest mismatch")
    return audit


def _stored(session, row: PY13Assessment | None) -> TriageAssessmentView:
    if row is None:
        raise api_error(404, "not_found", "Triage assessment is unavailable.")
    raw_view = restore_snapshot(row.response_snapshot)
    view = TriageAssessmentView.model_validate(raw_view)
    payload = {key: val for key, val in raw_view.items() if key != "digest"}
    snap_row = session.get(PY13EvaluationSnapshotRecord, row.id)
    audit = validated_evaluation_snapshot(snap_row, view.governance_digest)
    if (
        snapshot_digest(payload) != view.digest
        or view.digest != row.assessment_digest
        or (
            view.assessment_id,
            view.dispute_id,
            view.payer_organization_id,
            view.scope_key,
            view.revision,
            view.selection_status,
            view.priority_status,
            view.priority.value if view.priority else None,
            view.tier_status,
            view.handling_tier.value if view.handling_tier else None,
        )
        != (
            row.id,
            row.dispute_id,
            row.payer_organization_id,
            row.scope_key,
            row.revision,
            row.selection_status,
            row.priority_status,
            row.priority,
            row.tier_status,
            row.handling_tier,
        )
        or view.scope.dispute_id != row.dispute_id
        or scope_key(view.scope) != row.scope_key
        or view.assessment.assessment_id != row.id
        or view.assessment.dispute_id != str(row.dispute_id)
        or snapshot_digest(audit) != view.governance_digest
        or view.runtime_digest != row.runtime_digest
        or view.canonical_digest != row.canonical_digest
        or view.upstream_digest != row.upstream_digest
        or audit.result_snapshot != snapshot_json(view.assessment)
        or audit.explanation_snapshot != snapshot_json(view.explanation)
    ):
        raise ValueError("stored PY-13 assessment snapshot integrity failure")

    members = session.scalars(select(PY13ScopeMember).where(PY13ScopeMember.assessment_id == row.id)).all()
    actual = {(m.member_key, m.claim_id, m.line_id, m.cycle_id, m.dispute_id, m.scope_key) for m in members}
    expected = {
        (member_key(cid, lid, cyc), cid, lid, cyc, row.dispute_id, row.scope_key)
        for cid, lid, cyc in scope_members(view.scope)
    }
    if actual != expected or len(members) != len(expected):
        raise ValueError("stored PY-13 scope member integrity failure")
    if set(restore_snapshot(row.evidence_snapshot)) != set(references(audit)):
        raise ValueError("stored PY-13 evidence integrity failure")

    signals_rows = session.scalars(select(PY13HandlingSignalRecord).where(PY13HandlingSignalRecord.assessment_id == row.id)).all()
    stored_signals = TriageHandlingInputs.model_validate(restore_snapshot(audit.handling_inputs_snapshot)).signals
    if len(signals_rows) != len(stored_signals) or {s.signal_digest for s in signals_rows} != {snapshot_digest(s) for s in stored_signals}:
        raise ValueError("stored PY-13 handling signal integrity failure")

    events = session.scalars(
        select(PY13AuditEvent).where(
            PY13AuditEvent.assessment_id == row.id,
            PY13AuditEvent.operation == "assessment.execute",
            PY13AuditEvent.review_id.is_(None),
            PY13AuditEvent.queue_entry_id.is_(None),
        )
    ).all()
    if len(events) != 1 or snapshot_digest(restore_snapshot(events[0].payload_snapshot)) != events[0].payload_digest:
        raise ValueError("stored PY-13 assessment audit integrity failure")
    return view


def _read(session, actor: str, row: PY13Assessment | None, now, evidence, grants, permission: str = "assessment.read") -> TriageAssessmentView:
    if row is None:
        raise api_error(404, "not_found", "Triage assessment is unavailable.")
    view = _stored(session, row)
    authorize(session, actor, view.scope, permission, now, conceal=True, provider=grants)
    refs = frozenset(restore_snapshot(row.evidence_snapshot))
    evidence_access(session, actor, view.scope, refs, now, evidence)
    return view


def _persist_bundle_and_release(
    session,
    audit: TriageEvaluationSnapshot,
    governance: TrustedTriageGovernanceContext,
    registry_version: str,
    recorded_at,
) -> tuple[str | None, str | None, str | None, UUID | None, str | None]:
    if audit.selected_bundle_snapshot is None:
        return None, None, None, None, None
    bundle = TriageRuleBundle.model_validate(restore_snapshot(audit.selected_bundle_snapshot))
    b_dig = bundle.digest
    existing_bundle = session.scalar(select(PY13RuleBundleRecord).where(PY13RuleBundleRecord.bundle_digest == b_dig))
    if existing_bundle is None:
        bundle_row_id = uuid4()
        source_hashes = {
            str(bundle.triage_rule.source.source_url): bundle.triage_rule.source.source_sha256,
            str(bundle.handling_tier_policy.source.source_url): bundle.handling_tier_policy.source.source_sha256,
        }
        session.add(
            PY13RuleBundleRecord(
                id=bundle_row_id,
                bundle_id=bundle.bundle_id,
                version=bundle.version,
                bundle_digest=b_dig,
                state=bundle.state.value,
                jurisdiction=bundle.jurisdiction,
                registry_version=registry_version,
                registry_digest=audit.registry_digest,
                owner_reference=bundle.owner_reference,
                approver_reference=bundle.approver_reference,
                approval_reference=bundle.approval_reference,
                approved_at=bundle.approved_at,
                review_due_at=bundle.review_due_at,
                retired_at=bundle.retired_at,
                bundle_snapshot=snapshot_json(bundle),
                source_hashes_snapshot=snapshot_json(source_hashes),
                recorded_at=recorded_at,
            )
        )
        session.flush()
    else:
        bundle_row_id = existing_bundle.id

    rel = next(
        (
            r
            for r in governance.release_records
            if r.bundle_id == bundle.bundle_id and r.version == bundle.version and r.bundle_digest == b_dig
        ),
        None,
    )
    if rel is None:
        return bundle.bundle_id, bundle.version, b_dig, None, None
    rel_digest = snapshot_digest(rel)
    existing_rel = session.scalar(select(PY13TriageReleaseRecord).where(PY13TriageReleaseRecord.release_digest == rel_digest))
    if existing_rel is None:
        rel_id = uuid4()
        session.add(
            PY13TriageReleaseRecord(
                id=rel_id,
                bundle_record_id=bundle_row_id,
                bundle_id=rel.bundle_id,
                version=rel.version,
                bundle_digest=rel.bundle_digest,
                released_by_reference=rel.released_by_reference,
                release_reference=rel.release_reference,
                released_at=rel.released_at,
                release_snapshot=snapshot_json(rel),
                release_digest=rel_digest,
            )
        )
        session.flush()
    else:
        rel_id = existing_rel.id
    return bundle.bundle_id, bundle.version, b_dig, rel_id, rel_digest


def assess_triage_op(
    session,
    actor: str,
    dispute_id: UUID,
    body,
    key: str,
    clock,
    *,
    runtime=None,
    evidence=None,
    grants=None,
) -> TriageAssessmentView:
    _key(key)
    _clean(session)
    request_digest = snapshot_digest((str(dispute_id), body))
    try:
        lock_dispute(session, dispute_id)
        now = clock()
        dispute_row = session.get(CanonicalDispute, dispute_id, populate_existing=True)
        if dispute_row is None or dispute_row.workflow_side != "PAYER" or dispute_row.organization_type != "PAYER":
            raise api_error(404, "not_found", "Dispute triage scope is unavailable or unauthorized.")
        scope = canonical_scope(
            dispute_id,
            body.claims,
            negotiation_cycle_id=body.negotiation_cycle_id,
            payer_organization_id=dispute_row.organization_id,
        )
        payer_org_id = authorize(session, actor, scope, "assessment.execute", now, conceal=True, provider=grants)
        authorize(session, actor, scope, "assessment.read", now, conceal=True, provider=grants)
        if body.prepare_review:
            authorize(session, actor, scope, "review.create", now, conceal=False, provider=grants)
            authorize(session, actor, scope, "review.read", now, conceal=False, provider=grants)
        if body.enqueue:
            authorize(session, actor, scope, "queue.enqueue", now, conceal=False, provider=grants)
            authorize(session, actor, scope, "queue.read", now, conceal=False, provider=grants)

        replay = _replay(session, actor, "assessment.execute", key, request_digest)
        if replay is not None:
            retained = TriageAssessmentView.model_validate(replay)
            view = _read(session, actor, session.get(PY13Assessment, retained.assessment_id), now, evidence, grants)
            if snapshot_json(view) != snapshot_json(retained):
                raise ValueError("idempotency snapshot mismatch")
            session.commit()
            return view

        selected_key = scope_key(scope)
        head = session.get(PY13AssessmentHead, (dispute_id, selected_key), populate_existing=True)
        if (head.revision if head else 0) != body.expected_head_revision or (
            head.assessment_digest if head else None
        ) != body.expected_head_digest:
            raise api_error(409, "stale_assessment_head", "Assessment head revision or digest changed.")

        identifier = uuid4()
        rows = read_canonical_records(session, scope)
        prepared = _runtime(
            session, actor, scope, identifier, now, now, body.correlation_id, body, runtime, rows=rows
        )
        canonical_rows = _check_canonical(session, scope, prepared.request)
        canonical_dig = snapshot_digest(canonical_rows)
        pin_map = {pin.source: pin for pin in prepared.context.pins}

        def _prov_check(subj, src, prov_ref, actual_scope, aid, pdig, rdig, checked_now):
            if subj != actor or actual_scope != scope or checked_now != now:
                return False
            if src == "canonical":
                return (
                    prov_ref == prepared.context.canonical_provider_reference
                    and aid == str(dispute_id)
                    and pdig == canonical_dig
                    and rdig == canonical_dig
                )
            pin = pin_map.get(src)
            return (
                pin is not None
                and prov_ref == pin.provider_reference
                and aid == pin.assessment_id
                and pdig == pin.payload_digest
                and rdig == pin.snapshot_digest
            )

        def _ev_check(subj, actual_scope, refs_set, checked_now):
            if subj != actor or actual_scope != scope:
                return False
            try:
                evidence_access(session, actor, scope, frozenset(refs_set), checked_now, evidence)
                return True
            except HTTPException as exc:
                if exc.status_code == 403:
                    return False
                raise

        gov_result: GovernedTriageResult = run_governed_py13(
            prepared.request,
            governance=prepared.governance,
            context=prepared.context,
            registry=prepared.registry,
            handling_inputs=prepared.handling_inputs,
            records=canonical_rows,
            py05=prepared.py05,
            py07=prepared.py07,
            py08=prepared.py08,
            py11=prepared.py11,
            py12=prepared.py12,
            provider_verifier=_prov_check,
            evidence_verifier=_ev_check,
        )
        refs = references(gov_result.audit)
        evidence_access(session, actor, scope, refs, now, evidence)

        checked_at = clock()
        current = _runtime(
            session, actor, scope, identifier, now, checked_at, body.correlation_id, body, runtime, rows=rows
        )
        if snapshot_digest(current) != snapshot_digest(prepared):
            raise api_error(409, "trusted_context_changed", "Governance or upstream context changed during execution.")
        current_canonical = _check_canonical(session, scope, prepared.request)
        if current_canonical != canonical_rows:
            raise api_error(409, "canonical_context_changed", "Canonical triage records changed during evaluation.")
        authorize(session, actor, scope, "assessment.execute", checked_at, provider=grants)
        authorize(session, actor, scope, "assessment.read", checked_at, provider=grants)
        if body.prepare_review:
            authorize(session, actor, scope, "review.create", checked_at, provider=grants)
            authorize(session, actor, scope, "review.read", checked_at, provider=grants)
        if body.enqueue:
            authorize(session, actor, scope, "queue.enqueue", checked_at, provider=grants)
            authorize(session, actor, scope, "queue.read", checked_at, provider=grants)
        evidence_access(session, actor, scope, refs, checked_at, evidence)
        _clean(session)

        b_id, b_ver, b_dig, rel_id, rel_dig = _persist_bundle_and_release(
            session, gov_result.audit, prepared.governance, prepared.registry.version, checked_at
        )

        review_id = uuid4() if body.prepare_review else None
        queue_entry_id = uuid4() if body.enqueue else None
        data = {
            "assessment_id": identifier,
            "dispute_id": dispute_id,
            "payer_organization_id": payer_org_id,
            "scope": scope,
            "scope_key": selected_key,
            "revision": body.expected_head_revision + 1,
            "actor_reference": actor,
            "created_at": now,
            "selection_status": gov_result.selection_status,
            "priority_status": gov_result.assessment.priority_status,
            "priority": gov_result.assessment.priority,
            "tier_status": gov_result.tier_status,
            "handling_tier": gov_result.handling_tier,
            "assessment": gov_result.assessment,
            "explanation": gov_result.explanation,
            "governance_digest": snapshot_digest(gov_result.audit),
            "canonical_digest": gov_result.audit.canonical_digest,
            "upstream_digest": gov_result.audit.upstream_digest,
            "runtime_digest": snapshot_digest(prepared),
            "bundle_id": b_id,
            "bundle_version": b_ver,
            "bundle_digest": b_dig,
            "release_digest": rel_dig,
            "review_id": review_id,
            "queue_entry_id": queue_entry_id,
            "is_legal_determination": False,
            "is_financial_decision": False,
            "is_settlement_authorization": False,
            "is_payment_authorization": False,
            "is_filing_authorization": False,
        }
        view = TriageAssessmentView(**data, digest=snapshot_digest(data))

        session.add(
            PY13Assessment(
                id=identifier,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                scope_key=selected_key,
                revision=view.revision,
                actor_reference=actor,
                created_at=now,
                selection_status=view.selection_status,
                priority_status=view.priority_status,
                priority=view.priority.value if view.priority else None,
                tier_status=view.tier_status,
                handling_tier=view.handling_tier.value if view.handling_tier else None,
                escalation_required=bool(gov_result.assessment.escalation_required),
                human_review_required=bool(gov_result.assessment.human_review_required),
                assessment_digest=view.digest,
                response_snapshot=snapshot_json(view),
                explanation_snapshot=snapshot_json(gov_result.explanation),
                runtime_digest=view.runtime_digest,
                canonical_digest=view.canonical_digest,
                upstream_digest=view.upstream_digest,
                bundle_id=b_id,
                bundle_version=b_ver,
                bundle_digest=b_dig,
                release_record_id=rel_id,
                evidence_snapshot=snapshot_json(sorted(refs)),
            )
        )
        session.flush()

        for cid, lid, cyc in scope_members(scope):
            session.add(
                PY13ScopeMember(
                    assessment_id=identifier,
                    member_key=member_key(cid, lid, cyc),
                    dispute_id=dispute_id,
                    scope_key=selected_key,
                    claim_id=cid,
                    line_id=lid,
                    cycle_id=cyc,
                )
            )
        session.add(
            PY13UpstreamPin(
                id=uuid4(),
                assessment_id=identifier,
                source_agent="CANONICAL",
                contract_version="canonical-triage-v1",
                upstream_assessment_id=str(dispute_id),
                payload_digest=gov_result.audit.canonical_digest,
                snapshot_digest=canonical_dig,
                versions_snapshot=snapshot_json({"registry": prepared.registry.version}),
                valid_until=now,
                pin_snapshot=snapshot_json(scope),
            )
        )
        for pin in prepared.context.pins:
            session.add(
                PY13UpstreamPin(
                    id=uuid4(),
                    assessment_id=identifier,
                    source_agent=pin.source,
                    contract_version=pin.contract_version,
                    upstream_assessment_id=pin.assessment_id,
                    payload_digest=pin.payload_digest,
                    snapshot_digest=pin.snapshot_digest,
                    versions_snapshot=snapshot_json(pin.versions),
                    valid_until=pin.valid_until,
                    pin_snapshot=snapshot_json(pin),
                )
            )
        for sig in prepared.handling_inputs.signals:
            session.add(
                PY13HandlingSignalRecord(
                    id=uuid4(),
                    assessment_id=identifier,
                    factor=sig.factor,
                    availability=sig.availability,
                    value=sig.value,
                    source_reference=sig.source_reference,
                    evidence_references_snapshot=snapshot_json(sig.evidence_references),
                    observed_at=sig.observed_at,
                    valid_until=sig.valid_until,
                    signal_digest=snapshot_digest(sig),
                )
            )
        session.add(
            PY13EvaluationSnapshotRecord(
                assessment_id=identifier,
                evaluation_at=gov_result.audit.evaluation_at,
                selection_status=gov_result.audit.selection_status,
                tier_status=gov_result.audit.tier_status,
                selected_handling_tier=gov_result.audit.selected_handling_tier.value
                if gov_result.audit.selected_handling_tier
                else None,
                audit_digest=gov_result.audit.digest,
                input_digest=gov_result.audit.input_digest,
                registry_digest=gov_result.audit.registry_digest,
                policy_digest=gov_result.audit.policy_digest,
                canonical_digest=gov_result.audit.canonical_digest,
                upstream_digest=gov_result.audit.upstream_digest,
                selected_bundle_digest=gov_result.audit.selected_bundle_digest,
                handling_inputs_digest=gov_result.audit.handling_inputs_digest,
                explanation_digest=gov_result.audit.explanation_digest,
                scoped_result_digest=gov_result.audit.scoped_result_digest,
                result_digest=gov_result.audit.result_digest,
                audit_snapshot=snapshot_json(gov_result.audit),
            )
        )
        session.flush()

        if head is None:
            session.add(
                PY13AssessmentHead(
                    dispute_id=dispute_id,
                    scope_key=selected_key,
                    payer_organization_id=payer_org_id,
                    assessment_id=identifier,
                    assessment_digest=view.digest,
                    revision=view.revision,
                )
            )
        else:
            changed = session.execute(
                update(PY13AssessmentHead)
                .where(
                    PY13AssessmentHead.dispute_id == dispute_id,
                    PY13AssessmentHead.scope_key == selected_key,
                    PY13AssessmentHead.revision == body.expected_head_revision,
                    PY13AssessmentHead.assessment_digest == body.expected_head_digest,
                )
                .values(assessment_id=identifier, assessment_digest=view.digest, revision=view.revision)
            )
            if changed.rowcount != 1:
                raise api_error(409, "stale_assessment_head", "Concurrent request updated the assessment head.")

        _audit(session, dispute_id, identifier, actor, "assessment.execute", now, {"digest": view.digest, "revision": view.revision})

        if body.prepare_review:
            pkg = create_py13_review_package(
                gov_result,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                assessment_digest=view.digest,
                assessment_actor_reference=actor,
                review_id=review_id,
            )
            session.add(
                PY13Review(
                    id=pkg.review_id,
                    assessment_id=identifier,
                    dispute_id=dispute_id,
                    payer_organization_id=payer_org_id,
                    scope_key=selected_key,
                    assessment_digest=view.digest,
                    assessment_actor_reference=actor,
                    revision=0,
                    state=pkg.state.value,
                    package_digest=pkg.package_digest,
                )
            )
            session.flush()
            session.add(
                PY13ReviewRevision(
                    review_id=pkg.review_id,
                    revision=0,
                    actor_reference=actor,
                    occurred_at=now,
                    state=pkg.state.value,
                    package_snapshot=snapshot_json(pkg),
                    package_digest=pkg.package_digest,
                )
            )
            _audit(
                session,
                dispute_id,
                identifier,
                actor,
                "review.create",
                now,
                {"package_digest": pkg.package_digest, "history": ()},
                review_id=pkg.review_id,
                revision=0,
            )

        if body.enqueue:
            qpkg = create_py13_queue_package(
                gov_result,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                assessment_digest=view.digest,
                queue_entry_id=queue_entry_id,
            )
            session.add(
                PY13QueueEntry(
                    id=qpkg.queue_entry_id,
                    assessment_id=identifier,
                    dispute_id=dispute_id,
                    payer_organization_id=payer_org_id,
                    scope_key=selected_key,
                    assessment_digest=view.digest,
                    revision=0,
                    queue_type=qpkg.queue_type.value,
                    queue_state=qpkg.queue_state.value,
                    assigned_to_reference=None,
                    priority=qpkg.priority.value if qpkg.priority else None,
                    handling_tier=qpkg.handling_tier.value if qpkg.handling_tier else None,
                    escalation_required=qpkg.escalation_required,
                    human_review_required=qpkg.human_review_required,
                    package_digest=qpkg.package_digest,
                )
            )
            session.flush()
            session.add(
                PY13QueueRevision(
                    queue_entry_id=qpkg.queue_entry_id,
                    revision=0,
                    actor_reference=actor,
                    assigned_to_reference=None,
                    occurred_at=now,
                    queue_state=qpkg.queue_state.value,
                    package_snapshot=snapshot_json(qpkg),
                    package_digest=qpkg.package_digest,
                )
            )
            _audit(
                session,
                dispute_id,
                identifier,
                actor,
                "queue.enqueue",
                now,
                {"package_digest": qpkg.package_digest, "history": ()},
                queue_entry_id=qpkg.queue_entry_id,
                revision=0,
            )

        _record_idempotency(session, actor, "assessment.execute", key, dispute_id, request_digest, view, now)
        session.commit()
        return view
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_update", "Concurrent request changed this triage scope.") from None
    except Exception:
        session.rollback()
        raise


def read_assessment_op(session, actor: str, assessment_id: UUID, clock, *, evidence=None, grants=None) -> TriageAssessmentView:
    return _read(session, actor, session.get(PY13Assessment, assessment_id), clock(), evidence, grants)


def _authorized_dispute_check(session, actor: str, dispute_id: UUID, permission: str, now, grants, *, allowed_roles: tuple[str, ...]) -> None:
    g = PY13AccessGrant
    candidates = session.scalars(
        select(g).where(
            g.subject_reference == actor,
            g.dispute_id == dispute_id,
            g.permission == permission,
            g.active.is_(True),
            g.valid_until > now,
            g.role.in_(allowed_roles),
        )
    ).all()
    for candidate in candidates:
        claim = session.get(CanonicalClaim, candidate.claim_id, populate_existing=True)
        if claim is None or claim.dispute_id != dispute_id:
            continue
        if candidate.line_id is not None:
            line = session.execute(
                select(CanonicalLine.dispute_claim_id, CanonicalLine.dispute_id).where(CanonicalLine.line_item_id == candidate.line_id)
            ).one_or_none()
            if line is None or (line.dispute_claim_id, line.dispute_id) != (candidate.claim_id, dispute_id):
                continue
        selected = canonical_scope(
            dispute_id,
            (
                CanonicalClaimSelection(
                    claim_id=claim.dispute_claim_id,
                    claim_number=claim.claim_number,
                    line_ids=(candidate.line_id,) if candidate.line_id else (),
                ),
            ),
            negotiation_cycle_id=candidate.cycle_id,
            payer_organization_id=candidate.payer_organization_id,
        )
        try:
            authorize(session, actor, selected, permission, now, conceal=True, provider=grants)
            return
        except HTTPException as exc:
            if exc.status_code == 404:
                continue
            raise
    raise api_error(404, "not_found", "Requested dispute triage resource is unavailable.")


def _unauthorized_assessment_filter(actor: str, dispute_id: UUID, permission: str, now, assessment_id_col, payer_org_col):
    m = PY13ScopeMember
    g = PY13AccessGrant
    allowed_keys = select(g.member_key).where(
        g.subject_reference == actor,
        g.dispute_id == dispute_id,
        g.permission == permission,
        g.active.is_(True),
        g.valid_until > now,
        g.role.in_(["ASSESSOR", "REVIEWER", "SUPERVISOR"]),
        g.policy_reference != "",
    )
    authorized_member = (
        select(g.member_key)
        .where(
            g.subject_reference == actor,
            g.dispute_id == m.dispute_id,
            g.payer_organization_id == payer_org_col,
            g.claim_id == m.claim_id,
            (g.line_id == m.line_id) | (g.line_id.is_(None) & m.line_id.is_(None)),
            (g.cycle_id == m.cycle_id) | (g.cycle_id.is_(None) & m.cycle_id.is_(None)),
            g.member_key.in_(allowed_keys),
            g.permission == permission,
        )
        .exists()
    )
    return select(m.member_key).where(m.assessment_id == assessment_id_col, ~authorized_member).exists()


def list_assessments_op(
    session,
    actor: str,
    dispute_id: UUID,
    clock,
    *,
    offset: int = 0,
    limit: int = 50,
    evidence=None,
    grants=None,
) -> list[TriageAssessmentView]:
    if not 0 <= offset or not 1 <= limit <= 100:
        raise api_error(422, "invalid_pagination", "Invalid pagination arguments.")
    now = clock()
    _authorized_dispute_check(
        session, actor, dispute_id, "assessment.read", now, grants, allowed_roles=("ASSESSOR", "REVIEWER", "SUPERVISOR")
    )
    unauthorized = _unauthorized_assessment_filter(
        actor, dispute_id, "assessment.read", now, PY13Assessment.id, PY13Assessment.payer_organization_id
    )
    rows = session.scalars(
        select(PY13Assessment)
        .where(PY13Assessment.dispute_id == dispute_id, ~unauthorized)
        .order_by(PY13Assessment.created_at.desc(), PY13Assessment.revision.desc(), PY13Assessment.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [_read(session, actor, row, now, evidence, grants) for row in rows]


def _review(session, row: PY13Review | None) -> PY13ReviewPackage:
    if row is None:
        raise api_error(404, "not_found", "Triage review is unavailable.")
    latest = session.get(PY13ReviewRevision, (row.id, row.revision))
    if latest is None:
        raise ValueError("review revision missing")
    pkg = PY13ReviewPackage.model_validate(restore_snapshot(latest.package_snapshot))
    if (
        pkg.package_digest != row.package_digest
        or latest.package_digest != row.package_digest
        or (pkg.review_id, pkg.assessment_id, pkg.dispute_id, pkg.assessment_digest, pkg.revision, pkg.state.value)
        != (row.id, row.assessment_id, row.dispute_id, row.assessment_digest, row.revision, row.state)
    ):
        raise ValueError("review snapshot integrity failure")

    revs = session.scalars(
        select(PY13ReviewRevision)
        .where(PY13ReviewRevision.review_id == row.id)
        .order_by(PY13ReviewRevision.revision)
        .limit(1002)
    ).all()
    if len(revs) != pkg.revision + 1 or len(revs) > 1001:
        raise ValueError("review revision chain incomplete")
    for idx, item in enumerate(revs):
        step_pkg = PY13ReviewPackage.model_validate(restore_snapshot(item.package_snapshot))
        if (
            item.revision != idx
            or step_pkg.revision != idx
            or step_pkg.package_digest != item.package_digest
            or step_pkg.state.value != item.state
            or (idx > 0 and step_pkg.history[-1].actor_reference != item.actor_reference)
        ):
            raise ValueError("review chain revision integrity failure")
        audit = session.scalar(
            select(PY13AuditEvent).where(PY13AuditEvent.review_id == row.id, PY13AuditEvent.revision == idx)
        )
        if audit is None:
            raise ValueError("review audit event missing")
        ev_payload = restore_snapshot(audit.payload_snapshot)
        expected_payload = {"package_digest": step_pkg.package_digest, "history": step_pkg.history}
        if (
            audit.assessment_id != row.assessment_id
            or snapshot_digest(ev_payload) != audit.payload_digest
            or snapshot_digest(ev_payload) != snapshot_digest(expected_payload)
        ):
            raise ValueError("review audit event integrity mismatch")
    return pkg


def read_review_op(session, actor: str, review_id: UUID, clock, *, evidence=None, grants=None) -> TriageReviewView:
    row = session.get(PY13Review, review_id)
    if row is None:
        raise api_error(404, "not_found", "Triage review is unavailable.")
    now = clock()
    assessment = _read(session, actor, session.get(PY13Assessment, row.assessment_id), now, evidence, grants, "review.read")
    pkg = _review(session, row)
    if assessment.digest != pkg.assessment_digest:
        raise ValueError("review assessment binding mismatch")
    evidence_access(session, actor, assessment.scope, references(pkg.history), clock(), evidence)
    return TriageReviewView.model_validate(pkg.model_dump(mode="python"))


def mutate_review_op(
    session,
    actor: str,
    identifier: UUID,
    key: str,
    clock,
    *,
    create_body: CreateTriageReviewBody | None = None,
    transition_body: TriageReviewTransitionBody | None = None,
    evidence=None,
    grants=None,
) -> TriageReviewView:
    _key(key)
    if (create_body is None) == (transition_body is None):
        raise api_error(422, "invalid_review_operation", "Either create or transition payload is required.")
    is_create = create_body is not None
    operation = "review.create" if is_create else f"review.{transition_body.action.value.lower()}"
    digest = snapshot_digest((str(identifier), create_body if is_create else transition_body))
    try:
        if is_create:
            assessment_row = session.get(PY13Assessment, identifier)
            review_row = None
        else:
            review_row = session.get(PY13Review, identifier)
            assessment_row = session.get(PY13Assessment, review_row.assessment_id) if review_row else None
        if assessment_row is None:
            raise api_error(404, "not_found", "Assessment or review is unavailable.")

        dispute_id = assessment_row.dispute_id
        assessment_id = assessment_row.id
        if session.get_bind().dialect.name == "sqlite":
            session.rollback()
        lock_dispute(session, dispute_id)

        assessment_row = session.get(PY13Assessment, assessment_id, populate_existing=True)
        now = clock()
        assessment_view = _read(session, actor, assessment_row, now, evidence, grants, "assessment.read")
        authorize(session, actor, assessment_view.scope, operation, now, conceal=False, provider=grants)
        if is_create:
            authorize(session, actor, assessment_view.scope, "review.read", now, provider=grants)

        replay = _replay(session, actor, operation, key, digest)
        if replay is not None:
            replay_view = TriageReviewView.model_validate(replay)
            stored = session.get(PY13ReviewRevision, (replay_view.review_id, replay_view.revision))
            if stored is None or stored.package_digest != replay_view.package_digest:
                raise ValueError("idempotent review binding failure")
            latest_pkg = _review(session, session.get(PY13Review, replay_view.review_id))
            evidence_access(session, actor, assessment_view.scope, references(latest_pkg.history), now, evidence)
            session.commit()
            return replay_view

        if is_create:
            head = session.get(PY13AssessmentHead, (dispute_id, assessment_view.scope_key), populate_existing=True)
            if head is None or head.assessment_id != assessment_id or create_body.expected_assessment_digest != assessment_view.digest:
                raise api_error(409, "stale_assessment", "Cannot create a review for a superseded or mismatched assessment.")
            existing = session.scalar(select(PY13Review).where(PY13Review.assessment_id == assessment_id))
            if existing is not None:
                raise api_error(409, "review_exists", f"Review already exists for this assessment: {existing.id}")
            audit_snap = validated_evaluation_snapshot(
                session.get(PY13EvaluationSnapshotRecord, assessment_id), assessment_view.governance_digest
            )
            gov_res = GovernedTriageResult(audit=audit_snap)
            pkg = create_py13_review_package(
                gov_res,
                dispute_id=dispute_id,
                payer_organization_id=assessment_view.payer_organization_id,
                assessment_digest=assessment_view.digest,
                assessment_actor_reference=assessment_row.actor_reference,
            )
            session.add(
                PY13Review(
                    id=pkg.review_id,
                    assessment_id=assessment_id,
                    dispute_id=dispute_id,
                    payer_organization_id=assessment_view.payer_organization_id,
                    scope_key=assessment_view.scope_key,
                    assessment_digest=assessment_view.digest,
                    assessment_actor_reference=pkg.assessment_actor_reference,
                    revision=0,
                    state=pkg.state.value,
                    package_digest=pkg.package_digest,
                )
            )
            session.flush()
            session.add(
                PY13ReviewRevision(
                    review_id=pkg.review_id,
                    revision=0,
                    actor_reference=actor,
                    occurred_at=now,
                    state=pkg.state.value,
                    package_snapshot=snapshot_json(pkg),
                    package_digest=pkg.package_digest,
                )
            )
            _audit(
                session,
                dispute_id,
                assessment_id,
                actor,
                "review.create",
                now,
                {"package_digest": pkg.package_digest, "history": ()},
                review_id=pkg.review_id,
                revision=0,
            )
        else:
            review_row = session.get(PY13Review, identifier, populate_existing=True)
            pkg = _review(session, review_row)
            evidence_access(session, actor, assessment_view.scope, frozenset(transition_body.evidence_references), now, evidence)
            checked_at = clock()
            authorize(session, actor, assessment_view.scope, "assessment.read", checked_at, provider=grants)
            authorize(session, actor, assessment_view.scope, operation, checked_at, provider=grants)
            evidence_access(session, actor, assessment_view.scope, frozenset(transition_body.evidence_references), checked_at, evidence)
            try:
                next_pkg = apply_py13_review_transition(
                    pkg,
                    actor_reference=actor,
                    occurred_at=checked_at,
                    expected_revision=transition_body.expected_revision,
                    expected_package_digest=transition_body.expected_package_digest,
                    assessment_digest=transition_body.assessment_digest,
                    action=transition_body.action,
                    disposition=transition_body.disposition,
                    rationale=transition_body.rationale,
                    evidence_references=transition_body.evidence_references,
                )
            except PY13ReviewWorkflowError as exc:
                status_map = {
                    "maker_checker_violation": 403,
                    "evidence_access_denied": 403,
                    "stale_review": 409,
                    "invalid_transition": 409,
                    "review_history_limit": 409,
                    "nonmonotonic_timestamp": 409,
                }
                raise api_error(status_map.get(exc.code, 422), exc.code, str(exc)) from None

            updated = session.execute(
                update(PY13Review)
                .where(
                    PY13Review.id == review_row.id,
                    PY13Review.revision == transition_body.expected_revision,
                    PY13Review.package_digest == transition_body.expected_package_digest,
                )
                .values(revision=next_pkg.revision, state=next_pkg.state.value, package_digest=next_pkg.package_digest)
            )
            if updated.rowcount != 1:
                raise api_error(409, "stale_review", "Concurrent review transition updated this review.")
            session.add(
                PY13ReviewRevision(
                    review_id=next_pkg.review_id,
                    revision=next_pkg.revision,
                    actor_reference=actor,
                    occurred_at=checked_at,
                    state=next_pkg.state.value,
                    package_snapshot=snapshot_json(next_pkg),
                    package_digest=next_pkg.package_digest,
                )
            )
            _audit(
                session,
                dispute_id,
                assessment_id,
                actor,
                operation,
                checked_at,
                {"package_digest": next_pkg.package_digest, "history": next_pkg.history},
                review_id=next_pkg.review_id,
                revision=next_pkg.revision,
            )
            pkg = next_pkg

        out = TriageReviewView.model_validate(pkg.model_dump(mode="python"))
        _record_idempotency(session, actor, operation, key, dispute_id, digest, out, clock())
        session.commit()
        return out
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_review_update", "Concurrent review request collided.") from None
    except Exception:
        session.rollback()
        raise


def _queue(session, row: PY13QueueEntry | None) -> PY13QueuePackage:
    if row is None:
        raise api_error(404, "not_found", "Triage queue entry is unavailable.")
    latest = session.get(PY13QueueRevision, (row.id, row.revision))
    if latest is None:
        raise ValueError("queue revision missing")
    pkg = PY13QueuePackage.model_validate(restore_snapshot(latest.package_snapshot))
    if (
        pkg.package_digest != row.package_digest
        or latest.package_digest != row.package_digest
        or (
            pkg.queue_entry_id,
            pkg.assessment_id,
            pkg.dispute_id,
            pkg.assessment_digest,
            pkg.revision,
            pkg.queue_type.value,
            pkg.queue_state.value,
            pkg.assigned_to_reference,
            pkg.priority.value if pkg.priority else None,
            pkg.handling_tier.value if pkg.handling_tier else None,
        )
        != (
            row.id,
            row.assessment_id,
            row.dispute_id,
            row.assessment_digest,
            row.revision,
            row.queue_type,
            row.queue_state,
            row.assigned_to_reference,
            row.priority,
            row.handling_tier,
        )
    ):
        raise ValueError("queue snapshot integrity failure")

    revs = session.scalars(
        select(PY13QueueRevision)
        .where(PY13QueueRevision.queue_entry_id == row.id)
        .order_by(PY13QueueRevision.revision)
        .limit(1002)
    ).all()
    if len(revs) != pkg.revision + 1 or len(revs) > 1001:
        raise ValueError("queue revision chain incomplete")
    for idx, item in enumerate(revs):
        step_pkg = PY13QueuePackage.model_validate(restore_snapshot(item.package_snapshot))
        if (
            item.revision != idx
            or step_pkg.revision != idx
            or step_pkg.package_digest != item.package_digest
            or step_pkg.queue_state.value != item.queue_state
            or step_pkg.assigned_to_reference != item.assigned_to_reference
            or (idx > 0 and step_pkg.history[-1].actor_reference != item.actor_reference)
        ):
            raise ValueError("queue chain revision integrity failure")
        audit = session.scalar(
            select(PY13AuditEvent).where(PY13AuditEvent.queue_entry_id == row.id, PY13AuditEvent.revision == idx)
        )
        if audit is None:
            raise ValueError("queue audit event missing")
        ev_payload = restore_snapshot(audit.payload_snapshot)
        expected_payload = {"package_digest": step_pkg.package_digest, "history": step_pkg.history}
        if (
            audit.assessment_id != row.assessment_id
            or snapshot_digest(ev_payload) != audit.payload_digest
            or snapshot_digest(ev_payload) != snapshot_digest(expected_payload)
        ):
            raise ValueError("queue audit event integrity mismatch")
    return pkg


def list_queues_op(
    session,
    actor: str,
    dispute_id: UUID,
    params: TriageQueueQueryParams,
    clock,
    *,
    evidence=None,
    grants=None,
) -> list[TriageQueueView]:
    now = clock()
    _authorized_dispute_check(
        session, actor, dispute_id, "queue.read", now, grants, allowed_roles=("ASSESSOR", "REVIEWER", "SUPERVISOR")
    )
    unauthorized = _unauthorized_assessment_filter(
        actor, dispute_id, "queue.read", now, PY13QueueEntry.assessment_id, PY13QueueEntry.payer_organization_id
    )
    stmt = select(PY13QueueEntry).where(PY13QueueEntry.dispute_id == dispute_id, ~unauthorized)
    if params.queue_type is not None:
        stmt = stmt.where(PY13QueueEntry.queue_type == params.queue_type.value)
    if params.queue_state is not None:
        stmt = stmt.where(PY13QueueEntry.queue_state == params.queue_state.value)
    if params.assigned_to_reference is not None:
        stmt = stmt.where(PY13QueueEntry.assigned_to_reference == params.assigned_to_reference)
    if params.priority is not None:
        stmt = stmt.where(PY13QueueEntry.priority == params.priority.value)
    if params.handling_tier is not None:
        stmt = stmt.where(PY13QueueEntry.handling_tier == params.handling_tier.value)

    rows = session.scalars(
        stmt.order_by(PY13QueueEntry.escalation_required.desc(), PY13QueueEntry.id.desc())
        .offset(params.offset)
        .limit(params.limit)
    ).all()
    results: list[TriageQueueView] = []
    for row in rows:
        assessment = _read(session, actor, session.get(PY13Assessment, row.assessment_id), now, evidence, grants, "queue.read")
        pkg = _queue(session, row)
        if assessment.digest != pkg.assessment_digest:
            raise ValueError("queue assessment binding mismatch")
        evidence_access(session, actor, assessment.scope, references(pkg.history), now, evidence)
        results.append(TriageQueueView.model_validate(pkg.model_dump(mode="python")))
    return results


def _assignee_authorized(session, scope: CanonicalTriageScope, target_assignee: str, checked_now, grants, assignee_provider, actor: str, action: str) -> bool:
    for perm in ("queue.read", "assessment.read"):
        try:
            authorize(session, target_assignee, scope, perm, checked_now, conceal=False, provider=grants)
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                return False
            raise
    if assignee_provider is not None:
        try:
            return assignee_provider(session, actor, target_assignee, scope, action, checked_now) is True
        except Exception:
            raise api_error(503, "assignee_provider_unavailable", "Trusted assignee verification is unavailable.") from None
    return True


def transition_queue_op(
    session,
    actor: str,
    queue_entry_id: UUID,
    body: TriageQueueTransitionBody,
    key: str,
    clock,
    *,
    evidence=None,
    grants=None,
    assignee=None,
) -> TriageQueueView:
    _key(key)
    operation = f"queue.{body.action.value.lower()}"
    digest = snapshot_digest((str(queue_entry_id), body))
    try:
        queue_row = session.get(PY13QueueEntry, queue_entry_id)
        assessment_row = session.get(PY13Assessment, queue_row.assessment_id) if queue_row else None
        if assessment_row is None or queue_row is None:
            raise api_error(404, "not_found", "Triage queue entry is unavailable.")

        dispute_id = assessment_row.dispute_id
        assessment_id = assessment_row.id
        if session.get_bind().dialect.name == "sqlite":
            session.rollback()
        lock_dispute(session, dispute_id)

        assessment_row = session.get(PY13Assessment, assessment_id, populate_existing=True)
        queue_row = session.get(PY13QueueEntry, queue_entry_id, populate_existing=True)
        now = clock()
        assessment_view = _read(session, actor, assessment_row, now, evidence, grants, "assessment.read")
        authorize(session, actor, assessment_view.scope, "queue.read", now, conceal=False, provider=grants)
        authorize(session, actor, assessment_view.scope, operation, now, conceal=False, provider=grants)

        replay = _replay(session, actor, operation, key, digest)
        if replay is not None:
            replay_view = TriageQueueView.model_validate(replay)
            stored = session.get(PY13QueueRevision, (replay_view.queue_entry_id, replay_view.revision))
            if stored is None or stored.package_digest != replay_view.package_digest:
                raise ValueError("idempotent queue binding failure")
            latest_pkg = _queue(session, queue_row)
            evidence_access(session, actor, assessment_view.scope, references(latest_pkg.history), now, evidence)
            session.commit()
            return replay_view

        pkg = _queue(session, queue_row)
        evidence_access(session, actor, assessment_view.scope, frozenset(body.evidence_references), now, evidence)
        checked_at = clock()
        authorize(session, actor, assessment_view.scope, "assessment.read", checked_at, provider=grants)
        authorize(session, actor, assessment_view.scope, "queue.read", checked_at, provider=grants)
        authorize(session, actor, assessment_view.scope, operation, checked_at, provider=grants)
        evidence_access(session, actor, assessment_view.scope, frozenset(body.evidence_references), checked_at, evidence)

        try:
            next_pkg = apply_py13_queue_transition(
                pkg,
                actor_reference=actor,
                occurred_at=checked_at,
                expected_revision=body.expected_revision,
                expected_package_digest=body.expected_package_digest,
                assessment_digest=body.assessment_digest,
                action=body.action,
                rationale=body.rationale,
                evidence_references=body.evidence_references,
                target_assignee_reference=body.target_assignee_reference,
                assignee_verifier=lambda target, ts: _assignee_authorized(
                    session, assessment_view.scope, target, ts, grants, assignee, actor, operation
                ),
            )
        except PY13QueueWorkflowError as exc:
            status_map = {
                "assignee_not_authorized": 403,
                "assignee_mismatch": 403,
                "evidence_access_denied": 403,
                "stale_queue_entry": 409,
                "already_assigned": 409,
                "not_assigned": 409,
                "redundant_reassignment": 409,
                "invalid_transition": 409,
                "queue_history_limit": 409,
                "nonmonotonic_timestamp": 409,
            }
            raise api_error(status_map.get(exc.code, 422), exc.code, str(exc)) from None

        updated = session.execute(
            update(PY13QueueEntry)
            .where(
                PY13QueueEntry.id == queue_row.id,
                PY13QueueEntry.revision == body.expected_revision,
                PY13QueueEntry.package_digest == body.expected_package_digest,
            )
            .values(
                revision=next_pkg.revision,
                queue_type=next_pkg.queue_type.value,
                queue_state=next_pkg.queue_state.value,
                assigned_to_reference=next_pkg.assigned_to_reference,
                package_digest=next_pkg.package_digest,
            )
        )
        if updated.rowcount != 1:
            raise api_error(409, "stale_queue_entry", "Concurrent queue transition updated this entry.")
        session.add(
            PY13QueueRevision(
                queue_entry_id=next_pkg.queue_entry_id,
                revision=next_pkg.revision,
                actor_reference=actor,
                assigned_to_reference=next_pkg.assigned_to_reference,
                occurred_at=checked_at,
                queue_state=next_pkg.queue_state.value,
                package_snapshot=snapshot_json(next_pkg),
                package_digest=next_pkg.package_digest,
            )
        )
        _audit(
            session,
            dispute_id,
            assessment_id,
            actor,
            operation,
            checked_at,
            {"package_digest": next_pkg.package_digest, "history": next_pkg.history},
            queue_entry_id=next_pkg.queue_entry_id,
            revision=next_pkg.revision,
        )

        out = TriageQueueView.model_validate(next_pkg.model_dump(mode="python"))
        _record_idempotency(session, actor, operation, key, dispute_id, digest, out, clock())
        session.commit()
        return out
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_queue_update", "Concurrent queue request collided.") from None
    except Exception:
        session.rollback()
        raise


def list_audit_events_op(
    session,
    actor: str,
    dispute_id: UUID,
    clock,
    *,
    assessment_id: UUID | None = None,
    offset: int = 0,
    limit: int = 50,
    grants=None,
) -> list[TriageAuditEventView]:
    if not 0 <= offset or not 1 <= limit <= 100:
        raise api_error(422, "invalid_pagination", "Invalid pagination arguments.")
    now = clock()
    _authorized_dispute_check(
        session, actor, dispute_id, "audit.read", now, grants, allowed_roles=("SUPERVISOR", "GRANT_ADMIN")
    )
    stmt = select(PY13AuditEvent).where(PY13AuditEvent.dispute_id == dispute_id)
    if assessment_id is not None:
        stmt = stmt.where(PY13AuditEvent.assessment_id == assessment_id)
    rows = session.scalars(
        stmt.order_by(PY13AuditEvent.occurred_at.desc(), PY13AuditEvent.id.desc()).offset(offset).limit(limit)
    ).all()
    views: list[TriageAuditEventView] = []
    for row in rows:
        if row.operation.startswith("grant."):
            verify_grant_audit_event(row)
        else:
            payload = restore_snapshot(row.payload_snapshot)
            if snapshot_digest(payload) != row.payload_digest:
                raise ValueError("audit event digest mismatch")
        views.append(
            TriageAuditEventView(
                event_id=row.id,
                dispute_id=row.dispute_id,
                assessment_id=row.assessment_id,
                review_id=row.review_id,
                queue_entry_id=row.queue_entry_id,
                revision=row.revision,
                actor_reference=row.actor_reference,
                operation=row.operation,
                occurred_at=utc(row.occurred_at),
                payload_digest=row.payload_digest,
            )
        )
    return views
