"""Transactional PY-12 persistence service and atomic maker-checker human-review CAS."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .agents.py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from .agents.py12_financial_exposure.canonical_adapter import (
    prepare_canonical_financials,
    read_canonical_financial_records,
)
from .agents.py12_financial_exposure.governance_schemas import (
    FinancialEvaluationSnapshot,
    FinancialReleaseRecord,
    FinancialRuleBundle,
    GovernedFinancialResult,
    TrustedFinancialGovernanceContext,
)
from .agents.py12_financial_exposure.governance_service import (
    PRODUCTION_FINANCIAL_REGISTRY,
    run_governed_py12,
    verify_financial_evaluation_replay,
)
from .agents.py12_financial_exposure.integration_schemas import (
    CanonicalFinancialScope,
    TrustedFinancialContext,
)
from .agents.py12_financial_exposure.review_schemas import PY12ReviewPackage
from .agents.py12_financial_exposure.review_service import (
    PY12ReviewWorkflowError,
    apply_py12_review_transition,
    create_py12_review_package,
)
from .agents.py12_financial_exposure.schemas import FinancialAssessmentRequest
from .py07_canonical_models import CanonicalDocument
from .py07_security import api_error
from .py12_api_schemas import (
    CreateFinancialReviewBody,
    FinancialAssessmentView,
    FinancialReviewView,
)
from .py12_persistence_models import (
    PY12AccessGrant,
    PY12Assessment,
    PY12AssessmentHead,
    PY12AuditEvent,
    PY12EvaluationSnapshotRecord,
    PY12FinancialReleaseRecord,
    PY12Idempotency,
    PY12Review,
    PY12ReviewRevision,
    PY12RuleBundleRecord,
    PY12ScopeMember,
    PY12UpstreamPin,
)
from .py12_providers import FinancialRuntime
from .py12_security import authorize, lock_dispute, member_key, scope_key, scope_members

ZERO = Decimal("0")


def canonical_scope(
    dispute_id: UUID,
    claims,
    *,
    negotiation_cycle_id: str | None = None,
    payer_organization_id: UUID | None = None,
) -> CanonicalFinancialScope:
    sorted_claims = tuple(
        item.model_copy(update={"line_ids": tuple(sorted(item.line_ids, key=str))})
        for item in sorted(claims, key=lambda c: str(c.claim_id))
    )
    return CanonicalFinancialScope(
        dispute_id=dispute_id,
        claims=sorted_claims,
        negotiation_cycle_id=negotiation_cycle_id,
        caller_organization_id=payer_organization_id,
    )


def references(value) -> frozenset[str]:
    """Collect retained evidence references, including nested snapshot payloads."""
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


def evidence_access(session, actor: str, scope: CanonicalFinancialScope, refs: frozenset[str], now, provider) -> None:
    for ref in refs:
        try:
            identifier = UUID(ref)
        except ValueError:
            continue
        doc = session.get(CanonicalDocument, identifier, populate_existing=True)
        if doc is not None and (doc.dispute_id != scope.dispute_id or doc.visibility != "SHARED"):
            raise api_error(403, "evidence_access_denied", "Referenced financial evidence is unavailable or private.")
    if refs:
        try:
            allowed = provider(session, actor, scope, frozenset(refs), now) if provider else False
        except Exception:
            raise api_error(503, "evidence_unavailable", "Trusted evidence visibility is unavailable.") from None
        if allowed is not True:
            raise api_error(403, "evidence_access_denied", "Trusted evidence visibility is unavailable or denied.")
    _clean(session)


def _default_request_from_canonical(scope: CanonicalFinancialScope, identifier: UUID, evaluation_at, body, rows) -> FinancialAssessmentRequest:
    claim_ids = scope.claim_ids
    line_ids = scope.line_ids
    scoped_claims = [c for c in rows.claims if c.dispute_claim_id in claim_ids]
    scoped_lines = [l for l in rows.lines if l.dispute_claim_id in claim_ids and (not line_ids or l.line_item_id in line_ids)]
    currencies = {
        c for c in ([d.currency for d in rows.disputes if d.dispute_id == scope.dispute_id]
                    + [c.currency for c in scoped_claims]
                    + [l.currency for l in scoped_lines])
        if c
    }
    currency = next(iter(currencies)) if len(currencies) == 1 else "USD"
    disputed_val = sum((l.disputed_amount for l in scoped_lines if l.disputed_amount is not None), ZERO) if any(
        l.disputed_amount is not None for l in scoped_lines
    ) else None
    billed_val = sum((l.billed_amount for l in scoped_lines if l.billed_amount is not None), ZERO) if any(
        l.billed_amount is not None for l in scoped_lines
    ) else (sum((c.billed_amount for c in scoped_claims if c.billed_amount is not None), ZERO) if any(
        c.billed_amount is not None for c in scoped_claims
    ) else None)
    allowed_val = sum((l.allowed_amount for l in scoped_lines if l.allowed_amount is not None), ZERO) if any(
        l.allowed_amount is not None for l in scoped_lines
    ) else (sum((c.allowed_amount for c in scoped_claims if c.allowed_amount is not None), ZERO) if any(
        c.allowed_amount is not None for c in scoped_claims
    ) else None)
    financials: dict = {"currency": currency}
    if billed_val is not None:
        financials["billed_amount"] = billed_val
    if allowed_val is not None:
        financials["allowed_amount"] = allowed_val
    if disputed_val is not None:
        financials["disputed_amount"] = disputed_val
    # paid_amount is an authoritative aggregate summary, not an initial-payment
    # event. The canonical adapter retains it in scoped summaries. Only a trusted
    # payment-evidence provider can supply event records to the governed request.
    return FinancialAssessmentRequest(
        dispute_id=str(scope.dispute_id),
        assessment_id=identifier,
        correlation_id=body.correlation_id,
        assessment_timestamp=evaluation_at,
        financials=financials,
        scenarios=[s.model_dump(mode="python") for s in body.scenarios],
    )


def _runtime(
    session,
    actor: str,
    scope: CanonicalFinancialScope,
    identifier: UUID,
    evaluation_at,
    checked_at,
    correlation: str,
    body,
    provider,
    *,
    rows=None,
    stored_request: FinancialAssessmentRequest | None = None,
) -> FinancialRuntime:
    if provider is None:
        req = stored_request or _default_request_from_canonical(scope, identifier, evaluation_at, body, rows)
        raw = FinancialRuntime(
            request=req,
            context=TrustedFinancialContext(scope=scope, evaluation_at=evaluation_at),
            governance=TrustedFinancialGovernanceContext(
                evaluation_at=evaluation_at,
                governing_timezone="UTC",
                expected_registry_digest=PRODUCTION_FINANCIAL_REGISTRY.digest,
                canonical_scope_digest=snapshot_digest(scope),
                requested_bundle=getattr(body, "requested_bundle", None) if body is not None else None,
                caller_scope_hints=getattr(body, "caller_scope_hints", {}) if body is not None else {},
            ),
            registry=PRODUCTION_FINANCIAL_REGISTRY,
        )
    else:
        try:
            raw = provider(session, actor, scope, identifier, evaluation_at, checked_at, body)
        except HTTPException:
            raise
        except Exception:
            raise api_error(503, "trusted_runtime_unavailable", "Trusted PY-12 runtime context is unavailable.") from None

    if not isinstance(raw, FinancialRuntime):
        raise api_error(503, "trusted_runtime_unavailable", "Typed FinancialRuntime is required.")
    result = FinancialRuntime.model_validate(raw.model_dump(mode="python"))
    req = result.request
    if (
        req.dispute_id != str(scope.dispute_id)
        or req.assessment_id != identifier
        or req.assessment_timestamp != evaluation_at
        or result.context.scope != scope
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
            raise api_error(409, "stale_governance", "Released financial rule bundle review expired.")
    result = result.model_copy(update={"request": req.model_copy(update={"correlation_id": correlation})})
    _clean(session)
    return result


def _check_canonical(session, scope: CanonicalFinancialScope, request: FinancialAssessmentRequest):
    rows = read_canonical_financial_records(session, scope)
    prepared, _, findings, canonical_records = prepare_canonical_financials(request, scope, rows)
    if prepared is None or any(f.status == "CONFLICT" and f.code in {
        "canonical_dispute_not_found",
        "canonical_organization_unauthorized",
        "canonical_non_payer_workflow",
        "canonical_claim_ownership_invalid",
        "canonical_line_ownership_invalid",
        "canonical_duplicate_record",
    } for f in findings):
        raise api_error(422, "canonical_scope_mismatch", "Canonical ownership or scope records are missing or invalid.")
    return canonical_records


def validated_evaluation_snapshot(record, expected_digest=None):
    if record is None:
        raise ValueError("evaluation snapshot missing")
    audit = FinancialEvaluationSnapshot.model_validate(restore_snapshot(record.audit_snapshot))
    verify_financial_evaluation_replay(audit)
    if audit.digest != record.audit_digest or expected_digest is not None and audit.digest != expected_digest:
        raise ValueError("evaluation snapshot digest mismatch")
    for component in ('input','registry','policy','canonical','upstream','selected_bundle','applied_assumptions','result'):
        if getattr(record,component+'_digest') != getattr(audit,component+'_digest'):
            raise ValueError("evaluation component digest mismatch")
    return audit


def _stored(session, row: PY12Assessment | None) -> FinancialAssessmentView:
    if row is None:
        raise api_error(404, "not_found", "Financial assessment is unavailable.")
    raw_view = restore_snapshot(row.response_snapshot)
    view = FinancialAssessmentView.model_validate(raw_view)
    payload = {key:value for key,value in raw_view.items() if key != "digest"}
    audit = validated_evaluation_snapshot(row.evaluation_snapshot_rel, view.governance_digest)
    if (
        snapshot_digest(payload) != view.digest
        or view.digest != row.assessment_digest
        or (view.assessment_id, view.dispute_id, view.payer_organization_id, view.scope_key, view.revision)
        != (row.id, row.dispute_id, row.payer_organization_id, row.scope_key, row.revision)
        or view.scope.dispute_id != row.dispute_id
        or scope_key(view.scope) != row.scope_key
        or view.assessment.assessment_id != row.id
        or view.assessment.dispute_id != str(row.dispute_id)
        or snapshot_digest(audit) != view.governance_digest
        or view.runtime_digest != row.runtime_digest
        or view.canonical_digest != row.canonical_digest
        or view.upstream_digest != row.upstream_digest
        or audit.result_snapshot != snapshot_json(view.assessment)
    ):
        raise ValueError("stored PY-12 assessment snapshot integrity failure")

    members = session.scalars(select(PY12ScopeMember).where(PY12ScopeMember.assessment_id == row.id)).all()
    actual = {(m.member_key, m.claim_id, m.line_id, m.cycle_id, m.dispute_id, m.scope_key) for m in members}
    expected = {
        (member_key(cid, lid, cyc), cid, lid, cyc, row.dispute_id, row.scope_key)
        for cid, lid, cyc in scope_members(view.scope)
    }
    if actual != expected or len(members) != len(expected):
        raise ValueError("stored PY-12 scope member integrity failure")
    if set(restore_snapshot(row.evidence_snapshot)) != set(references(audit)):
        raise ValueError("stored PY-12 evidence integrity failure")

    events = session.scalars(
        select(PY12AuditEvent).where(
            PY12AuditEvent.assessment_id == row.id,
            PY12AuditEvent.operation == "assessment.execute",
            PY12AuditEvent.review_id.is_(None),
        )
    ).all()
    if len(events) != 1:
        raise ValueError("assessment audit event missing or ambiguous")
    ev_payload = restore_snapshot(events[0].payload_snapshot)
    if (
        ev_payload != {"digest": view.digest, "revision": view.revision}
        or snapshot_digest(ev_payload) != events[0].payload_digest
        or events[0].actor_reference != row.actor_reference
    ):
        raise ValueError("assessment audit integrity failure")
    return view


def _read(
    session,
    actor: str,
    row: PY12Assessment | None,
    now,
    evidence,
    grants=None,
    permission: str = "assessment.read",
) -> FinancialAssessmentView:
    if row is None:
        raise api_error(404, "not_found", "Financial assessment is unavailable.")
    # Attach snapshot record explicitly via PK
    snap = session.get(PY12EvaluationSnapshotRecord, row.id, populate_existing=True)
    if snap is None:
        raise ValueError("evaluation snapshot missing")
    row.evaluation_snapshot_rel = snap  # type: ignore[attr-defined]
    view = _stored(session, row)
    authorize(session, actor, view.scope, permission, now, conceal=True, provider=grants)
    if permission == "review.read":
        authorize(session, actor, view.scope, "assessment.read", now, conceal=True, provider=grants)
    evidence_access(session, actor, view.scope, references(restore_snapshot(snap.audit_snapshot)), now, evidence)
    return view


def _audit(session, dispute_id: UUID, assessment_id: UUID, actor: str, operation: str, now, payload, review_id=None, revision=None) -> None:
    session.add(
        PY12AuditEvent(
            id=uuid4(),
            dispute_id=dispute_id,
            assessment_id=assessment_id,
            review_id=review_id,
            revision=revision,
            actor_reference=actor,
            operation=operation,
            occurred_at=now,
            payload_snapshot=snapshot_json(payload),
            payload_digest=snapshot_digest(payload),
        )
    )


def _key(key: str) -> None:
    if not isinstance(key, str) or not key or key != key.strip() or len(key) > 128:
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank idempotency key is required.")


def _replay(session, actor: str, operation: str, key: str, digest: str):
    record = session.get(PY12Idempotency, (actor, operation, key), populate_existing=True)
    if record is None:
        return None
    if record.request_digest != digest:
        raise api_error(409, "idempotency_conflict", "Idempotency key belongs to different request input.")
    if record.response_snapshot is None:
        raise api_error(409, "request_in_progress", "Idempotent request has not completed.")
    return restore_snapshot(record.response_snapshot)


def _record_idempotency(session, actor: str, operation: str, key: str, dispute_id: UUID, request_digest: str, response, now) -> None:
    session.add(
        PY12Idempotency(
            actor_reference=actor,
            operation=operation,
            request_key=key,
            dispute_id=dispute_id,
            request_digest=request_digest,
            response_snapshot=snapshot_json(response),
            created_at=now,
        )
    )


def _current(session, view: FinancialAssessmentView) -> None:
    head = session.get(PY12AssessmentHead, (view.dispute_id, view.scope_key), populate_existing=True)
    if (
        head is None
        or head.assessment_id != view.assessment_id
        or head.assessment_digest != view.digest
        or head.revision != view.revision
    ):
        raise api_error(409, "stale_assessment", "Action requires the current scoped financial assessment.")


def _persist_bundle_and_release(session, audit: FinancialEvaluationSnapshot, governance: TrustedFinancialGovernanceContext, registry_version: str, now) -> tuple[str | None, str | None, str | None, UUID | None, str | None]:
    if audit.selected_bundle_snapshot is None:
        return None, None, None, None, None
    bundle = FinancialRuleBundle.model_validate(restore_snapshot(audit.selected_bundle_snapshot))
    bundle_dig = bundle.digest
    b_row = session.scalar(select(PY12RuleBundleRecord).where(PY12RuleBundleRecord.bundle_digest == bundle_dig))
    if b_row is None:
        hashes = {
            f"{item.rule.rule_id}@{item.rule.rule_version}": item.source.source_sha256
            for item in bundle.rules
        }
        b_row = PY12RuleBundleRecord(
            id=uuid4(),
            bundle_id=bundle.bundle_id,
            version=bundle.version,
            bundle_digest=bundle_dig,
            state=bundle.state.value,
            jurisdiction=bundle.jurisdiction,
            currency=bundle.currency,
            registry_version=registry_version,
            registry_digest=audit.registry_digest,
            owner_reference=bundle.owner_reference,
            approver_reference=bundle.approver_reference,
            approval_reference=bundle.approval_reference,
            approved_at=bundle.approved_at,
            review_due_at=bundle.review_due_at,
            retired_at=bundle.retired_at,
            bundle_snapshot=snapshot_json(bundle),
            source_hashes_snapshot=snapshot_json(hashes),
            recorded_at=now,
        )
        session.add(b_row)
        session.flush()
    rel = next(
        (
            r
            for r in governance.release_records
            if r.bundle_id == bundle.bundle_id and r.version == bundle.version and r.bundle_digest == bundle_dig
        ),
        None,
    )
    rel_id: UUID | None = None
    rel_dig: str | None = None
    if rel is not None:
        rel_dig = snapshot_digest(rel)
        r_row = session.scalar(
            select(PY12FinancialReleaseRecord).where(PY12FinancialReleaseRecord.release_digest == rel_dig)
        )
        if r_row is None:
            r_row = PY12FinancialReleaseRecord(
                id=uuid4(),
                bundle_record_id=b_row.id,
                bundle_id=rel.bundle_id,
                version=rel.version,
                bundle_digest=rel.bundle_digest,
                released_by_reference=rel.released_by_reference,
                release_reference=rel.release_reference,
                released_at=rel.released_at,
                release_snapshot=snapshot_json(rel),
                release_digest=rel_dig,
            )
            session.add(r_row)
            session.flush()
        rel_id = r_row.id
    return bundle.bundle_id, bundle.version, bundle_dig, rel_id, rel_dig


def assess_financial_exposure_op(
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
) -> FinancialAssessmentView:
    _key(key)
    scope = canonical_scope(
        dispute_id,
        body.claims,
        negotiation_cycle_id=body.negotiation_cycle_id,
    )
    request_digest = snapshot_digest(
        (str(dispute_id), body.model_copy(update={"claims": scope.claims}))
    )
    try:
        lock_dispute(session, dispute_id)
        now = clock()
        payer_org_id = authorize(session, actor, scope, "assessment.execute", now, provider=grants)
        authorize(session, actor, scope, "assessment.read", now, provider=grants)
        if body.prepare_review:
            authorize(session, actor, scope, "review.create", now, provider=grants)
            authorize(session, actor, scope, "review.read", now, provider=grants)

        replay = _replay(session, actor, "assessment.execute", key, request_digest)
        if replay is not None:
            retained = FinancialAssessmentView.model_validate(replay)
            view = _read(session, actor, session.get(PY12Assessment, retained.assessment_id), now, evidence, grants)
            if snapshot_json(view) != snapshot_json(retained):
                raise ValueError("idempotency snapshot mismatch")
            session.commit()
            return view

        selected_key = scope_key(scope)
        head = session.get(PY12AssessmentHead, (dispute_id, selected_key), populate_existing=True)
        if (head.revision if head else 0) != body.expected_head_revision or (
            head.assessment_digest if head else None
        ) != body.expected_head_digest:
            raise api_error(409, "stale_assessment_head", "Assessment head revision or digest changed.")

        identifier = uuid4()
        rows = read_canonical_financial_records(session, scope)
        minimal = _default_request_from_canonical(scope, identifier, now, body, rows)
        _check_canonical(session, scope, minimal)

        prepared = _runtime(
            session, actor, scope, identifier, now, now, body.correlation_id, body, runtime, rows=rows
        )
        canonical_rows = _check_canonical(session, scope, prepared.request)
        gov_result: GovernedFinancialResult = run_governed_py12(
            prepared.request,
            governance=prepared.governance,
            context=prepared.context,
            registry=prepared.registry,
            records=canonical_rows,
            py05=prepared.py05,
            py07=prepared.py07,
            py08=prepared.py08,
            py11=prepared.py11,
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
            raise api_error(409, "canonical_context_changed", "Canonical financial records changed during evaluation.")
        authorize(session, actor, scope, "assessment.execute", checked_at, provider=grants)
        authorize(session, actor, scope, "assessment.read", checked_at, provider=grants)
        if body.prepare_review:
            authorize(session, actor, scope, "review.create", checked_at, provider=grants)
            authorize(session, actor, scope, "review.read", checked_at, provider=grants)
        evidence_access(session, actor, scope, refs, checked_at, evidence)
        _clean(session)

        b_id, b_ver, b_dig, rel_id, rel_dig = _persist_bundle_and_release(
            session, gov_result.audit, prepared.governance, prepared.registry.version, checked_at
        )
        summary = gov_result.summary
        if summary is None:
            from .agents.py12_financial_exposure.integration_schemas import (
                NegotiationAndIDRSummary,
                QPAComparisonSummary,
                ScopedFinancialSummary,
                UpstreamAdvisorySummary,
            )

            _, canonical_summary, canonical_findings, _ = prepare_canonical_financials(prepared.request, scope, canonical_rows)
            claim_summaries, _, negotiation_summary, canonical_sources = canonical_summary
            summary = ScopedFinancialSummary(
                reconciliation_status="CONFLICT" if gov_result.status == "CONFLICT" else "UNKNOWN",
                currency=gov_result.assessment.currency,
                claims=tuple(claim_summaries),
                qpa_comparison=QPAComparisonSummary(status="UNAVAILABLE", currency=gov_result.assessment.currency),
                negotiation_and_idr=negotiation_summary,
                upstream_advisory=UpstreamAdvisorySummary(),
                source_references=canonical_sources,
            )

        data = {
            "assessment_id": identifier,
            "dispute_id": dispute_id,
            "payer_organization_id": payer_org_id,
            "scope": scope,
            "scope_key": selected_key,
            "revision": body.expected_head_revision + 1,
            "actor_reference": actor,
            "created_at": now,
            "selection_status": gov_result.audit.selection_status,
            "evaluation_status": gov_result.audit.evaluation_status,
            "assessment": gov_result.assessment,
            "summary": summary,
            "governance_digest": snapshot_digest(gov_result.audit),
            "canonical_digest": gov_result.audit.canonical_digest,
            "upstream_digest": gov_result.audit.upstream_digest,
            "runtime_digest": snapshot_digest(prepared),
            "bundle_id": b_id,
            "bundle_version": b_ver,
            "bundle_digest": b_dig,
            "release_digest": rel_dig,
            "review_id": uuid4() if body.prepare_review else None,
            "is_legal_determination": False,
            "is_settlement_authorization": False,
            "is_payment_authorization": False,
            "is_filing_authorization": False,
        }
        view = FinancialAssessmentView(**data, digest=snapshot_digest(data))

        session.add(
            PY12Assessment(
                id=identifier,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                scope_key=selected_key,
                revision=view.revision,
                actor_reference=actor,
                created_at=now,
                selection_status=view.selection_status,
                evaluation_status=view.evaluation_status,
                assessment_digest=view.digest,
                response_snapshot=snapshot_json(view),
                summary_snapshot=snapshot_json(summary),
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
                PY12ScopeMember(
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
            PY12UpstreamPin(
                id=uuid4(),
                assessment_id=identifier,
                source_agent="CANONICAL",
                contract_version="canonical-financial-v1",
                upstream_assessment_id=str(dispute_id),
                claim_id=scope.claims[0].claim_id,
                line_id=scope.claims[0].line_ids[0] if scope.claims[0].line_ids else None,
                cycle_id=scope.negotiation_cycle_id,
                payload_digest=gov_result.audit.canonical_digest,
                ruleset_version=prepared.registry.version,
                valid_until=now,
                pin_snapshot=snapshot_json(scope),
            )
        )
        for pin in prepared.context.pins:
            session.add(
                PY12UpstreamPin(
                    id=uuid4(),
                    assessment_id=identifier,
                    source_agent=pin.source,
                    contract_version=pin.contract_version,
                    upstream_assessment_id=pin.assessment_id,
                    claim_id=pin.claim_id,
                    line_id=pin.line_id,
                    cycle_id=pin.negotiation_cycle_id,
                    payload_digest=pin.payload_digest,
                    ruleset_version=pin.ruleset_version,
                    valid_until=pin.valid_until,
                    pin_snapshot=snapshot_json(pin),
                )
            )
        session.add(
            PY12EvaluationSnapshotRecord(
                assessment_id=identifier,
                evaluation_at=gov_result.audit.evaluation_at,
                selection_status=gov_result.audit.selection_status,
                evaluation_status=gov_result.audit.evaluation_status,
                audit_digest=gov_result.audit.digest,
                input_digest=gov_result.audit.input_digest,
                registry_digest=gov_result.audit.registry_digest,
                policy_digest=gov_result.audit.policy_digest,
                canonical_digest=gov_result.audit.canonical_digest,
                upstream_digest=gov_result.audit.upstream_digest,
                selected_bundle_digest=gov_result.audit.selected_bundle_digest,
                applied_assumptions_digest=gov_result.audit.applied_assumptions_digest,
                result_digest=gov_result.audit.result_digest,
                audit_snapshot=snapshot_json(gov_result.audit),
            )
        )
        session.flush()

        if head is None:
            session.add(
                PY12AssessmentHead(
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
                update(PY12AssessmentHead)
                .where(
                    PY12AssessmentHead.dispute_id == dispute_id,
                    PY12AssessmentHead.scope_key == selected_key,
                    PY12AssessmentHead.revision == body.expected_head_revision,
                    PY12AssessmentHead.assessment_digest == body.expected_head_digest,
                )
                .values(assessment_id=identifier, assessment_digest=view.digest, revision=view.revision)
            )
            if changed.rowcount != 1:
                raise api_error(409, "stale_assessment_head", "Concurrent request updated the assessment head.")

        _audit(session, dispute_id, identifier, actor, "assessment.execute", now, {"digest": view.digest, "revision": view.revision})

        if body.prepare_review:
            pkg = create_py12_review_package(
                gov_result,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                assessment_digest=view.digest,
                assessment_actor_reference=actor,
                review_id=view.review_id,
            )
            session.add(
                PY12Review(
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
                PY12ReviewRevision(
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

        _record_idempotency(session, actor, "assessment.execute", key, dispute_id, request_digest, view, now)
        session.commit()
        return view
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_update", "Concurrent request changed this financial scope.") from None
    except Exception:
        session.rollback()
        raise


def read_assessment_op(session, actor: str, assessment_id: UUID, clock, *, evidence=None, grants=None) -> FinancialAssessmentView:
    return _read(session, actor, session.get(PY12Assessment, assessment_id), clock(), evidence, grants)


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
) -> list[FinancialAssessmentView]:
    if not 0 <= offset or not 1 <= limit <= 100:
        raise api_error(422, "invalid_pagination", "Invalid pagination arguments.")
    now = clock()
    m = PY12ScopeMember
    g = PY12AccessGrant
    from .py07_canonical_models import CanonicalClaim, CanonicalLine
    from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection
    # A valid member read grant is required even when the history is empty.
    # Never use an empty SELECT result as proof that this dispute is authorized.
    candidates = session.scalars(select(g).where(g.subject_reference == actor,
        g.dispute_id == dispute_id, g.permission == "assessment.read", g.active.is_(True),
        g.valid_until > now)).all()
    permitted = False
    for candidate in candidates:
        claim = session.get(CanonicalClaim, candidate.claim_id, populate_existing=True)
        if claim is None or claim.dispute_id != dispute_id:
            continue
        if candidate.line_id is not None:
            line = session.execute(select(CanonicalLine.dispute_claim_id, CanonicalLine.dispute_id)
                .where(CanonicalLine.line_item_id == candidate.line_id)).one_or_none()
            if line is None or (line.dispute_claim_id, line.dispute_id) != (candidate.claim_id, dispute_id):
                continue
        selected = canonical_scope(dispute_id, (CanonicalClaimSelection(claim_id=claim.dispute_claim_id,
            claim_number=claim.claim_number, line_ids=(candidate.line_id,) if candidate.line_id else ()),),
            negotiation_cycle_id=candidate.cycle_id, payer_organization_id=candidate.payer_organization_id)
        try:
            authorize(session, actor, selected, "assessment.read", now, conceal=True, provider=grants)
        except HTTPException as exc:
            if exc.status_code == 404:
                continue
            raise
        permitted = True
        break
    if not permitted:
        raise api_error(404, "not_found", "Financial assessment history is unavailable.")
    allowed_keys = select(g.member_key).where(
        g.subject_reference == actor,
        g.dispute_id == dispute_id,
        g.permission == "assessment.read",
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
            g.payer_organization_id == PY12Assessment.payer_organization_id,
            g.claim_id == m.claim_id,
            (g.line_id == m.line_id) | (g.line_id.is_(None) & m.line_id.is_(None)),
            (g.cycle_id == m.cycle_id) | (g.cycle_id.is_(None) & m.cycle_id.is_(None)),
            g.member_key.in_(allowed_keys),
            g.permission == "assessment.read",
        )
        .exists()
    )
    unauthorized_member = select(m.member_key).where(m.assessment_id == PY12Assessment.id, ~authorized_member).exists()
    rows = session.scalars(
        select(PY12Assessment)
        .where(PY12Assessment.dispute_id == dispute_id, ~unauthorized_member)
        .order_by(
            PY12Assessment.created_at.desc(),
            PY12Assessment.revision.desc(),
            PY12Assessment.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    return [_read(session, actor, row, now, evidence, grants) for row in rows]


def _review(session, row: PY12Review | None) -> PY12ReviewPackage:
    if row is None:
        raise api_error(404, "not_found", "Financial review is unavailable.")
    latest = session.get(PY12ReviewRevision, (row.id, row.revision))
    if latest is None:
        raise ValueError("review revision missing")
    pkg = PY12ReviewPackage.model_validate(restore_snapshot(latest.package_snapshot))
    if (
        pkg.package_digest != row.package_digest
        or latest.package_digest != row.package_digest
        or (pkg.review_id, pkg.assessment_id, pkg.dispute_id, pkg.assessment_digest, pkg.revision, pkg.state.value)
        != (row.id, row.assessment_id, row.dispute_id, row.assessment_digest, row.revision, row.state)
    ):
        raise ValueError("review snapshot integrity failure")

    revs = session.scalars(
        select(PY12ReviewRevision)
        .where(PY12ReviewRevision.review_id == row.id)
        .order_by(PY12ReviewRevision.revision)
        .limit(1002)
    ).all()
    if len(revs) != pkg.revision + 1 or len(revs) > 1001:
        raise ValueError("review revision chain incomplete")
    for idx, item in enumerate(revs):
        step_pkg = PY12ReviewPackage.model_validate(restore_snapshot(item.package_snapshot))
        if item.revision != idx or step_pkg.revision != idx or step_pkg.package_digest != item.package_digest:
            raise ValueError("review chain revision integrity failure")
        audit = session.scalar(
            select(PY12AuditEvent).where(PY12AuditEvent.review_id == row.id, PY12AuditEvent.revision == idx)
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


def read_review_op(session, actor: str, review_id: UUID, clock, *, evidence=None, grants=None) -> FinancialReviewView:
    row = session.get(PY12Review, review_id)
    if row is None:
        raise api_error(404, "not_found", "Financial review is unavailable.")
    now = clock()
    assessment = _read(session, actor, session.get(PY12Assessment, row.assessment_id), now, evidence, grants, "review.read")
    pkg = _review(session, row)
    if assessment.digest != pkg.assessment_digest:
        raise ValueError("review assessment binding mismatch")
    evidence_access(session, actor, assessment.scope, references(pkg.history), clock(), evidence)
    return FinancialReviewView.model_validate(pkg.model_dump(mode="python"))


def mutate_review_op(
    session,
    actor: str,
    identifier: UUID,
    key: str,
    clock,
    *,
    create_body: CreateFinancialReviewBody | None = None,
    transition_body=None,
    evidence=None,
    grants=None,
    runtime=None,
) -> FinancialReviewView:
    _key(key)
    if (create_body is None) == (transition_body is None):
        raise api_error(422, "invalid_review_operation", "Either create or transition payload is required.")
    is_create = create_body is not None
    operation = "review.create" if is_create else f"review.{transition_body.action.lower()}"
    digest = snapshot_digest((str(identifier), create_body if is_create else transition_body))
    try:
        if is_create:
            assessment_row = session.get(PY12Assessment, identifier)
            review_row = None
        else:
            review_row = session.get(PY12Review, identifier)
            assessment_row = session.get(PY12Assessment, review_row.assessment_id) if review_row else None
        if assessment_row is None:
            raise api_error(404, "not_found", "Assessment or review is unavailable.")

        dispute_id = assessment_row.dispute_id
        assessment_id = assessment_row.id
        if session.get_bind().dialect.name == "sqlite":
            session.rollback()
        lock_dispute(session, dispute_id)

        assessment_row = session.get(PY12Assessment, assessment_id, populate_existing=True)
        now = clock()
        assessment_view = _read(session, actor, assessment_row, now, evidence, grants, "assessment.read")
        authorize(session, actor, assessment_view.scope, operation, now, conceal=False, provider=grants)
        if is_create:
            authorize(session, actor, assessment_view.scope, "review.read", now, provider=grants)

        replay = _replay(session, actor, operation, key, digest)
        if replay is not None:
            replay_view = FinancialReviewView.model_validate(replay)
            stored = session.get(PY12ReviewRevision, (replay_view.review_id, replay_view.revision))
            if stored is None or stored.package_digest != replay_view.package_digest:
                raise ValueError("idempotent review binding failure")
            current_pkg = _review(session, session.get(PY12Review, replay_view.review_id, populate_existing=True))
            evidence_access(session, actor, assessment_view.scope, references(current_pkg.history), clock(), evidence)
            session.commit()
            return replay_view

        _current(session, assessment_view)
        snap = session.get(PY12EvaluationSnapshotRecord, assessment_id, populate_existing=True)
        audit_obj = FinancialEvaluationSnapshot.model_validate(restore_snapshot(snap.audit_snapshot))
        stored_req = FinancialAssessmentRequest.model_validate(restore_snapshot(audit_obj.input_snapshot))

        if is_create:
            if create_body.expected_assessment_digest != assessment_view.digest:
                raise api_error(409, "stale_assessment", "Expected assessment digest disagrees with current assessment.")
            existing = session.scalar(select(PY12Review).where(PY12Review.assessment_id == assessment_id))
            if existing:
                existing_package = _review(session, existing)
                evidence_access(session, actor, assessment_view.scope, references(existing_package.history), clock(), evidence)
                raise HTTPException(409, detail={"code":"review_exists", "message":"This financial assessment already has a review.",
                                               "review_id":str(existing.id)})
            pkg = create_py12_review_package(
                GovernedFinancialResult(audit=audit_obj),
                dispute_id=dispute_id,
                payer_organization_id=assessment_view.payer_organization_id,
                assessment_digest=assessment_view.digest,
                assessment_actor_reference=assessment_row.actor_reference,
            )
        else:
            review_row = session.get(PY12Review, identifier, populate_existing=True)
            previous = _review(session, review_row)
            evidence_access(session, actor, assessment_view.scope, references(previous.history), now, evidence)
            evidence_access(session, actor, assessment_view.scope, frozenset(transition_body.evidence_references), now, evidence)
            try:
                pkg = apply_py12_review_transition(
                    previous,
                    actor_reference=actor,
                    occurred_at=now,
                    expected_revision=transition_body.expected_revision,
                    expected_package_digest=transition_body.expected_package_digest,
                    assessment_digest=transition_body.assessment_digest,
                    action=transition_body.action,
                    disposition=transition_body.disposition,
                    rationale=transition_body.rationale,
                    evidence_references=transition_body.evidence_references,
                    reviewed_scenario_ids=transition_body.reviewed_scenario_ids,
                    valid_scenario_ids=frozenset(s.scenario_id for s in assessment_view.assessment.scenarios),
                )
            except PY12ReviewWorkflowError as exc:
                if exc.code == "maker_checker_violation":
                    raise api_error(403, exc.code, str(exc)) from None
                if exc.code in {"invalid_scenario_binding", "invalid_review_event", "invalid_actor"}:
                    raise api_error(422, exc.code, str(exc)) from None
                raise api_error(409, exc.code, str(exc)) from None

        # Re-verify current runtime policy & canonical ownership before persisting review mutation
        orig_policy = TrustedFinancialGovernanceContext.model_validate(restore_snapshot(audit_obj.policy_snapshot))
        rows = read_canonical_financial_records(session, assessment_view.scope)
        proxy_body = type(
            "_ProxyBody",
            (),
            {
                "scenarios": tuple(stored_req.scenarios),
                "correlation_id": assessment_view.assessment.correlation_id,
                "requested_bundle": orig_policy.requested_bundle,
                "caller_scope_hints": orig_policy.caller_scope_hints,
            },
        )()
        current_runtime = _runtime(
            session,
            actor,
            assessment_view.scope,
            assessment_id,
            assessment_view.created_at,
            clock(),
            assessment_view.assessment.correlation_id,
            proxy_body,
            runtime,
            rows=rows,
            stored_request=stored_req,
        )
        if snapshot_digest(current_runtime) != assessment_view.runtime_digest:
            raise api_error(409, "trusted_context_changed", "Trusted financial context changed; reassess before review.")
        _check_canonical(session, assessment_view.scope, current_runtime.request)
        authorize(session, actor, assessment_view.scope, operation, clock(), provider=grants)
        authorize(session, actor, assessment_view.scope, "assessment.read", clock(), provider=grants)
        if is_create:
            authorize(session, actor, assessment_view.scope, "review.read", clock(), provider=grants)
        evidence_access(session, actor, assessment_view.scope, references(pkg.history), clock(), evidence)
        snap = session.get(PY12EvaluationSnapshotRecord, assessment_id, populate_existing=True)
        current_snapshot = validated_evaluation_snapshot(snap, assessment_view.governance_digest)
        evidence_access(session, actor, assessment_view.scope, references(current_snapshot), clock(), evidence)

        if is_create:
            session.add(
                PY12Review(
                    id=pkg.review_id,
                    assessment_id=assessment_id,
                    dispute_id=dispute_id,
                    payer_organization_id=assessment_view.payer_organization_id,
                    scope_key=assessment_view.scope_key,
                    assessment_digest=assessment_view.digest,
                    assessment_actor_reference=assessment_row.actor_reference,
                    revision=0,
                    state=pkg.state.value,
                    package_digest=pkg.package_digest,
                )
            )
            session.flush()
        else:
            updated = session.execute(
                update(PY12Review)
                .where(
                    PY12Review.id == identifier,
                    PY12Review.revision == transition_body.expected_revision,
                    PY12Review.package_digest == transition_body.expected_package_digest,
                )
                .values(revision=pkg.revision, package_digest=pkg.package_digest, state=pkg.state.value)
            )
            if updated.rowcount != 1:
                raise api_error(409, "stale_review", "Review state changed concurrently.")

        session.add(
            PY12ReviewRevision(
                review_id=pkg.review_id,
                revision=pkg.revision,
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
            operation,
            now,
            {"package_digest": pkg.package_digest, "history": pkg.history},
            review_id=pkg.review_id,
            revision=pkg.revision,
        )
        review_view = FinancialReviewView.model_validate(pkg.model_dump(mode="python"))
        _record_idempotency(session, actor, operation, key, dispute_id, digest, review_view, now)
        session.commit()
        return review_view
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_update", "Concurrent request changed this financial review.") from None
    except Exception:
        session.rollback()
        raise
