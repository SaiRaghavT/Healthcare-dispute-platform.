from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py08_deadline_compliance import (
    DeadlineEventScope,
    DeadlineLifecycleStatus,
    DeadlineMilestone,
    EventSourceCoverage,
    EventSourceStatus,
    NegotiationEventRecord,
    PaymentEventRecord,
    ScopedDeadlineAdjustment,
    evaluate_deadline_lifecycle,
    prepare_deadline_events,
    run_py08,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance import governance_service
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import (
    CalendarRegistry,
    DeadlineRuleRegistry,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import (
    AdjustmentApprovalStatus,
    AdjustmentKind,
    DeadlineStatus,
    EventAvailability,
    EventType,
    ExtensionPauseRecord,
)
from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalClaim,
    CanonicalDispute,
    CanonicalLine,
)
from test_py08_deadline_compliance import config as fixture_config
from test_py08_deadline_compliance import rule as fixture_rule
from test_py08_rule_governance import environment as governance_environment


DISPUTE_ID = uuid4()
CLAIM_ID = uuid4()
LINE_ID = uuid4()


def canonical_rows(*, line_claim_id=CLAIM_ID, line_dispute_id=DISPUTE_ID, service_date=date(2026, 11, 10)):
    dispute = CanonicalDispute(
        dispute_id=DISPUTE_ID,
        organization_id=uuid4(),
        organization_type="PAYER",
        workflow_side="PAYER",
        source_system="canonical-fixture",
    )
    claim = CanonicalClaim(
        dispute_claim_id=CLAIM_ID,
        dispute_id=DISPUTE_ID,
        claim_number="000123",
        source_system="canonical-fixture",
    )
    line = CanonicalLine(
        line_item_id=LINE_ID,
        dispute_claim_id=line_claim_id,
        dispute_id=line_dispute_id,
        line_number=1,
        service_date=service_date,
        paid_amount=Decimal("125.00"),
        currency="USD",
        source_system="canonical-fixture",
    )
    return dispute, claim, line


def scope(*, line=True, cycle=None):
    return DeadlineEventScope(
        dispute_id=DISPUTE_ID,
        claim_id=CLAIM_ID,
        claim_number="000123",
        line_id=LINE_ID if line else None,
        negotiation_cycle_id=cycle,
    )


def negotiation(record_id, event_type, day, cycle="cycle-1", **changes):
    value = {
        "record_id": record_id,
        "scope": scope(cycle=cycle),
        "event_type": event_type,
        "event_date": day,
        "availability": "available",
        "source_system": "negotiation-system",
        "source_reference": f"negotiation/{record_id}",
        "evidence_references": [f"evidence/{record_id}"],
    }
    value.update(changes)
    return NegotiationEventRecord.model_validate(value)


def source_coverage(*, negotiation_status="available", payment_status="available", complete=True):
    return [
        EventSourceCoverage(
            source="negotiation", status=negotiation_status, complete=complete,
            covered_through=datetime(2026, 11, 24, tzinfo=timezone.utc) if complete else None,
            source_reference="negotiation/snapshot/1",
            evidence_references=["negotiation/snapshot-proof"],
        ),
        EventSourceCoverage(
            source="payment", status=payment_status, complete=complete,
            covered_through=datetime(2026, 11, 24, tzinfo=timezone.utc) if complete else None,
            source_reference="payment/snapshot/1",
            evidence_references=["payment/snapshot-proof"],
        ),
    ]


def prepare(*, events=(), payments=(), coverage=None, adjustments=(), selected_scope=None,
            line=None):
    dispute, claim, canonical_line = canonical_rows() if line is None else line
    return prepare_deadline_events(
        selected_scope or scope(),
        dispute=dispute,
        claim=claim,
        line=canonical_line,
        negotiation_events=events,
        payment_events=payments,
        source_coverage=source_coverage() if coverage is None else coverage,
        adjustments=adjustments,
        assessment_timestamp=datetime(2026, 11, 12, 12, tzinfo=timezone.utc),
        correlation_id="stage4-test",
    )


def assess_cycle(cycle, *, as_of="2026-11-12T12:00:00+00:00", adjustments="none"):
    request = cycle.request.model_copy(update={
        "assessment_timestamp": datetime.fromisoformat(as_of)
    })
    config = fixture_config(fixture_rule(
        rule_id="TEST-SERVICE-DEADLINE",
        basis=EventType.SERVICE_DATE,
        duration=3,
        adjustments=adjustments,
    ))
    return run_py08(request, config)


def milestone():
    return [DeadlineMilestone(
        milestone_id="negotiation-start",
        rule_id="TEST-SERVICE-DEADLINE",
        completion_event_type=EventType.OPEN_NEGOTIATION_START_DATE,
    )]


def test_canonical_line_and_explicit_initial_payment_mapping_only():
    dispute, claim, line = canonical_rows()
    extra_payment = PaymentEventRecord(
        record_id="later-payment",
        scope=scope(line=False),
        role="additional_payment",
        completion_status="confirmed",
        event_date=date(2026, 11, 11),
        source_system="payment-system",
        source_reference="payment/later",
        evidence_references=["payment-proof"],
    )
    result = prepare_deadline_events(
        scope(),
        dispute=dispute,
        claim=claim,
        line=line,
        payment_events=[extra_payment],
        source_coverage=source_coverage(),
        assessment_timestamp=datetime(2026, 11, 12, tzinfo=timezone.utc),
        correlation_id="mapping",
    )
    cycle = result.cycles[0]
    assert [(event.event_type, event.event_date) for event in cycle.events] == [
        (EventType.SERVICE_DATE, date(2026, 11, 10))
    ]
    assert all(event.event_type != EventType.INITIAL_PAYMENT_DATE for event in cycle.request.events)
    assert "payment_event_not_a_milestone" in {issue.code for issue in result.issues}

    initial = PaymentEventRecord(
        record_id="initial-payment",
        scope=scope(line=False),
        role="initial_payment",
        completion_status="confirmed",
        event_date=date(2026, 11, 11),
        source_system="payment-system",
        source_reference="payment/initial",
        evidence_references=["remittance/initial"],
    )
    explicit = prepare(payments=[initial])
    mapped = next(
        event for event in explicit.cycles[0].request.events
        if event.event_type == EventType.INITIAL_PAYMENT_DATE
    )
    assert mapped.event_date == date(2026, 11, 11)
    assert mapped.evidence_references == ["remittance/initial"]


def test_invalid_canonical_ownership_fails_closed():
    rows = canonical_rows(line_claim_id=uuid4())
    result = prepare(line=rows)
    assert result.status == "CONFLICT"
    assert "canonical_scope_mismatch" in {issue.code for issue in result.issues}
    assert result.cycles[0].status == "CONFLICT"


def test_selected_but_unavailable_line_is_not_reported_ready():
    dispute, claim, _ = canonical_rows()
    result = prepare(line=(dispute, claim, None))
    assert result.status == "UNKNOWN"
    assert result.cycles[0].status == "UNKNOWN"


def test_rejected_out_of_scope_records_block_the_preparation_result():
    invalid_scope = scope(cycle="foreign-cycle").model_copy(update={"claim_id": uuid4()})
    record = negotiation(
        "foreign", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 12),
        "foreign-cycle",
    ).model_copy(update={"scope": invalid_scope})
    result = prepare(events=[record])
    assert result.status == "CONFLICT"
    assert all(cycle.status == "CONFLICT" for cycle in result.cycles)


