"""Atomic scoped assessments and read-only projections of retained deadline facts."""
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json, restore_snapshot
from .agents.py08_deadline_compliance.event_ingestion import prepare_deadline_events, evaluate_deadline_lifecycle
from .agents.py08_deadline_compliance.governance_schemas import CalendarRegistry, DeadlineRuleRegistry, DeadlineEvaluationSnapshot, DeadlineRuleBundle
from .agents.py08_deadline_compliance.governance_service import TrustedDeadlineContext, run_governed_py08
from .agents.py08_deadline_compliance.lifecycle_schemas import (
    DeadlineEventScope, DeadlineMilestone, DeadlineEventPreparationResult, DeadlineLifecycleAssessment,
    EventSourceCoverage, NegotiationEventRecord,
    PaymentEventRecord, ScopedDeadlineAdjustment, CalendarVersionReference,
)
from .agents.py08_deadline_compliance.schemas import StrictModel
from .py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine, CanonicalDocument
from .py07_security import api_error, utc
from .py08_api_schemas import DeadlineAssessmentView, DeadlineMonitorItem, StoredDeadlineResult
from .py08_persistence_models import (
    PY08Assessment, PY08AssessmentHead, PY08DeadlineResult, PY08EventSnapshot, PY08AuditEvent, PY08Idempotency,
)
from .py08_security import lock_py08_dispute, require_deadline_permission


class DeadlineSourceSnapshot(StrictModel):
    """Trusted server-provider output; never accepted in HTTP assessment input."""
    scope: DeadlineEventScope
    negotiation_events: list[NegotiationEventRecord] = Field(default_factory=list)
    payment_events: list[PaymentEventRecord] = Field(default_factory=list)
    coverage: list[EventSourceCoverage] = Field(default_factory=list)
    adjustments: list[ScopedDeadlineAdjustment] = Field(default_factory=list)
    canonical_document_ids: list[UUID] = Field(default_factory=list)
    jurisdiction_context: dict = Field(default_factory=dict)
    plan_context: dict = Field(default_factory=dict)


@dataclass(frozen=True)
class DeadlineRuntimePolicy:
    context: TrustedDeadlineContext
    registry: DeadlineRuleRegistry = DeadlineRuleRegistry()
    calendars: CalendarRegistry = CalendarRegistry()
    milestones: tuple[DeadlineMilestone, ...] = ()


def scope_key(claim_id, line_id, cycle_id):
    return snapshot_digest((str(claim_id), str(line_id) if line_id else None, cycle_id))


def head_id(dispute_id, key):
    return uuid5(NAMESPACE_URL, f"py08/{dispute_id}/{key}")


def canonical_scope(session, dispute_id, claim_id, line_id, cycle_id):
    dispute = session.get(CanonicalDispute, dispute_id, populate_existing=True)
    claim = session.scalar(select(CanonicalClaim).where(CanonicalClaim.dispute_claim_id == claim_id,
        CanonicalClaim.dispute_id == dispute_id).execution_options(populate_existing=True))
    if dispute is None or claim is None or dispute.workflow_side != "PAYER":
        raise api_error(422, "canonical_scope_mismatch", "A canonical claim belonging to this dispute is required.")
    line = None
    if line_id is not None:
        line = session.scalar(select(CanonicalLine).where(CanonicalLine.line_item_id == line_id,
            CanonicalLine.dispute_claim_id == claim_id, CanonicalLine.dispute_id == dispute_id)
            .execution_options(populate_existing=True))
        if line is None:
            raise api_error(422, "canonical_scope_mismatch", "Selected line does not belong to this claim and dispute.")
    scope = DeadlineEventScope(dispute_id=dispute_id, claim_id=claim_id, claim_number=claim.claim_number,
                              line_id=line_id, negotiation_cycle_id=cycle_id)
    return scope, dispute, claim, line


def _authorize(session, actor, dispute, claim, line, cycle, permission, now, *, conceal=False):
    return require_deadline_permission(session, actor, dispute, scope_key(claim, line, cycle),
                                       claim, line, cycle, permission, now, conceal=conceal)


