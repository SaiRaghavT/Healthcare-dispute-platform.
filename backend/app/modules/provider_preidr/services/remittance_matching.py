"""Deterministic, name-independent matching over staged and canonical claims."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5
from types import SimpleNamespace

from backend.app.modules.provider_preidr.schemas.remittance import (
    CanonicalClaimTarget,
    ClaimMatchCandidate,
    MatchEvidence,
    MatchResult,
    RemittanceClaimAdjudication,
    StagedClaimTarget,
)

RULESET_VERSION = "remittance-match-v1"


@dataclass(frozen=True, slots=True)
class ProjectedClaimMatch:
    """A proposed claim association; it is not normalized remittance evidence."""

    status: Literal["MATCHED", "AMBIGUOUS", "UNMATCHED", "CONFLICT", "DUPLICATE_REVIEW", "REVIEW_REQUIRED"]
    occurrence_id: str
    source_segment_ordinal: int
    decision: "MatchingDecision | None"
    reason: str
    canonical_evidence_eligible: Literal[False] = False


@dataclass(frozen=True, slots=True)
class ClaimCandidate:
    source_type: Literal["STAGED", "CANONICAL"]
    claim_id: UUID
    payer_id: str | None
    payer_claim_control_number: str | None
    provider_claim_identifier: str | None
    patient_reference: str | None
    provider_id: str | None


@dataclass(frozen=True, slots=True)
class MatchingDecision:
    status: Literal["MATCHED", "UNMATCHED", "AMBIGUOUS", "CONFLICT", "DUPLICATE_REVIEW"]
    result: MatchResult
    reason: str


def match_adjudication(
    adjudication: RemittanceClaimAdjudication,
    candidates: list[ClaimCandidate],
) -> MatchingDecision:
    payer = adjudication.payer_identifier.resolved_organization_id if adjudication.payer_identifier else None
    payer_key = str(payer) if payer else None
    exact = [
        item for item in candidates
        if payer_key and adjudication.payer_claim_control_number
        and item.payer_id == payer_key
        and item.payer_claim_control_number == adjudication.payer_claim_control_number
    ]
    evidence: list[MatchEvidence] = []
    if exact:
        context_conflicts = []
        for candidate in exact:
            evidence.append(MatchEvidence(field="payer_identity", source_value=payer_key, candidate_value=candidate.payer_id, method="EXACT", result="MATCH"))
            evidence.append(MatchEvidence(field="payer_claim_control_number", source_value=adjudication.payer_claim_control_number, candidate_value=candidate.payer_claim_control_number, method="EXACT", result="MATCH"))
            if adjudication.patient_control_number and candidate.patient_reference != adjudication.patient_control_number:
                context_conflicts.append(candidate)
                evidence.append(MatchEvidence(field="patient_reference", source_value=adjudication.patient_control_number, candidate_value=candidate.patient_reference, method="EXACT", result="CONFLICT"))
            source_provider = adjudication.provider_identifier.resolved_organization_id if adjudication.provider_identifier else None
            if source_provider and candidate.provider_id != str(source_provider):
                context_conflicts.append(candidate)
                evidence.append(MatchEvidence(field="provider_identity", source_value=str(source_provider), candidate_value=candidate.provider_id, method="EXACT", result="CONFLICT"))
        if context_conflicts:
            return _decision("CONFLICT", adjudication, candidates, context_conflicts, evidence, "Exact payer identity conflicts with supplied patient or provider context.")
        if len(exact) == 1:
            return _decision("MATCHED", adjudication, candidates, exact, evidence, "Unique exact payer and payer control number.")
        return _decision("DUPLICATE_REVIEW", adjudication, candidates, exact, evidence, "Multiple claims share the exact payer control identity.")

    provider_matches = [item for item in candidates if adjudication.provider_claim_identifier and item.provider_claim_identifier == adjudication.provider_claim_identifier]
    corroborated: list[ClaimCandidate] = []
    for item in provider_matches:
        context_matches = 0
        context_conflicts = 0
        if payer_key and item.payer_id:
            context_matches += item.payer_id == payer_key
            context_conflicts += item.payer_id != payer_key
        if adjudication.patient_control_number and item.patient_reference:
            context_matches += adjudication.patient_control_number == item.patient_reference
            context_conflicts += adjudication.patient_control_number != item.patient_reference
        if adjudication.provider_identifier and item.provider_id:
            source_provider = adjudication.provider_identifier.resolved_organization_id
            if source_provider:
                source_provider_key = str(source_provider)
                context_matches += source_provider_key == item.provider_id
                context_conflicts += source_provider_key != item.provider_id
        if context_conflicts:
            continue
        if context_matches:
            corroborated.append(item)
    for item in provider_matches:
        evidence.append(MatchEvidence(field="provider_claim_identifier", source_value=adjudication.provider_claim_identifier, candidate_value=item.provider_claim_identifier, method="EXACT", result="MATCH"))
        if item not in corroborated:
            evidence.append(MatchEvidence(field="context", source_value=None, candidate_value=None, method="COMPOSITE", result="CONFLICT"))
    if len(corroborated) == 1:
        return _decision("MATCHED", adjudication, candidates, corroborated, evidence, "Unique provider claim identifier with corroborating context.")
    if len(corroborated) > 1:
        return _decision("AMBIGUOUS", adjudication, candidates, corroborated, evidence, "Multiple provider identifier candidates have corroborating context.")
    if provider_matches and not corroborated:
        return _decision("CONFLICT", adjudication, candidates, provider_matches, evidence, "Provider identifier candidates conflict with available claim context.")
    composite = [item for item in candidates if (payer_key and item.payer_id == payer_key) or (adjudication.patient_control_number and item.patient_reference == adjudication.patient_control_number)]
    if composite:
        return _decision("AMBIGUOUS", adjudication, candidates, composite, evidence, "Composite evidence generated candidates for manual review.")
    return _decision("UNMATCHED", adjudication, candidates, [], evidence, "No sufficiently supported claim candidate.")


def match_projected_claim(
    projected_claim,
    *,
    payer_resolution,
    provider_resolution,
    candidates: list[ClaimCandidate],
) -> ProjectedClaimMatch:
    """Reuse normalized CLP matching rules after both identities are resolved.

    The caller must supply a provider-scoped candidate list. This adapter
    deliberately uses CLP01 only as patient_control_number; it does not invent
    a provider_claim_identifier or construct a normalized adjudication.
    """
    if (
        getattr(payer_resolution, "status", None) != "MATCHED"
        or getattr(provider_resolution, "status", None) != "MATCHED"
        or getattr(payer_resolution, "organization_type", None) != "PAYER"
        or getattr(provider_resolution, "organization_type", None) != "PROVIDER"
        or getattr(payer_resolution, "organization_id", None) is None
        or getattr(provider_resolution, "organization_id", None) is None
    ):
        return ProjectedClaimMatch(
            status="REVIEW_REQUIRED",
            occurrence_id=projected_claim.occurrence_id,
            source_segment_ordinal=projected_claim.segment_ordinal,
            decision=None,
            reason="PAYER_AND_PROVIDER_IDENTITIES_MUST_BOTH_BE_RESOLVED",
        )

    payer_id = str(payer_resolution.organization_id)
    provider_id = str(provider_resolution.organization_id)
    tenant_candidates = [item for item in candidates if item.provider_id == provider_id]
    payer_party = SimpleNamespace(resolved_organization_id=payer_resolution.organization_id)
    provider_party = SimpleNamespace(resolved_organization_id=provider_resolution.organization_id)
    match_input = SimpleNamespace(
        adjudication_id=projected_claim.occurrence_id,
        payer_identifier=payer_party,
        provider_identifier=provider_party,
        payer_claim_control_number=projected_claim.payer_claim_control_number,
        provider_claim_identifier=None,
        patient_control_number=projected_claim.patient_control_number,
    )
    decision = match_adjudication(match_input, tenant_candidates)
    # The existing matcher checks payer identity, payer control number, and
    # conflicting provider/patient context. A payer mismatch cannot be accepted.
    status = decision.status
    if status == "MATCHED" and decision.result.target is not None:
        selected = next(
            (item for item in tenant_candidates if item.claim_id == getattr(decision.result.target, "claim_intake_id", None)
             or item.claim_id == getattr(decision.result.target, "dispute_claim_id", None)),
            None,
        )
        if selected is None or selected.payer_id != payer_id:
            status = "CONFLICT"
    identity = {
        "ruleset": RULESET_VERSION,
        "occurrence_id": projected_claim.occurrence_id,
        "payer_id": payer_id,
        "provider_id": provider_id,
        "decision": decision.status,
        "candidates": sorted(
            [
                (
                item.source_type,
                str(item.claim_id),
                item.payer_id,
                item.payer_claim_control_number,
                item.provider_claim_identifier,
                item.patient_reference,
                item.provider_id,
                )
            for item in tenant_candidates
            ],
            key=lambda value: json.dumps(value, separators=(",", ":")),
        ),
    }
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    stable_match_id = uuid5(NAMESPACE_URL, f"a02-projected-clp-match:{digest}")
    stable_result = decision.result.model_copy(update={"match_id": stable_match_id})
    decision = MatchingDecision(
        status=decision.status,
        result=stable_result,
        reason=decision.reason,
    )
    return ProjectedClaimMatch(
        status=status,
        occurrence_id=projected_claim.occurrence_id,
        source_segment_ordinal=projected_claim.segment_ordinal,
        decision=decision,
        reason=decision.reason,
    )


def _target(candidate: ClaimCandidate):
    if candidate.source_type == "STAGED":
        return StagedClaimTarget(source_type="STAGED", claim_intake_id=candidate.claim_id)
    return CanonicalClaimTarget(source_type="CANONICAL", dispute_claim_id=candidate.claim_id)


def _decision(status, adjudication, all_candidates, selected, evidence, reason):
    serialized = []
    for item in selected:
        serialized.append(ClaimMatchCandidate(target=_target(item), confidence="EXACT" if status == "MATCHED" else "MODERATE", evidence=tuple(evidence)))
    result_status = "MATCHED" if status == "MATCHED" else "UNMATCHED" if status == "UNMATCHED" else "CONFLICT" if status == "CONFLICT" else "NEEDS_REVIEW"
    target = _target(selected[0]) if status == "MATCHED" and len(selected) == 1 else None
    from uuid import uuid4
    result = MatchResult(
        match_id=uuid4(), remittance_adjudication_id=adjudication.adjudication_id,
        status=result_status, target=target, candidates=tuple(serialized),
        evidence=tuple(evidence), confidence="EXACT" if status == "MATCHED" else "MODERATE" if selected else "NONE",
        matching_ruleset_version=RULESET_VERSION,
    )
    return MatchingDecision(status=status, result=result, reason=reason)