def test_malformed_source_record_downgrades_complete_coverage():
    result = prepare(events=[{
        "record_id": "malformed",
        "scope": scope(cycle="cycle-1").model_dump(mode="json"),
        "event_type": "not-a-deadline-event",
        "event_date": "2026-11-12",
        "source_system": "negotiation-system",
        "source_reference": "negotiation/malformed",
        "evidence_references": ["evidence/malformed"],
    }])
    assert result.status == "UNKNOWN"
    assert result.cycles[0].status == "UNKNOWN"
    assert "negotiation_record_invalid" in {issue.code for issue in result.issues}


def test_malformed_adjustment_blocks_lifecycle_conclusion():
    prepared = prepare(adjustments=[{
        "scope": scope().model_dump(mode="json"),
        "adjustment": {
            "record_id": "incomplete-adjustment",
            "kind": "extension",
            "approval_status": "approved",
            "source_reference": "adjustment/incomplete",
        },
    }])
    response = assess_cycle(prepared.cycles[0])
    result = evaluate_deadline_lifecycle(prepared.cycles[0], response, milestone()).results[0]
    assert prepared.status == "UNKNOWN"
    assert result.status == DeadlineLifecycleStatus.UNKNOWN
    assert "adjustment_evidence_invalid" in result.reason_codes