def _read_view(session, row):
    if row is None:
        raise ValueError("stored assessment is missing")
    view = DeadlineAssessmentView.model_validate(restore_snapshot(row.response_snapshot))
    if (view.digest != row.assessment_digest or view.assessment_id != row.id or view.dispute_id != row.dispute_id
            or (view.scope.claim_id, view.scope.line_id, view.scope.negotiation_cycle_id) !=
               (row.claim_id, row.line_id, row.cycle_id)
            or scope_key(row.claim_id, row.line_id, row.cycle_id) != row.scope_key):
        raise ValueError("stored assessment integrity mismatch")
    governance = DeadlineEvaluationSnapshot.model_validate(restore_snapshot(row.governance_snapshot))
    if (snapshot_digest(governance) != view.governance_digest
            or governance.governing_timezone != view.governing_timezone
            or restore_snapshot(governance.result_snapshot) != view.assessment.model_dump(mode="python")):
        raise ValueError("stored governance integrity mismatch")
    event = session.get(PY08EventSnapshot, row.id)
    if event is None:
        raise ValueError("stored event snapshot is missing")
    preparation = DeadlineEventPreparationResult.model_validate(restore_snapshot(event.preparation_snapshot))
    lifecycle = DeadlineLifecycleAssessment.model_validate(restore_snapshot(event.lifecycle_snapshot))
    if (snapshot_digest((preparation, lifecycle)) != event.payload_digest
            or snapshot_digest(preparation) != view.preparation_digest or lifecycle != view.lifecycle
            or preparation.scope != view.scope or preparation.status != view.preparation_status):
        raise ValueError("stored scoped events integrity mismatch")
    references = [ref for cycle in preparation.cycles for item in cycle.events for ref in item.evidence_references]
    references.extend(ref for item in preparation.source_coverage for ref in item.evidence_references)
    references.extend(ref for cycle in preparation.cycles for item in cycle.request.extensions_and_pauses
                      for ref in item.evidence_references)
    _authorize_evidence(session, view.scope, references)
    return view


def _replay(session, record, digest):
    if record.request_digest != digest:
        raise api_error(409, "idempotency_conflict", "Idempotency key belongs to different input.")
    if record.response_snapshot is None:
        raise api_error(409, "request_in_progress", "Original deadline assessment has not completed.")
    view = DeadlineAssessmentView.model_validate(restore_snapshot(record.response_snapshot))
    stored = _read_view(session, session.get(PY08Assessment, view.assessment_id))
    if stored != view:
        raise ValueError("idempotent response does not match its immutable assessment")
    return view


def _authorize_evidence(session, scope, references, declared_documents=()):
    for reference in references:
        try:
            document_id = UUID(reference)
        except ValueError:
            continue  # Opaque references rely on the trusted provider's authorization.
        document = session.get(CanonicalDocument, document_id, populate_existing=True)
        if document is None and document_id not in declared_documents:
            continue  # UUID syntax alone does not declare an internal document.
        if document is None or document.dispute_id != scope.dispute_id or document.visibility != "SHARED":
            raise api_error(403, "evidence_access_denied", "Referenced evidence is unavailable or unauthorized.")


def _sources(session, scope, now, provider):
    try:
        raw = provider(session, scope.model_copy(deep=True), now) if provider else DeadlineSourceSnapshot(scope=scope)
    except Exception:
        raise api_error(503, "source_unavailable", "Trusted deadline source data is unavailable.") from None
    if not isinstance(raw, DeadlineSourceSnapshot):
        raise api_error(503, "source_unavailable", "A typed trusted deadline source snapshot is required.")
    result = DeadlineSourceSnapshot.model_validate(raw.model_dump(mode="python"))
    if result.scope != scope or session.new or session.dirty or session.deleted:
        raise api_error(503, "source_scope_mismatch", "Trusted source snapshot does not match the requested scope.")
    for item in [*result.negotiation_events, *result.payment_events, *result.adjustments]:
        if item.scope != scope:
            raise api_error(422, "event_scope_mismatch", "Source records must match the exact selected cycle and line.")
    references = [ref for item in [*result.negotiation_events, *result.payment_events, *result.coverage]
                  for ref in item.evidence_references]
    references.extend(ref for item in result.adjustments for ref in item.adjustment.evidence_references)
    references.extend(str(identifier) for identifier in result.canonical_document_ids)
    _authorize_evidence(session, scope, references, result.canonical_document_ids)
    return result


