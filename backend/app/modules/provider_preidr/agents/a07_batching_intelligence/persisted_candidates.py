"""Resolve A07 inputs only from the provider's persisted records."""

import hashlib
import json
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import (
    resolve_workflow_events,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import A06DeadlineOutput
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake, ClaimIntakeLine
from backend.app.modules.provider_preidr.models.deadline_assessment import DeadlineAssessment, DeadlineEvent
from backend.app.modules.provider_preidr.models.idr_eligibility_determination import IdrEligibilityDeterminationRecord
from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaimLine

from .schemas import (
    BatchCandidateClaim,
    BatchCandidateClaimLine,
    BatchCandidateEvidence,
    BatchMemberLine,
    PersistedCandidateSelection,
)


_CODE_SYSTEM_ALIASES = {
    "cpt": "CPT",
    "http://www.ama-assn.org/go/cpt": "CPT",
    "https://www.ama-assn.org/go/cpt": "CPT",
    "hcpcs": "HCPCS",
    "http://www.cms.gov/medicare/coding/hcpcsreleasecodesets": "HCPCS",
    "https://www.cms.gov/medicare/coding/hcpcsreleasecodesets": "HCPCS",
}


def _normalize_code_system(value: str | None) -> str:
    """Normalize intake short names and FHIR code-system URIs for comparison."""
    key = (value or "").strip().lower()
    return _CODE_SYSTEM_ALIASES.get(key, key.upper())


class CandidateUnresolved(ValueError):
    """An authorized candidate lacks usable evidence."""


def current_evaluation_date() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def load_owned_claim(
    db: Session, organization_id: UUID, claim_id: UUID,
) -> CanonicalClaim | None:
    return db.scalar(select(CanonicalClaim).where(
        CanonicalClaim.provider_organization_id == organization_id,
        CanonicalClaim.canonical_claim_id == claim_id,
    ))


def _focal_plan_id(db: Session, claim: CanonicalClaim, *, patient: str, payer: str, service_dates: list[date]) -> str | None:
    insurance = claim.normalized_claim.get("insurance") or []
    focal = [item for item in insurance if item.get("focal") is True]
    if len(focal) != 1:
        return None
    reference = (focal[0].get("coverage") or {}).get("reference") or ""
    parts = reference.split("/")
    if len(parts) != 2 or parts[0] != "Coverage" or not parts[1]:
        return None
    rows = db.execute(text("""
        SELECT raw_source FROM public.patient_coverage
        WHERE CAST(patient_id AS text) = :patient AND CAST(payer_organization_id AS text) = :payer
          AND source_system = :source AND external_coverage_id = :coverage
          AND (coverage_start_date IS NULL OR coverage_start_date <= :first_service)
          AND (coverage_end_date IS NULL OR coverage_end_date >= :last_service)
    """), {
        "patient": patient, "payer": payer, "source": claim.source_system, "coverage": parts[1],
        "first_service": min(service_dates), "last_service": max(service_dates),
    }).scalars().all()
    if len(rows) != 1:
        return None
    coverage = rows[0]
    if (not isinstance(coverage, dict) or coverage.get("resourceType") != "Coverage"
        or coverage.get("id") != parts[1] or coverage.get("status") != "active"):
        return None
    classes = coverage.get("class")
    if not isinstance(classes, list):
        return None
    plan_codes = {
        item["value"].strip()
        for item in classes
        if isinstance(item, dict) and isinstance(item.get("value"), str) and item["value"].strip()
        and isinstance(item.get("type"), dict) and isinstance(item["type"].get("coding"), list)
        and any(isinstance(coding, dict) and coding.get("system") == "http://terminology.hl7.org/CodeSystem/coverage-class"
                and coding.get("code") == "plan" for coding in item["type"]["coding"])
    }
    if len(plan_codes) != 1:
        return None
    return json.dumps([claim.source_system, plan_codes.pop()], separators=(",", ":"))


def _deadline_context(db, claim, deadline, eligibility, as_of):
    try:
        result = A06DeadlineOutput.model_validate(deadline.result)
    except ValidationError as exc:
        raise CandidateUnresolved("The saved A06 result is incomplete.") from exc
    if (
        result.claim_id != claim.canonical_claim_id
        or result.organization_id != claim.provider_organization_id
        or deadline.inputs.get("claim_id") != str(claim.canonical_claim_id)
        or deadline.inputs.get("organization_id") != str(claim.provider_organization_id)
        or result.statutory_regime != eligibility.statutory_regime
    ):
        raise CandidateUnresolved("The saved A06 result does not match the claim, provider or A05 pathway.")
    if result.as_of_date != as_of or deadline.created_at < claim.registered_at:
        raise CandidateUnresolved("A06 is stale. Save a current deadline assessment.")
    assessed_state = (eligibility.evaluated_facts.get("state_of_service") or "").upper()
    if assessed_state and assessed_state != (result.state_of_service or "").upper():
        raise CandidateUnresolved("A05 and A06 do not agree on the service jurisdiction.")
    if (
        deadline.inputs.get("as_of_date") != result.as_of_date.isoformat()
        or deadline.inputs.get("dispute_type") != result.dispute_type.value
    ):
        raise CandidateUnresolved("A06 evaluation metadata differs from the saved inputs.")
    if result.assessment_status != "CALCULATED" or result.unresolved_reason:
        raise CandidateUnresolved("A06 has unresolved deadline evidence.")

    try:
        scope = deadline.inputs.get("dispute_id")
        dispute_id = UUID(scope) if scope else None
    except (ValueError, TypeError) as exc:
        raise CandidateUnresolved("The saved A06 dispute scope is invalid.") from exc
    intake = db.get(ClaimIntake, claim.intake_id)
    if (
        intake is None
        or intake.provider_organization_id != claim.provider_organization_id
        or dispute_id != intake.linked_dispute_id
    ):
        raise CandidateUnresolved("A06 does not match the canonical claim's current dispute scope.")
    if dispute_id and not db.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM public.dispute_party
            WHERE dispute_id = :dispute_id AND organization_id = :organization_id
              AND is_active IS TRUE
        )
    """), {"dispute_id": dispute_id, "organization_id": claim.provider_organization_id}):
        raise CandidateUnresolved("The provider is no longer an active party in the A06 dispute scope.")

    scopes = ["claim", str(dispute_id)] if dispute_id else ["claim"]
    if db.scalar(select(DeadlineEvent.event_id).where(
        DeadlineEvent.canonical_claim_id == claim.canonical_claim_id,
        DeadlineEvent.scope_key.in_(scopes),
        DeadlineEvent.created_at > deadline.created_at,
    ).limit(1)):
        raise CandidateUnresolved("Reviewed events changed after A06 was saved.")

    context = resolve_workflow_events(db, claim.canonical_claim_id, dispute_id)
    facts = context.get("deadline_reviewed_facts", {})
    receipt = facts.get("remittance_date", {})
    if not receipt or result.receipt_evidence_ref != str(receipt.get("event_id")) or (
        result.trigger_date.isoformat() != str(receipt.get("event_date"))
    ):
        raise CandidateUnresolved("A06 is missing the current reviewed receipt event.")
    if context.get("deadline_prior_dispute_incomplete"):
        raise CandidateUnresolved("Reviewed prior dispute evidence is incomplete.")

    for fact in facts.values():
        current = db.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM public.document AS document
                JOIN public.document_version AS version ON version.document_id = document.document_id
                WHERE document.document_id = :document_id AND document.organization_id = :organization_id
                  AND CAST(document.dispute_id AS text) IS NOT DISTINCT FROM :dispute_id
                  AND version.metadata->>'claim_id' = :claim_id
                  AND version.version_number = :version
                  AND version.content_sha256 = :checksum
                  AND document.content_sha256 = :checksum
                  AND NOT EXISTS (
                      SELECT 1 FROM public.document_version AS newer
                      WHERE newer.document_id = document.document_id AND newer.version_number > version.version_number
                  )
            )
        """), {
            "document_id": fact["document_id"], "organization_id": claim.provider_organization_id,
            "dispute_id": None if fact["scope_key"] == "claim" else fact["scope_key"],
            "claim_id": str(claim.canonical_claim_id), "version": fact["document_version"],
            "checksum": fact["document_sha256"],
        }).scalar_one()
        if not current:
            raise CandidateUnresolved("A reviewed A06 source document changed. Review the current document version.")

    periods = [
        item for item in result.milestones
        if item.stage.value == "OPEN_NEGOTIATION_PERIOD"
        and not item.is_projected and item.applied_rule
        and item.applied_rule.verification_status == "VERIFIED" and item.trigger_evidence
    ]
    starts = [facts[field] for field in (
        "open_negotiation_gateway_submission_date", "open_negotiation_notice_date",
    ) if field in facts]
    if len(periods) != 1 or len(starts) != 1:
        raise CandidateUnresolved("A06 requires one reviewed negotiation commencement and a calculated period.")
    period = periods[0]
    start = starts[0]
    if str(period.trigger_evidence.event_id) != str(start["event_id"]) or (
        period.trigger_date.isoformat() != str(start["event_date"])
    ):
        raise CandidateUnresolved("A06 negotiation timing does not match the reviewed commencement.")
    reviewed_close = facts.get("open_negotiation_end_date")
    if reviewed_close and deadline.inputs.get("open_negotiation_end_date") != reviewed_close["event_date"]:
        raise CandidateUnresolved("A06 negotiation close does not match the reviewed event.")
    finish = date.fromisoformat(str(reviewed_close["event_date"])) if reviewed_close else period.due_date
    if finish < period.trigger_date:
        raise CandidateUnresolved("A06 negotiation close precedes the reviewed commencement.")
    if result.cooling_off_assessment.status.value == "UNRESOLVED":
        raise CandidateUnresolved("A06 cooling-off evidence is unresolved.")
    if result.cooling_off_assessment.status.value == "SUBSEQUENT_WINDOW_EXPIRED":
        raise CandidateUnresolved("A06 records an expired subsequent filing window.")
    if finish > as_of:
        raise CandidateUnresolved("The A06 negotiation period has not ended.")
    return result, dispute_id, period.trigger_date, finish


