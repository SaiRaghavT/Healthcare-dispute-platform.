"""Prepare explicitly scoped source events and evaluate milestone lifecycle."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ...py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalLine
from .governance_schemas import CalendarDefinition, GovernedDeadlineResult, restore_snapshot
from .lifecycle_schemas import (
    AdjustmentProvenance,
    CalendarVersionReference,
    DeadlineEventPreparationResult,
    DeadlineEventScope,
    DeadlineLifecycleAssessment,
    DeadlineLifecycleResult,
    DeadlineLifecycleStatus,
    DeadlineMilestone,
    EventSourceCoverage,
    EventSourceStatus,
    NegotiationEventRecord,
    PaymentEventRecord,
    PreparationIssue,
    PreparedDeadlineCycle,
    PreparedDeadlineEvent,
    ScopedDeadlineAdjustment,
    find_deadline_result,
)
from .schemas import (
    AssessmentStatus,
    DateEvent,
    DeadlineAssessmentRequest,
    DeadlineAssessmentResponse,
    DeadlineStatus,
    EventAvailability,
    EventType,
)
from .service import _chronology_conflict


_PAYMENT_EVENT_TYPES = {
    EventType.INITIAL_PAYMENT_DATE,
    EventType.CLAIM_DENIAL_DATE,
    EventType.REMITTANCE_NOTICE_DATE,
}
_NEGOTIATION_EVENT_TYPES = {
    EventType.OPEN_NEGOTIATION_NOTICE_SENT_DATE,
    EventType.OPEN_NEGOTIATION_NOTICE_RECEIVED_DATE,
    EventType.OPEN_NEGOTIATION_START_DATE,
    EventType.OPEN_NEGOTIATION_END_DATE,
    EventType.NEGOTIATION_RESOLUTION_DATE,
    EventType.IDR_INITIATION_DATE,
    EventType.IDR_SUBMISSION_DATE,
    EventType.IDR_DETERMINATION_DATE,
}


def _issue(code, message, *, source=None, record_id=None, event_type=None, cycle_id=None):
    return PreparationIssue(
        code=code,
        message=message,
        source=source,
        record_id=record_id,
        event_type=event_type,
        negotiation_cycle_id=cycle_id,
    )


def _source_reference(source_system, table, identifier, column):
    return f"{source_system or 'canonical'}/public.{table}/{identifier}/{column}"


def _owned_scope(root: DeadlineEventScope, supplied: DeadlineEventScope, *, allow_cycle=True) -> bool:
    if (root.dispute_id, root.claim_id, root.claim_number) != (
        supplied.dispute_id, supplied.claim_id, supplied.claim_number
    ):
        return False
    if supplied.line_id is not None and supplied.line_id != root.line_id:
        return False
    if not allow_cycle and supplied.negotiation_cycle_id is not None:
        return False
    if root.negotiation_cycle_id and supplied.negotiation_cycle_id not in (
        None, root.negotiation_cycle_id
    ):
        return False
    return True


def _local_zone(timezone_name, timestamp):
    return ZoneInfo(timezone_name) if timezone_name else timestamp.tzinfo


def _normalize_record(record, *, target_timezone=None):
    timestamp = record.event_timestamp
    timezone_name = record.timezone_name
    availability = getattr(record, "availability", EventAvailability.AVAILABLE)
    original_timezone = timezone_name or (str(timestamp.tzinfo) if timestamp is not None else None)
    if timestamp is not None and timezone_name:
        local_date = timestamp.astimezone(ZoneInfo(timezone_name)).date()
    elif timestamp is not None:
        local_date = timestamp.date()
    else:
        local_date = None
    if (availability == EventAvailability.AVAILABLE and record.event_date is not None
            and local_date is not None and record.event_date != local_date):
        return None, original_timezone, "event_date_timestamp_conflict"
    normalized = None
    if timestamp is not None:
        normalized = timestamp.astimezone(
            ZoneInfo(target_timezone) if target_timezone else timezone.utc
        )
    return normalized, original_timezone, None


def _as_negotiation_record(value):
    return value if isinstance(value, NegotiationEventRecord) else NegotiationEventRecord.model_validate(value)


def _as_payment_record(value):
    return value if isinstance(value, PaymentEventRecord) else PaymentEventRecord.model_validate(value)


def _canonical_events(scope, dispute, claim, line, issues):
    events = []
    dispute_reference = _source_reference(
        getattr(dispute, "source_system", None), "dispute_case", dispute.dispute_id, "dispute_id"
    )
    claim_reference = _source_reference(
        getattr(claim, "source_system", None), "dispute_claim", claim.dispute_claim_id, "claim_number"
    )
    coverage = [
        EventSourceCoverage(
            source="canonical_dispute",
            status=EventSourceStatus.AVAILABLE,
            source_reference=dispute_reference,
            evidence_references=[dispute_reference],
        ),
        EventSourceCoverage(
            source="canonical_claim",
            status=EventSourceStatus.AVAILABLE,
            source_reference=claim_reference,
            evidence_references=[claim_reference],
        ),
    ]
    if line is None:
        coverage.append(EventSourceCoverage(
            source="canonical_line",
            status=EventSourceStatus.UNAVAILABLE,
            reason="A selected canonical line record is unavailable.",
        ))
        return events, coverage

    reference = _source_reference(
        getattr(line, "source_system", None), "dispute_line_item", line.line_item_id, "service_date"
    )
    coverage.append(EventSourceCoverage(
        source="canonical_line",
        status=EventSourceStatus.AVAILABLE,
        source_reference=reference,
        evidence_references=[reference],
    ))
    if line.service_date is None:
        events.append({
            "record_id": str(line.line_item_id),
            "scope": scope,
            "event_type": EventType.SERVICE_DATE,
            "event_date": None,
            "event_timestamp": None,
            "timezone_name": None,
            "availability": EventAvailability.MISSING,
            "source_system": getattr(line, "source_system", None) or "canonical",
            "source_reference": reference,
            "observed_at": None,
            "evidence_references": [reference],
            "source_records": [{"record_type": "CanonicalLine", "line_item_id": str(line.line_item_id),
                                "service_date": None}],
        })
    else:
        events.append({
            "record_id": str(line.line_item_id),
            "scope": scope,
            "event_type": EventType.SERVICE_DATE,
            "event_date": line.service_date,
            "event_timestamp": None,
            "timezone_name": None,
            "availability": EventAvailability.AVAILABLE,
            "source_system": getattr(line, "source_system", None) or "canonical",
            "source_reference": reference,
            "observed_at": None,
            "evidence_references": [reference],
            "source_records": [{"record_type": "CanonicalLine", "line_item_id": str(line.line_item_id),
                                "service_date": line.service_date.isoformat()}],
        })
    return events, coverage


def _make_source_event(record, *, target_timezone, issues, source_records=None):
    normalized, original_timezone, date_error = _normalize_record(
        record, target_timezone=target_timezone
    )
    availability = record.availability
    event_date = record.event_date
    timestamp = record.event_timestamp
    reason = date_error
    if date_error:
        availability = EventAvailability.CONFLICT
        issues.append(_issue(
            date_error,
            "The supplied event date disagrees with its timestamp in the declared source timezone.",
            source=record.source_system,
            record_id=record.record_id,
            event_type=record.event_type,
            cycle_id=record.scope.negotiation_cycle_id,
        ))
    elif availability == EventAvailability.AVAILABLE and not record.evidence_references:
        availability = EventAvailability.MISSING
        event_date = None
        timestamp = None
        normalized = None
        reason = "event_evidence_unavailable"
        issues.append(_issue(
            "event_evidence_unavailable",
            "A source identity was supplied without completion evidence; the event was not selected.",
            source=record.source_system,
            record_id=record.record_id,
            event_type=record.event_type,
            cycle_id=record.scope.negotiation_cycle_id,
        ))
    elif availability != EventAvailability.AVAILABLE:
        reason = reason or f"event_source_{availability.value}"
    if availability != EventAvailability.AVAILABLE:
        event_date = None
        timestamp = None
        normalized = None
    return {
        "record_id": record.record_id,
        "scope": record.scope,
        "event_type": record.event_type,
        "event_date": event_date,
        "event_timestamp": timestamp,
        "normalized_timestamp": normalized,
        "original_timezone": original_timezone,
        "timezone_name": record.timezone_name,
        "availability": availability,
        "source_system": record.source_system,
        "source_reference": record.source_reference,
        "observed_at": record.observed_at,
        "evidence_references": list(record.evidence_references),
        "reason": reason,
        "source_records": source_records or [record.model_dump(mode="json")],
    }


def _merge_repeated_identities(events, issues):
    merged = {}
    order = []
    for event in events:
        key = (
            event["source_system"], event["record_id"], event["event_type"],
            event["scope"].dispute_id, event["scope"].claim_id, event["scope"].line_id,
            event["scope"].negotiation_cycle_id,
        )
        if key not in merged:
            merged[key] = event
            order.append(key)
            continue
        previous = merged[key]
        same = all(previous[field] == event[field] for field in (
            "event_date", "event_timestamp", "availability", "timezone_name"
        ))
        previous["evidence_references"] = sorted(set(
            previous["evidence_references"] + event["evidence_references"]
        ))
        previous["source_references"] = sorted(set(
            previous.get("source_references", [previous["source_reference"]])
            + [event["source_reference"]]
        ))
        previous["source_records"].extend(event["source_records"])
        if not same:
            previous.update({
                "event_date": None,
                "event_timestamp": None,
                "normalized_timestamp": None,
                "availability": EventAvailability.CONFLICT,
                "reason": "event_identity_conflict",
            })
            issues.append(_issue(
                "event_identity_conflict",
                "One source event identity has inconsistent event values; neither value was selected.",
                source=event["source_system"],
                record_id=event["record_id"],
                event_type=event["event_type"],
                cycle_id=event["scope"].negotiation_cycle_id,
            ))
    return [merged[key] for key in order]


def _prepared_event(event):
    source_references = event.get("source_references", [event["source_reference"]])
    return PreparedDeadlineEvent(
        event_type=event["event_type"],
        scope=event["scope"],
        record_ids=[event["record_id"]],
        event_date=event["event_date"],
        event_timestamp=event["event_timestamp"],
        normalized_timestamp=event.get("normalized_timestamp"),
        original_timezone=event.get("original_timezone"),
        timezone_name=event.get("timezone_name"),
        availability=event["availability"],
        source_systems=[event["source_system"]],
        source_references=source_references,
        observed_at=event["observed_at"],
        evidence_references=event["evidence_references"],
        reason=event.get("reason"),
        source_records=event["source_records"],
    )


def _date_event(event):
    has_time = event["event_date"] is not None or event["event_timestamp"] is not None
    availability = event["availability"]
    if availability == EventAvailability.AVAILABLE and not has_time:
        availability = EventAvailability.MISSING
    values = {}
    if availability == EventAvailability.AVAILABLE:
        values = {
            "event_date": event["event_date"],
            "event_timestamp": event["event_timestamp"],
        }
    return DateEvent(
        event_type=event["event_type"],
        availability=availability,
        source_reference=event.get("source_references", [event["source_reference"]])[0],
        evidence_references=event["evidence_references"],
        observed_at=event["observed_at"],
        timezone_name=event.get("timezone_name"),
        validation_message=event.get("reason"),
        **values,
    )


def _coverage_for(scope, line, supplied, issues):
    rows = {
        "canonical_dispute": EventSourceCoverage(
            source="canonical_dispute", status=EventSourceStatus.AVAILABLE
        ),
        "canonical_claim": EventSourceCoverage(
            source="canonical_claim", status=EventSourceStatus.AVAILABLE
        ),
        "canonical_line": EventSourceCoverage(
            source="canonical_line",
            status=EventSourceStatus.AVAILABLE if line is not None else EventSourceStatus.UNAVAILABLE,
            complete=False,
            reason=None if line is not None else "No selected canonical line record was supplied.",
        ),
        "negotiation": EventSourceCoverage(
            source="negotiation", status=EventSourceStatus.UNAVAILABLE,
            reason="Negotiation source coverage was not supplied.",
        ),
        "payment": EventSourceCoverage(
            source="payment", status=EventSourceStatus.UNAVAILABLE,
            reason="Payment source coverage was not supplied.",
        ),
    }
    for coverage in supplied:
        item = coverage if isinstance(coverage, EventSourceCoverage) else EventSourceCoverage.model_validate(coverage)
        if item.source in {"canonical_dispute", "canonical_claim", "canonical_line"}:
            issues.append(_issue(
                "canonical_coverage_not_authoritative",
                "Canonical entity availability is determined from the selected records, not caller assertions.",
                source=item.source,
            ))
            continue
        prior = rows[item.source]
        if prior.status != EventSourceStatus.UNAVAILABLE and prior.model_dump() != item.model_dump():
            rows[item.source] = EventSourceCoverage(
                source=item.source, status=EventSourceStatus.CONFLICT,
                reason="Conflicting source coverage assertions were supplied.",
            )
            issues.append(_issue(
                "source_coverage_conflict",
                "Conflicting coverage assertions prevent a reliable absence decision.",
                source=item.source,
            ))
        else:
            rows[item.source] = item
    for name in ("negotiation", "payment"):
        if rows[name].status != EventSourceStatus.AVAILABLE or not rows[name].complete:
            issues.append(_issue(
                f"{name}_source_{rows[name].status.value}",
                rows[name].reason or f"{name.capitalize()} source coverage is incomplete.",
                source=name,
            ))
    return list(rows.values())


def _mark_source_unavailable(coverage, source, reason):
    for index, item in enumerate(coverage):
        if item.source == source:
            if item.status == EventSourceStatus.CONFLICT:
                return
            coverage[index] = EventSourceCoverage(
                source=source,
                status=EventSourceStatus.UNAVAILABLE,
                source_reference=item.source_reference,
                evidence_references=item.evidence_references,
                reason=reason,
            )
            return


def prepare_deadline_events(
    scope: DeadlineEventScope | dict,
    *,
    dispute: CanonicalDispute,
    claim: CanonicalClaim,
    line: CanonicalLine | None = None,
    negotiation_events: Iterable[NegotiationEventRecord | dict] = (),
    payment_events: Iterable[PaymentEventRecord | dict] = (),
    source_coverage: Iterable[EventSourceCoverage | dict] = (),
    adjustments: Iterable[ScopedDeadlineAdjustment | dict] = (),
    assessment_timestamp: datetime,
    correlation_id: str,
) -> DeadlineEventPreparationResult:
    """Adapt selected canonical entities and supplied event records without persistence."""
    scope = scope if isinstance(scope, DeadlineEventScope) else DeadlineEventScope.model_validate(scope)
    issues: list[PreparationIssue] = []
    if not isinstance(assessment_timestamp, datetime):
        raise TypeError("assessment_timestamp must be a datetime")
    if assessment_timestamp.tzinfo is None or assessment_timestamp.utcoffset() is None:
        raise ValueError("assessment_timestamp must be timezone-aware")
    if not correlation_id.strip():
        raise ValueError("correlation_id must be nonblank")

    entity_matches = (
        isinstance(dispute, CanonicalDispute)
        and str(dispute.dispute_id) == str(scope.dispute_id)
        and isinstance(claim, CanonicalClaim)
        and str(claim.dispute_id) == str(scope.dispute_id)
        and str(claim.dispute_claim_id) == str(scope.claim_id)
        and claim.claim_number == scope.claim_number
    )
    if line is not None:
        entity_matches = entity_matches and (
            isinstance(line, CanonicalLine)
            and scope.line_id is not None
            and str(line.dispute_id) == str(scope.dispute_id)
            and str(line.dispute_claim_id) == str(scope.claim_id)
            and str(line.line_item_id) == str(scope.line_id)
        )
    elif scope.line_id is not None:
        issues.append(_issue(
            "canonical_line_unavailable",
            "The selected line record is unavailable; no line event was inferred.",
            source="canonical_line",
        ))
    if not entity_matches:
        issues.append(_issue(
            "canonical_scope_mismatch",
            "Canonical dispute, claim, or line ownership does not match the requested scope.",
            source="canonical",
        ))

    coverage = _coverage_for(scope, line if entity_matches else None, source_coverage, issues)
    events: list[dict] = []
    unmapped_source_records = []
    if entity_matches:
        canonical_events, canonical_coverage = _canonical_events(scope, dispute, claim, line, issues)
        events.extend(canonical_events)
        for item in canonical_coverage:
            current = next((row for row in coverage if row.source == item.source), None)
            if current is not None:
                coverage[coverage.index(current)] = item

    normalized_negotiation = []
    normalized_payments = []
    for supplied, adapter, destination, source_name in (
        (negotiation_events, _as_negotiation_record, normalized_negotiation, "negotiation"),
        (payment_events, _as_payment_record, normalized_payments, "payment"),
    ):
        for raw in supplied:
            try:
                record = adapter(raw)
            except (ValidationError, TypeError, ValueError):
                _mark_source_unavailable(
                    coverage,
                    source_name,
                    f"A {source_name} source record failed validation.",
                )
                issues.append(_issue(
                    f"{source_name}_record_invalid",
                    f"A supplied {source_name} event failed typed validation.",
                    source=source_name,
                ))
                continue
            if not _owned_scope(scope, record.scope):
                issues.append(_issue(
                    "event_scope_mismatch",
                    "A supplied event belongs to a different dispute, claim, line, or negotiation cycle.",
                    source=source_name,
                    record_id=record.record_id,
                    event_type=getattr(record, "event_type", None),
                    cycle_id=record.scope.negotiation_cycle_id,
                ))
                continue
            if source_name == "payment":
                event_type = record.event_type
                if event_type is None:
                    issues.append(_issue(
                        "payment_event_not_a_milestone",
                        "Additional, pending, reversed, or unknown payments are retained but are not mapped to a completion event.",
                        source="payment",
                        record_id=record.record_id,
                        cycle_id=record.scope.negotiation_cycle_id,
                    ))
                    unmapped_source_records.append(record.model_dump(mode="json"))
                    continue
                record_payload = record.model_dump(mode="python")
                record_payload["event_type"] = event_type
                record_payload["availability"] = (
                    EventAvailability.AVAILABLE if record.completion_status == "confirmed"
                    else EventAvailability.MISSING
                )
                if record_payload["availability"] != EventAvailability.AVAILABLE:
                    record_payload["event_date"] = None
                    record_payload["event_timestamp"] = None
                    record_payload["evidence_references"] = list(record.evidence_references)
                    record_payload["record_id"] = record.record_id
                    record_payload["source_system"] = record.source_system
                    record_payload["source_reference"] = record.source_reference
                    record_payload["scope"] = record.scope
                    record_payload["observed_at"] = record.observed_at
                    record_payload["timezone_name"] = record.timezone_name
                    record_payload["source_records"] = [record.model_dump(mode="json")]
                    record_payload["reason"] = f"payment_{record.completion_status}"
                    issues.append(_issue(
                        f"payment_{record.completion_status}",
                        "Payment evidence does not establish a completed deadline milestone.",
                        source="payment",
                        record_id=record.record_id,
                        event_type=event_type,
                    ))
                    destination.append(record)
                    events.append(record_payload)
                    continue
                # The event type only exists for explicitly confirmed initial payment,
                # denial, or remittance records; aggregate paid amounts are never read.
                record_payload["source_records"] = [record.model_dump(mode="json")]
                record_payload["source_reference"] = record.source_reference
                record_payload["source_system"] = record.source_system
                record_payload["record_id"] = record.record_id
                record_payload["scope"] = record.scope
                record_payload["observed_at"] = record.observed_at
                record_payload["evidence_references"] = list(record.evidence_references)
                normalized, original_timezone, date_error = _normalize_record(
                    record
                )
                record_payload["normalized_timestamp"] = normalized
                record_payload["original_timezone"] = original_timezone
                record_payload["reason"] = date_error
                if date_error:
                    record_payload["availability"] = EventAvailability.CONFLICT
                    record_payload["event_date"] = None
                    record_payload["event_timestamp"] = None
                    issues.append(_issue(
                        date_error,
                        "The payment milestone date disagrees with its timestamp in the declared source timezone.",
                        source="payment",
                        record_id=record.record_id,
                        event_type=event_type,
                    ))
                elif not record.evidence_references:
                    record_payload["availability"] = EventAvailability.MISSING
                    record_payload["event_date"] = None
                    record_payload["event_timestamp"] = None
                    record_payload["normalized_timestamp"] = None
                    record_payload["reason"] = "event_evidence_unavailable"
                    issues.append(_issue(
                        "event_evidence_unavailable",
                        "A payment source identity was supplied without completion evidence; the event was not selected.",
                        source="payment",
                        record_id=record.record_id,
                        event_type=event_type,
                    ))
                destination.append(record)
                events.append(record_payload)
                continue
            destination.append(record)
            events.append(_make_source_event(
                record, target_timezone=None, issues=issues
            ))

    scoped_adjustments = []
    for raw in adjustments:
        try:
            item = raw if isinstance(raw, ScopedDeadlineAdjustment) else ScopedDeadlineAdjustment.model_validate(raw)
        except (ValidationError, TypeError, ValueError):
            issues.append(_issue(
                "adjustment_record_invalid",
                "A supplied deadline adjustment failed typed validation.",
                source="adjustment",
            ))
            continue
        if not _owned_scope(scope, item.scope):
            issues.append(_issue(
                "adjustment_scope_mismatch",
                "A deadline adjustment belongs to a different dispute, claim, line, or cycle.",
                source="adjustment",
                record_id=item.adjustment.record_id,
                cycle_id=item.scope.negotiation_cycle_id,
            ))
            continue
        scoped_adjustments.append(item)

    cycles_present = {
        record.scope.negotiation_cycle_id
        for record in normalized_negotiation
        if record.scope.negotiation_cycle_id is not None
    }
    cycles_present.update(
        record.scope.negotiation_cycle_id
        for record in normalized_payments
        if record.scope.negotiation_cycle_id is not None
    )
    cycle_ids = (
        [scope.negotiation_cycle_id] if scope.negotiation_cycle_id
        else sorted(cycles_present) if cycles_present
        else [None]
    )

    cycles = []
    for cycle_id in cycle_ids:
        cycle_issues = [
            item for item in issues
            if item.negotiation_cycle_id in (None, cycle_id)
            or item.code in {"event_scope_mismatch", "adjustment_scope_mismatch"}
        ]
        cycle_events = [
            event for event in events
            if event["scope"].negotiation_cycle_id in (None, cycle_id)
        ]
        cycle_events = _merge_repeated_identities(cycle_events, cycle_issues)
        values_by_type = {}
        for event in cycle_events:
            if event["availability"] == EventAvailability.AVAILABLE:
                values_by_type.setdefault(event["event_type"], set()).add(
                    (event["event_date"], event["event_timestamp"])
                )
        for event_type, values in values_by_type.items():
            if len(values) > 1:
                cycle_issues.append(_issue(
                    "conflicting_event_values",
                    "Different source records disagree on one event type in this scope; no value was selected.",
                    source="event_reconciliation",
                    event_type=event_type,
                    cycle_id=cycle_id,
                ))
        if any(event["availability"] == EventAvailability.CONFLICT for event in cycle_events):
            cycle_issues.append(_issue(
                "event_availability_conflict",
                "An event source explicitly reports conflicting evidence.",
                source="event_reconciliation",
                cycle_id=cycle_id,
            ))
        if any(event["availability"] == EventAvailability.INVALID for event in cycle_events):
            cycle_issues.append(_issue(
                "event_availability_invalid",
                "An event source explicitly reports invalid evidence.",
                source="event_reconciliation",
                cycle_id=cycle_id,
            ))
        cycle_events.sort(key=lambda event: (
            event["event_type"].value,
            event.get("event_date") or date.min,
            event.get("event_timestamp") or datetime.min.replace(tzinfo=timezone.utc),
            event["source_system"],
            event["record_id"],
        ))
        request = DeadlineAssessmentRequest(
            dispute_id=str(scope.dispute_id),
            assessment_timestamp=assessment_timestamp,
            correlation_id=correlation_id,
            events=[_date_event(event) for event in cycle_events],
            extensions_and_pauses=[
                item.adjustment for item in scoped_adjustments
                if item.scope.negotiation_cycle_id in (None, cycle_id)
            ],
        )
        chronology = _chronology_conflict(request)
        if chronology is not None:
            cycle_issues.append(_issue(
                "event_chronology_conflict",
                "Events in this scope or negotiation cycle are out of order; no value was inferred.",
                source="event_reconciliation",
                cycle_id=cycle_id,
            ))
        cycle_sources = [
            item for item in coverage
            if item.source in {"canonical_dispute", "canonical_claim"}
            or item.source == "canonical_line" and scope.line_id is not None
            or item.source in {"negotiation", "payment"}
        ]
        if any(issue.code in {
            "canonical_scope_mismatch", "event_scope_mismatch", "adjustment_scope_mismatch",
            "event_identity_conflict", "event_date_timestamp_conflict", "event_chronology_conflict",
            "conflicting_event_values", "event_availability_conflict", "source_coverage_conflict",
        } for issue in cycle_issues):
            cycle_status = "CONFLICT"
        elif (
            any(issue.code in {"event_availability_invalid", "adjustment_record_invalid"}
                for issue in cycle_issues)
            or scope.line_id is not None and (
                not any(item.source == "canonical_line" and item.status == EventSourceStatus.AVAILABLE
                        for item in cycle_sources)
                or any(event["event_type"] == EventType.SERVICE_DATE
                       and event["availability"] != EventAvailability.AVAILABLE
                       for event in cycle_events)
            )
            or any(
                item.status != EventSourceStatus.AVAILABLE or not item.complete
                for item in cycle_sources if item.source in {"negotiation", "payment"}
            )
        ):
            cycle_status = "UNKNOWN"
        else:
            cycle_status = "READY"
        prepared_events = [_prepared_event(event) for event in cycle_events]
        cycles.append(PreparedDeadlineCycle(
            scope=scope,
            negotiation_cycle_id=cycle_id,
            request=request,
            status=cycle_status,
            events=prepared_events,
            source_coverage=cycle_sources,
            issues=cycle_issues,
            governing_timezone=None,
        ))

    if any(cycle.status == "CONFLICT" for cycle in cycles):
        overall = "CONFLICT"
    elif any(cycle.status == "UNKNOWN" for cycle in cycles):
        overall = "UNKNOWN"
    else:
        overall = "READY"
    return DeadlineEventPreparationResult(
        scope=scope,
        status=overall,
        cycles=cycles,
        source_coverage=coverage,
        issues=issues,
        unmapped_source_records=unmapped_source_records,
    )


def _coverage_source(event_type):
    if event_type == EventType.SERVICE_DATE:
        return "canonical_line"
    if event_type in _PAYMENT_EVENT_TYPES:
        return "payment"
    if event_type in _NEGOTIATION_EVENT_TYPES:
        return "negotiation"
    return None


def _completion_day(event, governing_timezone):
    if event.event_timestamp is not None:
        zone = ZoneInfo(governing_timezone) if governing_timezone else (
            ZoneInfo(event.timezone_name) if event.timezone_name else event.event_timestamp.tzinfo
        )
        timestamp_day = event.event_timestamp.astimezone(zone).date()
        if event.event_date is not None and event.event_date != timestamp_day:
            return None, event.event_timestamp, "completion_timezone_conflict"
        return timestamp_day, event.event_timestamp, None
    return event.event_date, None, None


def evaluate_deadline_lifecycle(
    cycle: PreparedDeadlineCycle,
    assessment: DeadlineAssessmentResponse | GovernedDeadlineResult,
    milestones: Iterable[DeadlineMilestone | dict],
) -> DeadlineLifecycleAssessment:
    """Evaluate actual completion evidence separately from deadline compliance."""
    governed = isinstance(assessment, GovernedDeadlineResult)
    audit = assessment.audit if governed else None
    response = assessment.assessment if governed else assessment
    governing_timezone = audit.governing_timezone if audit is not None else cycle.governing_timezone
    evaluation_at = audit.evaluation_at if audit is not None else response.assessment_timestamp
    if governing_timezone:
        evaluation_day = evaluation_at.astimezone(ZoneInfo(governing_timezone)).date()
    else:
        evaluation_day = evaluation_at.date()
    calendar_versions = []
    if audit is not None:
        for payload in audit.calendar_snapshots:
            calendar = CalendarDefinition.model_validate(restore_snapshot(payload))
            calendar_versions.append(CalendarVersionReference(
                calendar_id=calendar.calendar_id, version=calendar.version
            ))
    calendar_versions = sorted(
        calendar_versions, key=lambda item: (item.calendar_id, item.version)
    )

    issues = list(cycle.issues)
    identity_matches = (
        response.dispute_id == cycle.request.dispute_id
        and response.assessment_id == cycle.request.assessment_id
        and response.correlation_id == cycle.request.correlation_id
    )
    if not identity_matches:
        issues.append(_issue(
            "assessment_identity_mismatch",
            "The deadline response does not belong to this prepared dispute assessment.",
            source="lifecycle",
            cycle_id=cycle.negotiation_cycle_id,
        ))

    results = []
    for raw_milestone in milestones:
        milestone = (
            raw_milestone if isinstance(raw_milestone, DeadlineMilestone)
            else DeadlineMilestone.model_validate(raw_milestone)
        )
        deadline = find_deadline_result(response, milestone.rule_id)
        reason_codes = []
        status = DeadlineLifecycleStatus.UNKNOWN
        completed_date = completed_at = due_date = None
        evidence_references, source_references = [], []
        if not identity_matches:
            status = DeadlineLifecycleStatus.CONFLICT
            reason_codes.append("assessment_identity_mismatch")
        elif cycle.status == "CONFLICT":
            status = DeadlineLifecycleStatus.CONFLICT
            reason_codes.append("event_preparation_conflict")
        elif any(issue.code == "adjustment_record_invalid" for issue in cycle.issues):
            reason_codes.append("adjustment_evidence_invalid")
        elif deadline is None:
            reason_codes.append("deadline_result_unavailable")
        elif (deadline.status == DeadlineStatus.CONFLICT
              or response.overall_assessment_status == AssessmentStatus.CONFLICT):
            status = DeadlineLifecycleStatus.CONFLICT
            reason_codes.append("deadline_assessment_conflict")
        elif deadline.calculated_due_date is None or deadline.status in (
            DeadlineStatus.UNKNOWN, DeadlineStatus.NOT_APPLICABLE
        ):
            reason_codes.append("deadline_due_date_unavailable")
        else:
            due_date = deadline.calculated_due_date
            matching = [
                event for event in cycle.events
                if event.event_type == milestone.completion_event_type
            ]
            conflicts = [event for event in matching if event.availability == EventAvailability.CONFLICT]
            invalid = [event for event in matching if event.availability == EventAvailability.INVALID]
            available = [event for event in matching if event.availability == EventAvailability.AVAILABLE]
            insufficient = [
                event for event in matching
                if event.availability == EventAvailability.MISSING
                and event.reason not in {"payment_pending", "payment_reversed"}
            ]
            if conflicts:
                status = DeadlineLifecycleStatus.CONFLICT
                reason_codes.append("completion_event_conflict")
            elif invalid:
                reason_codes.append("completion_evidence_invalid")
            elif insufficient:
                reason_codes.append("completion_evidence_insufficient")
            elif available:
                occurrences = []
                occurrence_conflict = False
                for event in available:
                    day, instant, error = _completion_day(event, governing_timezone)
                    if error or day is None:
                        occurrence_conflict = True
                        break
                    if instant is not None and instant > evaluation_at:
                        occurrence_conflict = True
                        break
                    if instant is None and day > evaluation_day:
                        occurrence_conflict = True
                        break
                    occurrences.append((day, instant, event))
                distinct = {(day, instant) for day, instant, _ in occurrences}
                if occurrence_conflict or len(distinct) > 1:
                    status = DeadlineLifecycleStatus.CONFLICT
                    reason_codes.append("completion_event_conflict")
                else:
                    completed_date, completed_at, _ = occurrences[0]
                    evidence_references = sorted({
                        reference for _, _, event in occurrences
                        for reference in event.evidence_references
                    })
                    source_references = sorted({
                        reference for _, _, event in occurrences
                        for reference in event.source_references
                    })
                    status = (
                        DeadlineLifecycleStatus.MET if completed_date <= due_date
                        else DeadlineLifecycleStatus.MISSED
                    )
                    if status == DeadlineLifecycleStatus.MISSED:
                        reason_codes.append("completion_after_due_date")
            else:
                source = _coverage_source(milestone.completion_event_type)
                coverage = next(
                    (item for item in cycle.source_coverage if item.source == source), None
                )
                if coverage is not None and coverage.status == EventSourceStatus.CONFLICT:
                    status = DeadlineLifecycleStatus.CONFLICT
                    reason_codes.append("completion_source_conflict")
                elif (coverage is not None
                      and coverage.status == EventSourceStatus.AVAILABLE
                      and coverage.complete
                      and coverage.covered_through is not None
                      and coverage.covered_through >= evaluation_at):
                    if evaluation_day <= due_date:
                        status = DeadlineLifecycleStatus.PENDING
                        reason_codes.append("completion_not_yet_evidenced")
                    else:
                        status = DeadlineLifecycleStatus.MISSED
                        reason_codes.append("no_completion_in_complete_source_after_due_date")
                    source_references = [coverage.source_reference] if coverage.source_reference else []
                    evidence_references = list(coverage.evidence_references)
                else:
                    reason_codes.append(
                        "completion_source_stale" if coverage is not None
                        and coverage.status == EventSourceStatus.AVAILABLE
                        and coverage.complete else
                        "completion_source_unavailable_or_incomplete"
                    )
        adjustments = [
            AdjustmentProvenance(
                record_id=item.record_id,
                source_reference=item.source_reference,
                evidence_references=item.evidence_references,
            )
            for item in cycle.request.extensions_and_pauses
        ]
        results.append(DeadlineLifecycleResult(
            milestone_id=milestone.milestone_id,
            rule_id=milestone.rule_id,
            rule_version=deadline.rule_version if deadline is not None else None,
            ruleset_version=response.ruleset_version,
            status=status,
            completion_event_type=milestone.completion_event_type,
            due_date=due_date,
            completed_date=completed_date,
            completed_at=completed_at,
            evidence_references=evidence_references,
            source_references=source_references,
            governing_timezone=governing_timezone,
            calendar_versions=calendar_versions,
            adjustments=adjustments,
            reason_codes=reason_codes,
            human_review_required=status != DeadlineLifecycleStatus.MET,
        ))

        issues.append(_issue(
            "no_milestones_requested",
            "No lifecycle milestones were supplied for evaluation.",
            source="lifecycle",
            cycle_id=cycle.negotiation_cycle_id,
        ))
    statuses = [result.status for result in results]
    if not identity_matches or DeadlineLifecycleStatus.CONFLICT in statuses:
        overall = DeadlineLifecycleStatus.CONFLICT
    elif DeadlineLifecycleStatus.UNKNOWN in statuses:
        overall = DeadlineLifecycleStatus.UNKNOWN
    elif DeadlineLifecycleStatus.MISSED in statuses:
        overall = DeadlineLifecycleStatus.MISSED
    elif DeadlineLifecycleStatus.PENDING in statuses:
        overall = DeadlineLifecycleStatus.PENDING
    else:
        overall = DeadlineLifecycleStatus.MET if results else DeadlineLifecycleStatus.UNKNOWN
    return DeadlineLifecycleAssessment(
        dispute_id=cycle.request.dispute_id,
        assessment_id=cycle.request.assessment_id,
        correlation_id=cycle.request.correlation_id,
        claim_id=cycle.scope.claim_id,
        line_id=cycle.scope.line_id,
        negotiation_cycle_id=cycle.negotiation_cycle_id,
        assessment_timestamp=evaluation_at,
        overall_status=overall,
        results=results,
        issues=issues,
    )