def assess_deadlines(session, actor, dispute_id, body, key, clock, *, source_provider=None, policy_provider=None):
    if not isinstance(key, str) or key != key.strip() or not key or len(key) > 128:
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank idempotency key is required.")
    operation = "deadline.assess"
    identity = (actor, operation, key)
    request_digest = snapshot_digest((str(dispute_id), body))
    selected_key = scope_key(body.claim_id, body.line_id, body.negotiation_cycle_id)
    try:
        now = clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("trusted clock must be aware")
        lock_py08_dispute(session, dispute_id)
        grant = _authorize(session, actor, dispute_id, body.claim_id, body.line_id,
                           body.negotiation_cycle_id, operation, now)
        previous = session.get(PY08Idempotency, identity)
        if previous is not None:
            return _replay(session, previous, request_digest)
        scope, dispute, claim, line = canonical_scope(session, dispute_id, body.claim_id, body.line_id, body.negotiation_cycle_id)
        head = session.get(PY08AssessmentHead, head_id(dispute_id, selected_key), populate_existing=True)
        if body.expected_head_digest != (head.assessment_digest if head else None):
            raise api_error(409, "stale_assessment_head", "Reload the current scoped assessment before updating.")
        revision = head.revision + 1 if head else 1
        sources = _sources(session, scope, now, source_provider)
        try:
            policy = policy_provider(scope.model_copy(deep=True), now) if policy_provider else DeadlineRuntimePolicy(TrustedDeadlineContext(now))
        except Exception:
            raise api_error(503, "deadline_policy_unavailable", "Trusted current deadline policy is unavailable.") from None
        if (not isinstance(policy, DeadlineRuntimePolicy) or policy.context.evaluation_at != now
                or len({m.milestone_id for m in policy.milestones}) != len(policy.milestones)):
            raise api_error(503, "deadline_policy_unavailable", "Trusted current deadline policy is unavailable.")
        prepared = prepare_deadline_events(scope, dispute=dispute, claim=claim, line=line,
            negotiation_events=sources.negotiation_events, payment_events=sources.payment_events,
            source_coverage=sources.coverage, adjustments=sources.adjustments, assessment_timestamp=now,
            correlation_id=body.correlation_id or str(uuid4()))
        if len(prepared.cycles) != 1 or prepared.cycles[0].negotiation_cycle_id != scope.negotiation_cycle_id:
            raise api_error(422, "cycle_scope_mismatch", "Exactly the selected negotiation cycle is required.")
        cycle = prepared.cycles[0]
        cycle.request.jurisdiction_context = sources.jurisdiction_context
        cycle.request.plan_context = sources.plan_context
        governed = run_governed_py08(cycle.request, context=policy.context, registry=policy.registry, calendars=policy.calendars)
        lifecycle = evaluate_deadline_lifecycle(cycle, governed, policy.milestones)
        calculation = governed.assessment
        selected_bundle = (DeadlineRuleBundle.model_validate(restore_snapshot(governed.audit.selected_bundle_snapshot))
                           if governed.audit.selected_bundle_snapshot else None)
        identifier = calculation.assessment_id
        data = dict(assessment_id=identifier, dispute_id=dispute_id, scope=scope, revision=revision,
            created_at=now, governing_timezone=governed.audit.governing_timezone, assessment=calculation,
            preparation_status=prepared.status, lifecycle=lifecycle,
            governance_digest=snapshot_digest(governed.audit), preparation_digest=snapshot_digest(prepared))
        view = DeadlineAssessmentView(**data, digest=snapshot_digest(data))
        reservation = PY08Idempotency(actor_reference=actor, operation=operation, request_key=key,
            dispute_id=dispute_id, scope_key=selected_key, request_digest=request_digest)
        session.add(reservation)
        session.flush()
        session.add(PY08Assessment(id=identifier, dispute_id=dispute_id, claim_id=scope.claim_id, line_id=scope.line_id,
            cycle_id=scope.negotiation_cycle_id, scope_key=selected_key, actor_reference=actor, created_at=now,
            governing_timezone=view.governing_timezone, assessment_digest=view.digest,
            response_snapshot=snapshot_json(view), governance_snapshot=snapshot_json(governed.audit)))
        session.flush()
        session.add(PY08EventSnapshot(assessment_id=identifier, preparation_snapshot=snapshot_json(prepared),
            lifecycle_snapshot=snapshot_json(lifecycle), payload_digest=snapshot_digest((prepared, lifecycle))))
        for result in calculation.deadline_results:
            matching = [item for item in lifecycle.results if item.rule_id == result.rule_id]
            for life in matching or [None]:
                calendars = [CalendarVersionReference(calendar_id=item.calendar_id, version=item.calendar_version)
                    for item in selected_bundle.rules if item.rule.rule_id == result.rule_id and item.calendar_id
                    ] if selected_bundle else []
                payload = StoredDeadlineResult(calculation=result, lifecycle=life, calendar_versions=calendars)
                session.add(PY08DeadlineResult(id=uuid4(), assessment_id=identifier, rule_id=result.rule_id,
                    milestone_id=life.milestone_id if life else None, due_date=result.calculated_due_date,
                    lifecycle_status=life.status.value if life else "UNKNOWN", payload_snapshot=snapshot_json(payload),
                    payload_digest=snapshot_digest(payload)))
        if head is None:
            session.add(PY08AssessmentHead(id=head_id(dispute_id, selected_key), dispute_id=dispute_id,
                scope_key=selected_key, assessment_id=identifier, assessment_digest=view.digest, revision=revision))
        else:
            changed = session.execute(update(PY08AssessmentHead).where(PY08AssessmentHead.id == head.id,
                PY08AssessmentHead.assessment_digest == body.expected_head_digest, PY08AssessmentHead.revision == revision - 1)
                .values(assessment_id=identifier, assessment_digest=view.digest, revision=revision))
            if changed.rowcount != 1:
                raise api_error(409, "concurrent_assessment", "Scoped assessment changed; reload before retrying.")
        audit = {"scope": scope, "revision": revision, "before": body.expected_head_digest,
                 "after": view.digest, "governance": view.governance_digest, "request_digest": request_digest}
        session.add(PY08AuditEvent(id=uuid4(), assessment_id=identifier, actor_reference=actor, operation=operation,
            occurred_at=now, payload_snapshot=snapshot_json(audit), payload_digest=snapshot_digest(audit)))
        reservation.response_snapshot = snapshot_json(view)
        session.flush()
        _authorize(session, actor, dispute_id, scope.claim_id, scope.line_id, scope.negotiation_cycle_id, operation, clock())
        session.commit()
        return view
    except IntegrityError:
        session.rollback()
        _authorize(session, actor, dispute_id, body.claim_id, body.line_id, body.negotiation_cycle_id, operation, clock())
        previous = session.get(PY08Idempotency, identity)
        if previous is not None:
            return _replay(session, previous, request_digest)
        raise api_error(409, "concurrent_assessment", "Scoped assessment changed; reload before retrying.") from None
    except HTTPException:
        session.rollback()
        raise
    except (SQLAlchemyError, ValidationError, ValueError):
        session.rollback()
        raise api_error(503, "deadline_storage_unavailable", "Deadline assessment storage is unavailable.") from None
    except Exception:
        session.rollback()
        raise api_error(500, "deadline_operation_failed", "Deadline assessment could not complete.") from None