def test_repeated_source_identity_merges_evidence_and_conflicting_reuse_is_not_selected():
    first = negotiation("same", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 11))
    duplicate = first.model_copy(update={
        "source_reference": "negotiation/alternate",
        "evidence_references": ["evidence/alternate"],
    })
    result = prepare(events=[first, duplicate])
    event = next(item for item in result.cycles[0].events
                 if item.event_type == EventType.OPEN_NEGOTIATION_START_DATE)
    assert event.availability == EventAvailability.AVAILABLE
    assert event.evidence_references == ["evidence/alternate", "evidence/same"]
    assert len(event.source_references) == 2

    inconsistent = first.model_copy(update={"event_date": date(2026, 11, 12)})
    conflict = prepare(events=[first, inconsistent])
    event = next(item for item in conflict.cycles[0].events
                 if item.event_type == EventType.OPEN_NEGOTIATION_START_DATE)
    assert conflict.status == "CONFLICT"
    assert event.availability == EventAvailability.CONFLICT
    assert event.event_date is None


def test_different_records_conflicting_on_same_milestone_are_not_collapsed():
    result = prepare(events=[
        negotiation("start-a", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 11)),
        negotiation("start-b", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 12)),
    ])
    assert result.status == "CONFLICT"
    assert "conflicting_event_values" in {issue.code for issue in result.cycles[0].issues}
    assert len([item for item in result.cycles[0].request.events
                if item.event_type == EventType.OPEN_NEGOTIATION_START_DATE]) == 2


def test_out_of_order_events_conflict_and_multiple_cycles_are_never_combined():
    bad = prepare(events=[
        negotiation("start", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 12)),
        negotiation("end", EventType.OPEN_NEGOTIATION_END_DATE, date(2026, 11, 11)),
    ])
    assert bad.cycles[0].status == "CONFLICT"
    assert "event_chronology_conflict" in {issue.code for issue in bad.cycles[0].issues}

    cycles = prepare(events=[
        negotiation("start-a", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 11), "cycle-a"),
        negotiation("end-a", EventType.OPEN_NEGOTIATION_END_DATE, date(2026, 11, 12), "cycle-a"),
        negotiation("start-b", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 15), "cycle-b"),
        negotiation("end-b", EventType.OPEN_NEGOTIATION_END_DATE, date(2026, 11, 16), "cycle-b"),
    ])
    assert [cycle.negotiation_cycle_id for cycle in cycles.cycles] == ["cycle-a", "cycle-b"]
    assert [
        [event.event_date for event in cycle.request.events
         if event.event_type == EventType.OPEN_NEGOTIATION_START_DATE]
        for cycle in cycles.cycles
    ] == [[date(2026, 11, 11)], [date(2026, 11, 15)]]
    assert all(cycle.status == "READY" for cycle in cycles.cycles)


def test_timestamp_normalization_preserves_source_timezone_and_source_identity():
    timestamp = datetime.fromisoformat("2026-11-10T07:30:00+00:00")
    event = negotiation(
        "zoned",
        EventType.OPEN_NEGOTIATION_START_DATE,
        date(2026, 11, 9),
        event_timestamp=timestamp,
        timezone_name="America/Los_Angeles",
    )
    result = prepare(events=[event])
    prepared = next(item for item in result.cycles[0].events
                    if item.event_type == EventType.OPEN_NEGOTIATION_START_DATE)
    assert prepared.event_timestamp == timestamp
    assert prepared.normalized_timestamp.isoformat() == "2026-11-10T07:30:00+00:00"
    assert prepared.original_timezone == "America/Los_Angeles"
    assert prepared.source_references == ["negotiation/zoned"]
    assert prepared.evidence_references == ["evidence/zoned"]


