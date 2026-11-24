"""Storage for tenant-scoped, replayable A06 evaluations."""

import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.deadline_assessment import DeadlineAssessment, DeadlineEvent
from .schemas import A06DeadlineOutput, A06DeadlineRequest, SavedDeadlineAssessment, ReviewedDeadlineFact


def save_assessment(db: Session, request: A06DeadlineRequest, result: A06DeadlineOutput, actor: UUID) -> SavedDeadlineAssessment:
    inputs = request.model_dump(mode="json")
    inputs["as_of_date"] = result.as_of_date.isoformat()
    inputs.pop("gateway_regulatory_context", None)
    inputs.pop("regulatory_rule_version", None)
    inputs["applied_milestones"] = [
        {key: milestone.model_dump(mode="json")[key] for key in (
            "stage", "trigger_date", "applied_rule", "regulatory_announcement", "trigger_evidence", "calculation_trace",
        )}
        for milestone in result.milestones if milestone.applied_rule is not None
    ]
    inputs["batching_timing_window"] = result.batching_timing_window.model_dump(mode="json") if result.batching_timing_window else None
    inputs["calculation_version"] = "a06-2026-11-20.1"
    input_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    encoded_result = result.model_dump(mode="json")
    with db.begin_nested():
        db.execute(insert(DeadlineAssessment).values(
            assessment_id=uuid4(), canonical_claim_id=request.claim_id,
            recorded_by=actor, input_hash=input_hash, inputs=inputs, result=encoded_result,
        ).on_conflict_do_nothing(constraint="uq_a06_assessment_input"))
        row = db.execute(select(
            DeadlineAssessment.assessment_id, DeadlineAssessment.result, DeadlineAssessment.created_at,
        ).where(
            DeadlineAssessment.canonical_claim_id == request.claim_id,
            DeadlineAssessment.input_hash == input_hash,
        )).one()
        saved = SavedDeadlineAssessment(
            assessment_id=row.assessment_id, created_at=row.created_at, result=row.result,
        )
    db.commit()
    return saved



EVENT_INPUT_FIELDS = {
    "OPEN_NEGOTIATION_NOTICE_SENT": "open_negotiation_notice_date",
    "OPEN_NEGOTIATION_GATEWAY_SUBMITTED": "open_negotiation_gateway_submission_date",
    "OPEN_NEGOTIATION_CLOSED": "open_negotiation_end_date",
    "FIRST_SERVICE_FURNISHED": "first_service_date",
    "IDR_INITIATION_SUBMITTED": "idr_initiation_date",
    "IDR_ENTITY_SELECTED": "idr_entity_selection_date",
    "DEFAULT_ENTITY_ASSIGNED": "idr_entity_selection_date",
    "OFFER_SUBMITTED": "offer_submitted_date",
    "PAYMENT_DETERMINATION_ISSUED": "payment_determination_date",
    "PAYMENT_COMPLETED": "payment_date",
    "DISPUTE_WITHDRAWN": "dispute_withdrawn_date",
    "DISPUTE_SETTLED": "agreement_reached_date",
}
RECEIPT_TYPES = {"INITIAL_PAYMENT_RECEIVED", "DENIAL_NOTICE_RECEIVED"}


def resolve_workflow_events(db: Session, claim_id: UUID, dispute_id: UUID | None) -> dict:
    scopes = ["claim"] + ([str(dispute_id)] if dispute_id else [])
    rows = list(db.scalars(select(DeadlineEvent).where(
        DeadlineEvent.canonical_claim_id == claim_id, DeadlineEvent.scope_key.in_(scopes),
    )))
    receipts = [row for row in rows if row.event_type in RECEIPT_TYPES]
    if len(receipts) != 1:
        return {}
    receipt = receipts[0]
    fields = {"remittance_date": receipt}
    for row in rows:
        if row.event_type in EVENT_INPUT_FIELDS:
            field = EVENT_INPUT_FIELDS[row.event_type]
            if field in fields:
                return {}
            fields[field] = row
    prior_events = {}
    for row in rows:
        if row.event_type.startswith("PRIOR_"):
            prior_events.setdefault(row.prior_dispute_key, {})[row.event_type] = row
    prior_disputes = []
    incomplete_prior = False
    for prior_key, events in sorted(prior_events.items()):
        det = events.get("PRIOR_PAYMENT_DETERMINATION_ISSUED")
        start = events.get("PRIOR_OPEN_NEGOTIATION_STARTED")
        if not det or not det.prior_dispute_facts or (start and start.prior_dispute_facts != det.prior_dispute_facts):
            incomplete_prior = True
            continue
        fields[f"prior_determination_date:{prior_key}"] = det
        if start:
            fields[f"prior_open_negotiation_start_date:{prior_key}"] = start
        prior_disputes.append({
            **det.prior_dispute_facts,
            "prior_determination_date": det.event_date.isoformat(),
            "prior_open_negotiation_start_date": start.event_date.isoformat() if start else None,
        })
    relief = next((row for row in rows if row.event_type == "OFFICIAL_RELIEF_GRANTED"), None)
    if relief and relief.relief_facts:
        fields["official_relief"] = relief
    evidence = {
        field: ReviewedDeadlineFact(
            event_id=row.event_id, event_date=row.event_date, document_id=row.document_id,
            document_version=row.document_version, document_sha256=row.document_sha256,
            reviewer_id=row.recorded_by, source_reference=row.source_reference, scope_key=row.scope_key,
        ).model_dump(mode="json")
        for field, row in fields.items()
    }
    return {
        "verified_payment_receipt_date": receipt.event_date.isoformat(),
        "payment_receipt_evidence_ref": str(receipt.event_id),
        "verified_deadline_events": {
            field: row.event_date.isoformat() for field, row in fields.items() if field in EVENT_INPUT_FIELDS.values()
        },
        "deadline_event_ids": {(f"{row.event_type}:{row.prior_dispute_key}" if row.event_type.startswith("PRIOR_") else row.event_type): str(row.event_id)
            for row in rows},
        "deadline_reviewed_facts": evidence,
        "deadline_prior_disputes": prior_disputes,
        "deadline_prior_dispute_incomplete": incomplete_prior,
        "deadline_approved_relief": relief.relief_facts if relief else None,
    }