def resolve_candidate(
    db: Session, claim: CanonicalClaim, selection: PersistedCandidateSelection, as_of: date,
) -> tuple[BatchCandidateClaim, BatchCandidateEvidence]:
    claim_id = claim.canonical_claim_id
    organization_id = claim.provider_organization_id
    if selection.canonical_claim_id != claim_id or db.scalar(select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.provider_organization_id == organization_id,
        CanonicalClaim.supersedes_canonical_claim_id == claim_id,
    ).limit(1)):
        raise CandidateUnresolved("The selected canonical claim revision is no longer current.")

    eligibility = db.scalar(select(IdrEligibilityDeterminationRecord).where(
        IdrEligibilityDeterminationRecord.claim_id == claim_id,
        IdrEligibilityDeterminationRecord.provider_organization_id == organization_id,
    ).order_by(IdrEligibilityDeterminationRecord.created_at.desc(),
               IdrEligibilityDeterminationRecord.determination_id.desc()).limit(1))
    if eligibility is None:
        raise CandidateUnresolved("A05 is missing for this canonical claim.")
    if selection.a05_determination_id not in (None, eligibility.determination_id):
        raise CandidateUnresolved("A05 selection is not the current determination for this claim.")
    if eligibility.claim_version != claim.registration_version or eligibility.created_at < claim.registered_at:
        raise CandidateUnresolved("A05 does not match the current claim revision.")
    if eligibility.unresolved_facts or eligibility.status not in {"ELIGIBLE", "INELIGIBLE"} or (
        eligibility.is_eligible != (eligibility.status == "ELIGIBLE")
    ):
        raise CandidateUnresolved("A05 has unresolved eligibility facts.")
    if eligibility.is_eligible and eligibility.statutory_regime != "FEDERAL_NSA":
        raise CandidateUnresolved("A05 does not establish a matching Federal IDR pathway.")

    deadline = db.scalar(select(DeadlineAssessment).where(
        DeadlineAssessment.canonical_claim_id == claim_id,
    ).order_by(DeadlineAssessment.created_at.desc(), DeadlineAssessment.assessment_id.desc()).limit(1))
    if deadline is None:
        raise CandidateUnresolved("A06 is missing for this canonical claim.")
    if selection.a06_assessment_id not in (None, deadline.assessment_id):
        raise CandidateUnresolved("A06 selection is not the current assessment for this claim.")
    result, dispute_id, start, finish = _deadline_context(db, claim, deadline, eligibility, as_of)

    data = claim.normalized_claim
    provider = db.execute(text("""
        SELECT npi FROM public.organization
        WHERE organization_id = :id AND organization_type = 'PROVIDER'
    """), {"id": organization_id}).mappings().one_or_none()
    npi = data.get("billing_npi") or (provider["npi"] if provider else None)
    payer = data.get("payer_organization_id")
    patient = data.get("patient_id")
    coverage = eligibility.coverage_type.upper()
    plan_type = "SELF_INSURED" if "SELF_INSURED" in coverage or "SELF_FUNDED" in coverage else None
    plan_id = data.get("plan_id")
    if not all(isinstance(value, str) and value.strip() for value in (npi, payer, patient)):
        raise CandidateUnresolved("Persisted provider, payer or patient identity is missing.")

    intake_lines = {row.line_number: row for row in db.scalars(select(ClaimIntakeLine).where(
        ClaimIntakeLine.intake_id == claim.intake_id,
    ))}
    lines = []
    members = []
    seen = set()
    try:
        for raw_line in data.get("lines") or []:
            line = NormalizedClaimLine.model_validate(raw_line)
            persisted = intake_lines.get(line.line_number)
            if (line.line_number in seen or not persisted or not line.service_code or not line.service_code_system
                or not line.service_date or persisted.service_code != line.service_code
                or persisted.service_date != line.service_date
                or _normalize_code_system(persisted.service_code_system) != _normalize_code_system(line.service_code_system)):
                raise CandidateUnresolved("A canonical service line is missing or differs from its persisted intake line.")
            modifiers = []
            for modifier in line.modifier_concepts:
                codes = {coding.code for coding in modifier.coding if coding.code}
                if len(codes) != 1:
                    raise CandidateUnresolved("A persisted service-line modifier is ambiguous.")
                modifiers.append(codes.pop())
            seen.add(line.line_number)
            members.append(BatchMemberLine(intake_line_id=persisted.intake_line_id, line_number=line.line_number))
            lines.append(BatchCandidateClaimLine(
                line_id=str(persisted.intake_line_id), claim_id=str(claim_id), line_number=line.line_number,
                service_code=line.service_code, code_system=line.service_code_system, service_date=line.service_date,
                modifiers=modifiers,
            ))
    except ValidationError as exc:
        raise CandidateUnresolved("A persisted canonical service line could not be validated.") from exc
    if not lines or seen != set(intake_lines):
        raise CandidateUnresolved("Canonical service-line membership is incomplete.")
    if plan_type == "SELF_INSURED" and not (isinstance(plan_id, str) and plan_id.strip()):
        plan_id = _focal_plan_id(db, claim, patient=patient, payer=payer, service_dates=[line.service_date for line in lines])
        if plan_id is None:
            raise CandidateUnresolved("A unique active plan from persisted focal Coverage is required for this claim.")

    cooling = result.cooling_off_assessment
    candidate = BatchCandidateClaim(
        claim_id=str(claim_id), dispute_id=str(dispute_id) if dispute_id else None,
        provider_npi=npi, provider_tin=data.get("billing_tin"), facility_id=data.get("facility_id"),
        payer_id=payer, patient_id=patient, plan_id=plan_id, plan_type=plan_type,
        encounter_id=data.get("encounter_id"), claim_form_id=data.get("claim_form_id"),
        open_negotiation_start_date=start, open_negotiation_end_date=finish,
        a06_assessment_id=str(deadline.assessment_id), is_idr_eligible=eligibility.is_eligible,
        eligibility_status=eligibility.status, statutory_regime=eligibility.statutory_regime,
        ineligibility_reason="; ".join(eligibility.exclusion_reasons),
        is_cooling_off_active=cooling.is_prohibited, cooling_off_end_date=cooling.prohibition_end_date,
        is_bundled_payment_arrangement=(
            result.dispute_type.value == "BUNDLED" or data.get("is_bundled_payment_arrangement") is True
        ),
        lines=lines,
    )
    evidence = BatchCandidateEvidence(
        canonical_claim_id=claim_id, claim_version=claim.registration_version,
        source_payload_sha256=claim.source_payload_sha256,
        a05_determination_id=eligibility.determination_id, a05_input_hash=eligibility.input_hash,
        a06_assessment_id=deadline.assessment_id, a06_input_hash=deadline.input_hash,
        a06_as_of_date=as_of, a06_dispute_id=dispute_id, member_lines=tuple(members),
        candidate_facts_hash=hashlib.sha256(json.dumps(
            candidate.model_dump(mode="json"), sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest(),
    )
    return candidate, evidence