def test_lifecycle_requires_actual_completion_and_distinguishes_pending_missed_and_unknown():
    actual = prepare(events=[
        negotiation("completed", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 12))
    ])
    response = assess_cycle(actual.cycles[0])
    result = evaluate_deadline_lifecycle(actual.cycles[0], response, milestone()).results[0]
    assert response.deadline_results[0].calculated_due_date == date(2026, 11, 13)
    assert response.deadline_results[0].status == DeadlineStatus.ON_TRACK
    assert result.status == DeadlineLifecycleStatus.MET
    assert result.completed_date == date(2026, 11, 12)

    no_completion = prepare()
    pending = evaluate_deadline_lifecycle(
        no_completion.cycles[0], assess_cycle(no_completion.cycles[0]), milestone()
    ).results[0]
    missed = evaluate_deadline_lifecycle(
        no_completion.cycles[0],
        assess_cycle(no_completion.cycles[0], as_of="2026-11-14T12:00:00+00:00"),
        milestone(),
    ).results[0]
    assert pending.status == DeadlineLifecycleStatus.PENDING
    assert missed.status == DeadlineLifecycleStatus.MISSED
    assert missed.completed_date is None

    unavailable = prepare(coverage=[])
    unknown = evaluate_deadline_lifecycle(
        unavailable.cycles[0], assess_cycle(unavailable.cycles[0]), milestone()
    ).results[0]
    assert unknown.status == DeadlineLifecycleStatus.UNKNOWN


def test_stale_complete_source_cannot_prove_pending_or_missed():
    stale_coverage = [
        EventSourceCoverage(
            source="negotiation",
            status="available",
            complete=True,
            covered_through=datetime(2026, 11, 11, tzinfo=timezone.utc),
            source_reference="negotiation/snapshot/old",
            evidence_references=["negotiation/snapshot-proof-old"],
        ),
        EventSourceCoverage(
            source="payment",
            status="available",
            complete=True,
            covered_through=datetime(2026, 11, 11, tzinfo=timezone.utc),
            source_reference="payment/snapshot/old",
            evidence_references=["payment/snapshot-proof-old"],
        ),
    ]
    prepared = prepare(coverage=stale_coverage)
    response = assess_cycle(prepared.cycles[0], as_of="2026-11-14T12:00:00+00:00")
    result = evaluate_deadline_lifecycle(prepared.cycles[0], response, milestone()).results[0]
    assert result.status == DeadlineLifecycleStatus.UNKNOWN
    assert "completion_source_stale" in result.reason_codes


def test_missing_event_evidence_cannot_be_misreported_as_missed():
    unproven = negotiation(
        "unproven",
        EventType.OPEN_NEGOTIATION_START_DATE,
        date(2026, 11, 12),
        evidence_references=[],
    )
    prepared = prepare(events=[unproven])
    response = assess_cycle(prepared.cycles[0], as_of="2026-11-14T12:00:00+00:00")
    result = evaluate_deadline_lifecycle(prepared.cycles[0], response, milestone()).results[0]
    assert result.status == DeadlineLifecycleStatus.UNKNOWN
    assert "completion_evidence_insufficient" in result.reason_codes


def test_late_completion_and_adjustment_provenance_remain_separate_from_due_status():
    extension = ExtensionPauseRecord(
        record_id="extension-1",
        kind=AdjustmentKind.EXTENSION,
        approval_status=AdjustmentApprovalStatus.APPROVED,
        source_reference="approval/extension-1",
        duration_days=2,
        evidence_references=["extension-proof"],
    )
    late = prepare(
        events=[negotiation("late", EventType.OPEN_NEGOTIATION_START_DATE, date(2026, 11, 16))],
        adjustments=[ScopedDeadlineAdjustment(scope=scope(), adjustment=extension)],
    )
    response = assess_cycle(
        late.cycles[0], as_of="2026-11-17T12:00:00+00:00",
        adjustments="add_approved_days",
    )
    assert response.deadline_results[0].calculated_due_date == date(2026, 11, 15)
    result = evaluate_deadline_lifecycle(late.cycles[0], response, milestone()).results[0]
    assert result.status == DeadlineLifecycleStatus.MISSED
    assert result.adjustments[0].record_id == "extension-1"
    assert result.adjustments[0].evidence_references == ["extension-proof"]
    assert result.governing_timezone is None