def read_assessment(session, actor, assessment_id, clock):
    row = session.get(PY08Assessment, assessment_id)
    if row is None:
        raise api_error(404, "not_found", "Deadline assessment is unavailable.")
    now = clock()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("trusted read clock must be aware")
    _authorize(session, actor, row.dispute_id, row.claim_id, row.line_id, row.cycle_id, "deadline.read", now, conceal=True)
    return _read_view(session, row)


def monitor_deadlines(session, actor, dispute_id, claim_id, line_id, cycle_id, clock, *, status=None, offset=0, limit=100):
    now = clock()
    if now.tzinfo is None or now.utcoffset() is None:
        raise api_error(503, "clock_unavailable", "A trusted monitoring clock is required.")
    _authorize(session, actor, dispute_id, claim_id, line_id, cycle_id, "deadline.monitor", now)
    canonical_scope(session, dispute_id, claim_id, line_id, cycle_id)
    head = session.get(PY08AssessmentHead, head_id(dispute_id, scope_key(claim_id, line_id, cycle_id)))
    if head is None:
        return []
    row = session.get(PY08Assessment, head.assessment_id)
    view = _read_view(session, row)
    if view.digest != head.assessment_digest:
        raise ValueError("scoped head integrity mismatch")
    results = session.scalars(select(PY08DeadlineResult).where(PY08DeadlineResult.assessment_id == row.id)
                              .order_by(PY08DeadlineResult.id)).all()
    items = []
    for stored in results:
        payload = restore_snapshot(stored.payload_snapshot)
        if snapshot_digest(payload) != stored.payload_digest:
            raise ValueError("deadline result integrity mismatch")
        retained = StoredDeadlineResult.model_validate(payload)
        calculation, life = retained.calculation, retained.lifecycle
        if (stored.due_date != calculation.calculated_due_date or stored.rule_id != calculation.rule_id
                or stored.lifecycle_status != (life.status.value if life else "UNKNOWN")
                or stored.milestone_id != (life.milestone_id if life else None)):
            raise ValueError("stored deadline lineage mismatch")
        delta = ((calculation.calculated_due_date - now.astimezone(ZoneInfo(view.governing_timezone)).date()).days
                 if calculation.calculated_due_date and view.governing_timezone else None)
        state = "UNKNOWN"
        if view.preparation_status == "CONFLICT" or calculation.status == "CONFLICT" or life is not None and life.status == "CONFLICT":
            state = "CONFLICT"
        elif life is not None and life.completed_date is not None and life.status in {"MET", "MISSED"}:
            state = "COMPLETED"
        elif life is not None and life.status in {"PENDING", "MISSED"} and delta is not None:
            state = "OVERDUE" if delta < 0 else "DUE" if delta == 0 else "UPCOMING"
        if status is not None and state != status:
            continue
        items.append(DeadlineMonitorItem(result_id=stored.id, assessment_id=row.id, scope=view.scope, status=state,
            rule_id=calculation.rule_id, rule_version=calculation.rule_version, ruleset_version=view.assessment.ruleset_version,
            calendar_versions=retained.calendar_versions, governance_digest=view.governance_digest, assessment_digest=view.digest,
            milestone_id=life.milestone_id if life else None, lifecycle_status=life.status.value if life else "UNKNOWN",
            due_date=calculation.calculated_due_date, completed_date=life.completed_date if life else None,
            days_remaining=max(0, delta) if delta is not None else None, days_overdue=max(0, -delta) if delta is not None else None,
            governing_timezone=view.governing_timezone, source_snapshot_at=view.created_at, evaluated_at=now,
            requires_refresh=now > view.created_at,
            human_review_required=state in {"DUE", "OVERDUE", "UNKNOWN", "CONFLICT"} or life is not None and life.human_review_required,
            evidence_references=sorted(set(calculation.evidence_references + (life.evidence_references if life else []))),
            source_references=sorted(set(view.assessment.source_references + (life.source_references if life else [])))))
    return items[offset:offset + limit]
