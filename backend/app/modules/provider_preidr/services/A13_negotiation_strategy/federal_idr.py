"""Read-only checks against persisted A05 and A06 inputs."""

from datetime import date
from typing import Protocol, TypedDict
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from .service import NegotiationStrategyBlocked


class FilingWindow(TypedDict):
    eligibility_rule_version: str
    deadline_rule_version: str
    filing_window_start: date
    filing_window_end: date
    checked_on: date


class FilingWindowReference(Protocol):
    @property
    def dispute_id(self) -> UUID | None: ...

    @property
    def eligibility_determination_id(self) -> UUID: ...

    @property
    def deadline_assessment_id(self) -> UUID: ...


class _Milestone(BaseModel):
    stage: str
    is_projected: bool
    is_expired: bool
    window_start_date: date | None = None
    due_date: date
    trigger_evidence: dict | None = None
    applied_rule: dict | None = None


class _DeadlineResult(BaseModel):
    claim_id: UUID
    organization_id: UUID
    as_of_date: date
    statutory_regime: str
    dispute_type: str
    assessment_status: str
    regulatory_rule_version: str
    receipt_evidence_ref: UUID
    cooling_off_assessment: dict
    milestones: list[_Milestone]


def verify_federal_idr_window(
    db: Session, *, request: FilingWindowReference, organization_id: UUID, claim_id: UUID,
) -> FilingWindow:
    params = {
        "claim": claim_id, "org": organization_id, "dispute": request.dispute_id,
        "eligibility": request.eligibility_determination_id, "deadline": request.deadline_assessment_id,
    }
    dispute_intake_clause = "intake.linked_dispute_id = :dispute" if request.dispute_id is not None else "intake.linked_dispute_id IS NULL"
    dispute_deadline_clause = "d.inputs->>'dispute_id' = CAST(:dispute AS text)" if request.dispute_id is not None else "d.inputs->>'dispute_id' IS NULL"
    dispute_newer_clause = "newer.inputs->>'dispute_id' = d.inputs->>'dispute_id'" if request.dispute_id is not None else "newer.inputs->>'dispute_id' IS NULL"
    scope_clause = "event.scope_key IN ('claim', CAST(:dispute AS text))" if request.dispute_id is not None else "event.scope_key = 'claim'"
    eligibility = db.execute(text(f"""
        SELECT e.rule_version
        FROM public.idr_eligibility_determinations AS e
        JOIN public.canonical_claim AS cc ON cc.canonical_claim_id = e.claim_id
        JOIN public.claim_intake AS intake ON intake.intake_id = cc.intake_id
        WHERE e.determination_id = :eligibility
          AND e.claim_id = :claim AND e.provider_organization_id = :org
          AND cc.provider_organization_id = :org AND {dispute_intake_clause}
          AND e.claim_version = cc.registration_version
          AND e.is_eligible AND e.status = 'ELIGIBLE' AND e.statutory_regime = 'FEDERAL_NSA'
          AND e.missing_evidence_required = '[]'::jsonb
          AND NOT EXISTS (
              SELECT 1 FROM public.idr_eligibility_determinations AS newer
              WHERE newer.claim_id = e.claim_id AND newer.provider_organization_id = e.provider_organization_id
                AND newer.determination_id <> e.determination_id AND newer.created_at >= e.created_at
          )
    """), params).scalar_one_or_none()
    if not eligibility:
        raise NegotiationStrategyBlocked("A current, eligible Federal A05 determination for this claim and dispute is required.")

    row = db.execute(text(f"""
        SELECT d.result, d.inputs, CAST(CURRENT_TIMESTAMP AT TIME ZONE 'America/New_York' AS date) AS checked_on
        FROM public.a06_deadline_assessment AS d
        JOIN public.canonical_claim AS cc ON cc.canonical_claim_id = d.canonical_claim_id
        WHERE d.assessment_id = :deadline AND d.canonical_claim_id = :claim
          AND cc.provider_organization_id = :org
          AND {dispute_deadline_clause}
          AND NOT EXISTS (
              SELECT 1 FROM public.a06_deadline_assessment AS newer
              WHERE newer.canonical_claim_id = d.canonical_claim_id
                AND {dispute_newer_clause}
                AND newer.assessment_id <> d.assessment_id AND newer.created_at >= d.created_at
          )
          AND NOT EXISTS (
              SELECT 1 FROM public.a06_deadline_event AS event
              WHERE event.canonical_claim_id = d.canonical_claim_id
                AND {scope_clause}
                AND (event.created_at > d.created_at OR event.event_type IN (
                    'IDR_INITIATION_SUBMITTED', 'PAYMENT_DETERMINATION_ISSUED',
                    'PAYMENT_COMPLETED', 'DISPUTE_WITHDRAWN', 'DISPUTE_SETTLED'
                ))
          )
    """), params).one_or_none()
    if row is None:
        raise NegotiationStrategyBlocked("A current A06 assessment for this dispute is required.")
    try:
        deadline = _DeadlineResult.model_validate(row.result)
    except ValidationError as exc:
        raise NegotiationStrategyBlocked("The stored A06 assessment is incomplete.") from exc
    if (
        deadline.claim_id != claim_id or deadline.organization_id != organization_id
        or deadline.as_of_date != row.checked_on or deadline.assessment_status != "CALCULATED"
        or deadline.statutory_regime != "FEDERAL_NSA" or deadline.dispute_type != "SINGLE"
        or deadline.cooling_off_assessment.get("status") != "NOT_APPLICABLE"
        or any(row.inputs.get(key) for key in (
            "idr_initiation_date", "agreement_reached_date", "payment_determination_date", "dispute_withdrawn_date",
        ))
    ):
        raise NegotiationStrategyBlocked("A06 has not verified an open, unfiled single-claim Federal IDR window for today.")
    milestones = [item for item in deadline.milestones if item.stage == "IDR_INITIATION"]
    if len(milestones) != 1:
        raise NegotiationStrategyBlocked("A06 must provide one Federal IDR initiation milestone.")
    milestone = milestones[0]
    if (
        milestone.is_projected or milestone.is_expired or milestone.window_start_date is None
        or not milestone.window_start_date <= row.checked_on <= milestone.due_date
        or not milestone.applied_rule or milestone.applied_rule.get("verification_status") != "VERIFIED"
    ):
        raise NegotiationStrategyBlocked("The verified A06 filing window is unavailable or outside today's date.")
    try:
        trigger_event = UUID(str((milestone.trigger_evidence or {}).get("event_id")))
    except ValueError as exc:
        raise NegotiationStrategyBlocked("A06 filing trigger must link to reviewed evidence.") from exc

    evidence = db.execute(text("""
        SELECT event.event_id, event.event_type
        FROM public.a06_deadline_event AS event
        JOIN public.document AS doc ON doc.document_id = event.document_id
        JOIN public.document_version AS version ON version.document_id = doc.document_id
            AND version.version_number = event.document_version
        WHERE event.canonical_claim_id = :claim AND event.scope_key IN ('claim', CAST(:dispute AS text))
          AND event.event_id IN (:receipt, :trigger)
          AND doc.organization_id = :org
          AND lower(doc.content_sha256) = lower(event.document_sha256)
          AND lower(version.content_sha256) = lower(event.document_sha256)
    """), params | {"receipt": deadline.receipt_evidence_ref, "trigger": trigger_event})
    types = {event.event_id: event.event_type for event in evidence}
    if (
        types.get(deadline.receipt_evidence_ref) not in {"INITIAL_PAYMENT_RECEIVED", "DENIAL_NOTICE_RECEIVED"}
        or types.get(trigger_event) not in {
            "OPEN_NEGOTIATION_NOTICE_SENT", "OPEN_NEGOTIATION_GATEWAY_SUBMITTED", "OPEN_NEGOTIATION_CLOSED",
        }
    ):
        raise NegotiationStrategyBlocked("The A06 receipt or filing trigger evidence is unavailable or has changed.")
    return {
        "eligibility_rule_version": eligibility,
        "deadline_rule_version": deadline.regulatory_rule_version,
        "filing_window_start": milestone.window_start_date,
        "filing_window_end": milestone.due_date,
        "checked_on": row.checked_on,
    }