def test_governed_lifecycle_preserves_selected_rule_timezone_and_calendar_version():
    env = governance_environment(mode="business_days")
    payload, bundle, calendar, context = env
    dispute_id = uuid4()
    claim_id = uuid4()
    line_id = uuid4()
    dispute = CanonicalDispute(
        dispute_id=dispute_id,
        organization_id=uuid4(),
        organization_type="PAYER",
        workflow_side="PAYER",
        source_system="canonical-fixture",
    )
    claim = CanonicalClaim(
        dispute_claim_id=claim_id,
        dispute_id=dispute_id,
        claim_number="governed-claim",
        source_system="canonical-fixture",
    )
    line = CanonicalLine(
        line_item_id=line_id,
        dispute_claim_id=claim_id,
        dispute_id=dispute_id,
        line_number=1,
        service_date=date(2026, 11, 10),
        source_system="canonical-fixture",
    )
    selected_scope = DeadlineEventScope(
        dispute_id=dispute_id, claim_id=claim_id, claim_number="governed-claim",
        line_id=line_id,
    )
    event = NegotiationEventRecord(
        record_id="governed-completion",
        scope=selected_scope.model_copy(update={"negotiation_cycle_id": "cycle-governed"}),
        event_type=EventType.OPEN_NEGOTIATION_START_DATE,
        event_date=date(2026, 11, 9),
        source_system="negotiation-system",
        source_reference="negotiation/governed",
        evidence_references=["evidence/governed"],
    )
    preparation = prepare_deadline_events(
        selected_scope,
        dispute=dispute,
        claim=claim,
        line=line,
        negotiation_events=[event],
        source_coverage=source_coverage(),
        assessment_timestamp=datetime(2026, 11, 10, 12, tzinfo=timezone.utc),
        correlation_id=payload["correlation_id"],
    )
    cycle = preparation.cycles[0]
    request = cycle.request.model_copy(update={
        "jurisdiction_context": {"state": "CA"},
        "plan_context": {"market": "synthetic-plan"},
    })
    governed = governance_service.run_governed_py08(
        request,
        context=context,
        registry=DeadlineRuleRegistry(bundles=(bundle,)),
        calendars=CalendarRegistry(calendars=(calendar,)),
    )
    result = evaluate_deadline_lifecycle(cycle, governed, milestone()).results[0]
    assert governed.audit.selection_status == "SELECTED"
    assert result.ruleset_version == "synthetic-deadlines@v1"
    assert result.governing_timezone == "America/Los_Angeles"
    assert [(item.calendar_id, item.version) for item in result.calendar_versions] == [
        ("synthetic-calendar", "v1")
    ]


@pytest.mark.parametrize("role,status,expected", [
    ("initial_payment", "pending", EventAvailability.MISSING),
    ("initial_payment", "reversed", EventAvailability.MISSING),
    ("denial", "confirmed", EventAvailability.AVAILABLE),
])
def test_payment_completion_is_explicit(role, status, expected):
    payment = PaymentEventRecord(
        record_id=f"{role}-{status}",
        scope=scope(line=False),
        role=role,
        completion_status=status,
        event_date=date(2026, 11, 11),
        source_system="payment-system",
        source_reference=f"payment/{role}/{status}",
        evidence_references=["payment-proof"],
    )
    result = prepare(payments=[payment])
    event_type = {
        "initial_payment": EventType.INITIAL_PAYMENT_DATE,
        "denial": EventType.CLAIM_DENIAL_DATE,
    }[role]
    mapped = next(event for event in result.cycles[0].request.events if event.event_type == event_type)
    assert mapped.availability == expected


def test_unknown_payment_status_cannot_establish_missed_completion():
    payment = PaymentEventRecord(
        record_id="initial-payment-unknown",
        scope=scope(line=False),
        role="initial_payment",
        completion_status="unknown",
        event_date=date(2026, 11, 11),
        source_system="payment-system",
        source_reference="payment/initial/unknown",
        evidence_references=["payment-proof"],
    )
    prepared = prepare(payments=[payment])
    response = assess_cycle(prepared.cycles[0], as_of="2026-11-14T12:00:00+00:00")
    payment_milestone = [DeadlineMilestone(
        milestone_id="initial-payment",
        rule_id="TEST-SERVICE-DEADLINE",
        completion_event_type=EventType.INITIAL_PAYMENT_DATE,
    )]
    result = evaluate_deadline_lifecycle(
        prepared.cycles[0], response, payment_milestone
    ).results[0]
    assert result.status == DeadlineLifecycleStatus.UNKNOWN


def test_complete_source_coverage_requires_evidenced_as_of_time():
    with pytest.raises(ValidationError):
        EventSourceCoverage(
            source="negotiation",
            status="available",
            complete=True,
            source_reference="negotiation/snapshot/1",
            evidence_references=["snapshot-proof"],
        )
