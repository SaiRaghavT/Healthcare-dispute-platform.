"""Canonical Remittance Evidence Integration Service.

Safely integrates reviewed and semantically verified raw 835 evidence into
the existing canonical remittance adjudication pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from typing import Any, Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
)
from backend.app.modules.provider_preidr.schemas.remittance import (
    AdjustmentEvidence,
    CorrectionLineage,
    CurrencyEvidence,
    IdempotencyIdentity,
    IngestionOutcome,
    MoneyEvidence,
    PaymentTransaction,
    ProtectedArtifactRef,
    ProviderLevelAdjustment,
    QualifiedDate,
    RemittanceBatch,
    RemittanceClaimAdjudication,
    RemittanceParty,
    ServiceIdentifier,
    ServiceLineAdjudication,
    SourceProvenance,
    SourceSegmentRef,
    ValidationResult,
)
from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import (
    LocalProtectedArtifactStore,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
    file_idempotency_key,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity_resolution import (
    load_reviewed_organization_identifiers,
    resolve_party_identity,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_association_review_service import (
    _load_persisted_decisions_map,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    DuplicateRemittanceError,
    append_match_decision,
    persist_validated_batch,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    RawAdjustmentCandidate,
    RawClaimCandidate,
    RawServiceCandidate,
    SemanticVerificationGateError,
    project_835_bytes,
    verify_835_semantic_mapping,
)


class CanonicalRemittanceIntegrationError(Exception):
    """Base exception for canonical remittance evidence integration."""


class AssociationRequirementError(CanonicalRemittanceIntegrationError):
    """Missing, unreviewed, or rejected reviewer associations prevent canonical integration."""


class CanonicalTenantBoundaryError(CanonicalRemittanceIntegrationError):
    """Cross-tenant evidence association or access boundary violation."""


def _require_single_approved_association(
    candidates: list[dict[str, Any]],
    *,
    description: str,
) -> dict[str, Any]:
    if not candidates:
        raise AssociationRequirementError(
            f"{description} has no approved reviewer association."
        )
    decisions = {
        (
            item.get("decision"),
            str(item.get("target_id") or ""),
            str(item.get("target_type") or ""),
        )
        for item in candidates
    }
    if len(decisions) != 1 or len(candidates) != 1:
        raise AssociationRequirementError(
            f"{description} has conflicting or duplicate reviewer associations."
        )
    decision = candidates[0]
    if decision.get("decision") != "APPROVED" or not decision.get("target_id"):
        raise AssociationRequirementError(
            f"{description} has no approved reviewer association."
        )
    return decision


def _reviewer_provenance(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision_id": str(decision.get("decision_id") or ""),
        "proposal_id": str(decision.get("proposal_id") or ""),
        "reviewer_id": str(decision.get("reviewer_id") or ""),
        "reviewer_email": str(decision.get("reviewer_email") or ""),
        "decided_at": (
            decision.get("decided_at").isoformat()
            if isinstance(decision.get("decided_at"), datetime)
            else decision.get("decided_at")
        ),
    }


def _canonical_adjudication_id(artifact_id: UUID, occurrence_id: str) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"a02-835-adjudication:{artifact_id}:{occurrence_id}",
        )
    )


@dataclass(frozen=True, slots=True)
class IntegratedAdjudicationResult:
    adjudication_record_id: UUID
    adjudication_id: str
    target_source_type: str
    target_claim_id: UUID
    match_decision_id: UUID
    payer_paid_amount: Decimal
    service_line_count: int


@dataclass(frozen=True, slots=True)
class CanonicalRemittanceIntegrationResult:
    batch_id: UUID
    artifact_id: UUID
    idempotency_key: str
    status: Literal["INTEGRATED", "DUPLICATE"]
    is_verified: bool
    semantic_specification_version: str
    adjudications: tuple[IntegratedAdjudicationResult, ...]
    message: str


def _build_source_segment_ref(
    *,
    artifact_id: UUID,
    transaction_control_number: str,
    scope: Literal["TRANSACTION", "PARTY", "CLAIM", "SERVICE_LINE", "PROVIDER"],
    segment_id: str,
    segment_ordinal: int,
    raw_value: str | None = None,
    element_position: int | None = None,
) -> SourceSegmentRef:
    return SourceSegmentRef(
        artifact_id=artifact_id,
        transaction_control_number=transaction_control_number,
        scope=scope,
        segment_id=segment_id,
        segment_ordinal=segment_ordinal,
        element_position=element_position,
        raw_value=raw_value,
    )


def _build_currency_evidence(
    *,
    source_ref: SourceSegmentRef,
    ruleset_version: str,
) -> CurrencyEvidence:
    return CurrencyEvidence(
        currency="USD",
        basis="EXPLICIT_SOURCE",
        source_refs=(source_ref,),
        ruleset_name="x12-835-005010X221A1-verified",
        ruleset_version=ruleset_version,
    )


def _build_money_evidence(
    *,
    amount: Decimal,
    source_ref: SourceSegmentRef,
    raw_value: str,
    ruleset_version: str,
) -> MoneyEvidence:
    currency = _build_currency_evidence(source_ref=source_ref, ruleset_version=ruleset_version)
    return MoneyEvidence(
        amount=amount,
        currency="USD",
        currency_evidence=currency,
        basis="REPORTED",
        source_ref=source_ref,
        raw_value=raw_value,
    )


def _build_adjustment_evidence(
    *,
    candidate: RawAdjustmentCandidate,
    artifact_id: UUID,
    transaction_control_number: str,
    ruleset_version: str,
    index: int,
) -> AdjustmentEvidence:
    ref = _build_source_segment_ref(
        artifact_id=artifact_id,
        transaction_control_number=transaction_control_number,
        scope=candidate.scope,
        segment_id="CAS",
        segment_ordinal=candidate.segment_ordinal,
        raw_value=candidate.amount_raw,
    )
    money = _build_money_evidence(
        amount=candidate.amount,
        source_ref=ref,
        raw_value=candidate.amount_raw,
        ruleset_version=ruleset_version,
    )
    adj_id = f"CAS:{candidate.scope}:{candidate.segment_ordinal}:{index}:{candidate.group_code}-{candidate.reason_code}"
    return AdjustmentEvidence(
        adjustment_id=adj_id,
        scope=candidate.scope,
        group_code=candidate.group_code,
        carc=candidate.reason_code,
        amount=money,
        quantity=candidate.quantity,
        source_refs=(ref,),
    )


def _build_service_line_adjudication(
    *,
    candidate: RawServiceCandidate,
    artifact_id: UUID,
    transaction_control_number: str,
    adjudication_id: str,
    ruleset_version: str,
) -> ServiceLineAdjudication:
    svc_ref = _build_source_segment_ref(
        artifact_id=artifact_id,
        transaction_control_number=transaction_control_number,
        scope="SERVICE_LINE",
        segment_id="SVC",
        segment_ordinal=candidate.segment_ordinal,
        raw_value=candidate.procedure_raw,
    )
    charge_money = _build_money_evidence(
        amount=candidate.charge,
        source_ref=svc_ref,
        raw_value=candidate.charge_raw,
        ruleset_version=ruleset_version,
    )
    paid_money = _build_money_evidence(
        amount=candidate.paid,
        source_ref=svc_ref,
        raw_value=candidate.paid_raw,
        ruleset_version=ruleset_version,
    )
    adjustments = tuple(
        _build_adjustment_evidence(
            candidate=adj,
            artifact_id=artifact_id,
            transaction_control_number=transaction_control_number,
            ruleset_version=ruleset_version,
            index=idx,
        )
        for idx, adj in enumerate(candidate.adjustments, start=1)
    )
    dates = tuple(
        QualifiedDate(
            qualifier=dt.qualifier or "472",
            value=datetime.strptime(dt.value_raw, "%Y%m%d").date() if dt.value_raw and len(dt.value_raw) == 8 else None,
            raw_value=dt.value_raw or "",
            source_ref=_build_source_segment_ref(
                artifact_id=artifact_id,
                transaction_control_number=transaction_control_number,
                scope="SERVICE_LINE",
                segment_id="DTM",
                segment_ordinal=dt.segment_ordinal,
                raw_value=dt.value_raw,
            ),
        )
        for dt in candidate.date_candidates
    )
    allowed_money = None
    if candidate.allowed_amount is not None and candidate.allowed_amount_raw is not None:
        amt_ref = _build_source_segment_ref(
            artifact_id=artifact_id,
            transaction_control_number=transaction_control_number,
            scope="SERVICE_LINE",
            segment_id="AMT",
            segment_ordinal=candidate.allowed_amount_segment_ordinal or candidate.segment_ordinal,
            raw_value=candidate.allowed_amount_raw,
        )
        allowed_money = _build_money_evidence(
            amount=candidate.allowed_amount,
            source_ref=amt_ref,
            raw_value=candidate.allowed_amount_raw,
            ruleset_version=ruleset_version,
        )

    return ServiceLineAdjudication(
        service_line_adjudication_id=f"{adjudication_id}:SVC:{candidate.service_ordinal}",
        service_identifier=ServiceIdentifier(
            procedure_qualifier=candidate.procedure_qualifier,
            procedure_code=candidate.procedure_code,
            modifiers=candidate.modifiers,
            revenue_code=candidate.revenue_code_raw,
            raw_value=candidate.procedure_raw,
        ),
        line_charge_amount=charge_money,
        payer_paid_amount=paid_money,
        payer_reported_allowed_amount=allowed_money,
        service_units=candidate.units,
        unit_measure_code=None,
        adjustments=adjustments,
        rarcs=(),
        dates=dates,
        references=(),
        source_refs=(svc_ref,),
    )


def _build_provider_adjustments(
    *,
    segment: Any,
    artifact_id: UUID,
    transaction_control_number: str,
    ruleset_version: str,
) -> tuple[ProviderLevelAdjustment, ...]:
    elements = getattr(segment, "elements", ())
    effective_date = (
        datetime.strptime(elements[1].strip(), "%Y%m%d").date()
        if len(elements) > 1 and elements[1].strip()
        else None
    )
    adjustments = []
    for pair_index in range(2, len(elements), 2):
        reason_reference = elements[pair_index].strip()
        amount_raw = elements[pair_index + 1].strip()
        reason_code, separator, reference_id = reason_reference.partition(":")
        element_position = pair_index + 2
        ref = _build_source_segment_ref(
            artifact_id=artifact_id,
            transaction_control_number=transaction_control_number,
            scope="PROVIDER",
            segment_id="PLB",
            segment_ordinal=getattr(segment, "ordinal", 1),
            element_position=element_position,
            raw_value=amount_raw,
        )
        money = _build_money_evidence(
            amount=Decimal(amount_raw),
            source_ref=ref,
            raw_value=amount_raw,
            ruleset_version=ruleset_version,
        )
        adjustments.append(
            ProviderLevelAdjustment(
                provider_adjustment_id=(
                    f"PLB:{getattr(segment, 'ordinal', 1)}:{(pair_index - 2) // 2 + 1}"
                ),
                reason_code=reason_code,
                reference_id=reference_id if separator else None,
                amount=money,
                effective_date=effective_date,
                source_refs=(ref,),
            )
        )
    return tuple(adjustments)


def integrate_reviewed_remittance_to_canonical(
    db: Session,
    *,
    artifact_id: UUID,
    provider_organization_id: UUID,
    authenticated_client_id: str,
    semantic_specification_version: str | None = None,
    lineage_overrides: dict[str, dict] | None = None,
    raw_bytes: bytes | None = None,
    artifact_store: Any | None = None,
) -> CanonicalRemittanceIntegrationResult:
    """Safely convert verified & reviewer-approved raw 835 into canonical remittance records."""
    # 1. Retrieve Artifact Record
    artifact_record = db.get(RemittanceArtifactRecord, artifact_id)
    if artifact_record is None:
        raise LookupError(f"Artifact {artifact_id} not found in repository.")

    # 2. Retrieve Raw Bytes and verify digest
    if raw_bytes is not None:
        content = raw_bytes
    else:
        store = artifact_store or LocalProtectedArtifactStore.from_environment()
        art_ref = ProtectedArtifactRef(
            artifact_id=artifact_record.artifact_id,
            storage_key=artifact_record.storage_key,
            content_sha256=artifact_record.content_sha256,
            access_policy_id=artifact_record.access_policy_id,
            retention_policy_id=artifact_record.retention_policy_id,
        )
        content = store.read(art_ref)

    # Artifact-store reads validate their own digest, but callers that supply
    # bytes directly (including controlled import jobs) must cross the same
    # integrity boundary before any projection or persistence work.
    actual_digest = hashlib.sha256(content).hexdigest()
    if actual_digest.casefold() != str(artifact_record.content_sha256).casefold():
        raise CanonicalRemittanceIntegrationError(
            "Raw 835 content does not match the registered artifact SHA-256."
        )

    # 3. Structural Projection
    projections = project_835_bytes(content)
    if not projections:
        raise ValueError("835 artifact contains no valid transaction sets.")
    if len(projections) != 1:
        raise CanonicalRemittanceIntegrationError(
            "Canonical integration currently requires exactly one 835 transaction set; "
            "the artifact was not partially ingested."
        )
    projection = projections[0]

    # 4. Semantic Verification Gate
    verification = verify_835_semantic_mapping(
        projection,
        specification_version=semantic_specification_version,
    )
    if not verification.is_verified:
        raise SemanticVerificationGateError(
            f"Evidence fails semantic verification gate: status={verification.status}, "
            f"specification={verification.specification_version}. Findings: {verification.findings}"
        )

    # 5. Reviewer Association Validation: Party Identities (Payer & Payee)
    reviewed_orgs = load_reviewed_organization_identifiers(
        db,
        tenant_provider_organization_id=provider_organization_id,
    )
    payer_cand = next((p for p in projection.party_candidates if p.role_candidate == "PAYER"), None)
    provider_cand = next((p for p in projection.party_candidates if p.role_candidate == "PAYEE"), None)
    if payer_cand is None or provider_cand is None:
        raise AssociationRequirementError("Payer and Provider N1 candidate segments are required.")

    payer_resolution = resolve_party_identity(
        payer_cand,
        reviewed_orgs,
        tenant_provider_organization_id=provider_organization_id,
        organization_type="PAYER",
    )
    if payer_resolution.status != "MATCHED" or payer_resolution.organization_id is None:
        raise AssociationRequirementError(
            f"Payer association is not approved or unreviewed: status={payer_resolution.status}"
        )

    provider_resolution = resolve_party_identity(
        provider_cand,
        reviewed_orgs,
        tenant_provider_organization_id=provider_organization_id,
        organization_type="PROVIDER",
    )
    if provider_resolution.status != "MATCHED" or provider_resolution.organization_id is None:
        raise AssociationRequirementError(
            f"Provider association is not approved or unreviewed: status={provider_resolution.status}"
        )
    if provider_resolution.organization_id != provider_organization_id:
        raise CanonicalTenantBoundaryError(
            f"Provider association {provider_resolution.organization_id} conflicts with tenant {provider_organization_id}"
        )

    # 6. Reviewer Association Validation: CLP and SVC Decisions
    decisions_map = _load_persisted_decisions_map(db, provider_organization_id=provider_organization_id)
    decisions_list = [
        decision
        for decision in decisions_map.values()
        if str(decision.get("artifact_id")) == str(artifact_id)
        and str(decision.get("tenant_provider_organization_id")) == str(provider_organization_id)
    ]

    def association_value(decision: dict[str, Any], key: str) -> Any:
        return (
            decision.get(key)
            or decision.get("source_provenance", {}).get(key)
            or decision.get("original_proposal", {}).get(key)
        )

    approved_claims_info: list[dict] = []
    for claim in projection.claims:
        clp_decision = _require_single_approved_association(
            [
                decision
                for decision in decisions_list
                if decision.get("association_type") == "CLP"
                and str(association_value(decision, "occurrence_id") or "") == claim.occurrence_id
            ],
            description=f"Claim occurrence {claim.occurrence_id}",
        )
        target_type = (
            clp_decision.get("target_type")
            or clp_decision.get("original_proposal", {}).get("target_type")
        )
        if target_type not in {
            "CANONICAL", "CANONICAL_CLAIM", "STAGED", "STAGED_CLAIM"
        }:
            raise AssociationRequirementError(
                f"Claim occurrence {claim.occurrence_id} has no valid approved target type."
            )

        if target_type in {"CANONICAL", "CANONICAL_CLAIM"}:
            target_source_type = "CANONICAL"
        else:
            target_source_type = "STAGED"
        target_claim_id = str(clp_decision["target_id"])

        # Validate target claim existence and tenant boundary in DB
        if target_source_type == "CANONICAL":
            claim_row = db.execute(
                text("""
                    SELECT c.dispute_claim_id, d.organization_id, c.payer_claim_identifier
                      FROM public.dispute_claim c
                      JOIN public.dispute_case d ON d.dispute_id = c.dispute_id
                     WHERE c.dispute_claim_id = :claim_id
                """),
                {"claim_id": UUID(target_claim_id)},
            ).mappings().first()
            if claim_row is None:
                raise AssociationRequirementError(f"Target dispute_claim {target_claim_id} does not exist.")
            if claim_row["organization_id"] != provider_organization_id:
                raise CanonicalTenantBoundaryError(f"Target dispute_claim {target_claim_id} belongs to a different tenant.")
        else:  # STAGED
            intake_row = db.execute(
                text("""
                    SELECT intake_id, provider_organization_id
                      FROM public.claim_intake
                     WHERE intake_id = :intake_id
                """),
                {"intake_id": UUID(target_claim_id)},
            ).mappings().first()
            if intake_row is None:
                raise AssociationRequirementError(f"Target claim_intake {target_claim_id} does not exist.")
            if intake_row["provider_organization_id"] != provider_organization_id:
                raise CanonicalTenantBoundaryError(
                    f"Target claim_intake {target_claim_id} is not owned by the tenant."
                )

        # Check SVC associations
        svc_mappings = []
        for line in claim.service_lines:
            svc_occurrence = (
                f"{claim.occurrence_id}:SVC:{line.service_ordinal}"
            )
            svc_decision = _require_single_approved_association(
                [
                    decision
                    for decision in decisions_list
                    if decision.get("association_type") == "SVC"
                    and (
                        (
                            str(association_value(decision, "occurrence_id") or "")
                            == claim.occurrence_id
                            and str(association_value(decision, "service_ordinal") or "")
                            == str(line.service_ordinal)
                        )
                        or str(association_value(decision, "occurrence_id") or "")
                        == svc_occurrence
                    )
                ],
                description=(
                    f"Service line {line.service_ordinal} "
                    f"of claim {claim.occurrence_id}"
                ),
            )
            line_target_id = str(svc_decision["target_id"])
            if target_source_type == "CANONICAL":
                line_row = db.execute(
                    text("""
                        SELECT line_item_id
                          FROM public.dispute_line_item
                         WHERE line_item_id = :line_item_id
                           AND dispute_claim_id = :claim_id
                    """),
                    {
                        "line_item_id": UUID(line_target_id),
                        "claim_id": UUID(target_claim_id),
                    },
                ).mappings().first()
            else:
                line_row = db.execute(
                    text("""
                        SELECT intake_line_id
                          FROM public.claim_intake_line
                         WHERE intake_line_id = :line_id
                           AND intake_id = :intake_id
                    """),
                    {
                        "line_id": UUID(line_target_id),
                        "intake_id": UUID(target_claim_id),
                    },
                ).mappings().first()
            if line_row is None:
                raise AssociationRequirementError(
                    f"Service line {line.service_ordinal} association does not identify a line on its approved claim."
                )
            canonical_adjudication_id = _canonical_adjudication_id(
                artifact_id, claim.occurrence_id
            )
            svc_mappings.append({
                "service_ordinal": line.service_ordinal,
                "service_line_adjudication_id": (
                    f"{canonical_adjudication_id}:SVC:{line.service_ordinal}"
                ),
                "target_line_id": line_target_id,
                "procedure_code": line.procedure_code,
                "reviewer_provenance": _reviewer_provenance(svc_decision),
            })

        approved_claims_info.append({
            "claim": claim,
            "canonical_adjudication_id": _canonical_adjudication_id(
                artifact_id, claim.occurrence_id
            ),
            "target_source_type": target_source_type,
            "target_claim_id": UUID(target_claim_id),
            "clp_decision": clp_decision,
            "svc_mappings": svc_mappings,
        })

    # 7. Convert into Canonical Pydantic Models
    now = datetime.now(timezone.utc)
    ruleset_ver = semantic_specification_version or "x12-835-005010X221A1-verified-v1"

    tx_control = projection.transaction_control_number
    tx_id = uuid5(NAMESPACE_URL, f"tx:{artifact_id}:{tx_control}")
    batch_id = uuid5(NAMESPACE_URL, f"batch:{artifact_id}")

    tx_bpr_segment = next(
        (s for s in projection.transaction_segments if s.segment_id == "BPR"),
        None,
    )
    if tx_bpr_segment is None or not tx_bpr_segment.element(2):
        raise SemanticVerificationGateError(
            "Verified 835 transaction is missing its reported BPR payment amount."
        )
    bpr_raw = tx_bpr_segment.element(2)
    bpr_dec = Decimal(bpr_raw)
    bpr_ref = _build_source_segment_ref(
        artifact_id=artifact_id,
        transaction_control_number=tx_control,
        scope="TRANSACTION",
        segment_id="BPR",
        segment_ordinal=tx_bpr_segment.ordinal if tx_bpr_segment else 1,
        raw_value=bpr_raw,
    )
    payment_amount_money = _build_money_evidence(
        amount=bpr_dec,
        source_ref=bpr_ref,
        raw_value=bpr_raw or "0.00",
        ruleset_version=ruleset_ver,
    )

    payer_ref = _build_source_segment_ref(
        artifact_id=artifact_id,
        transaction_control_number=tx_control,
        scope="PARTY",
        segment_id="N1",
        segment_ordinal=payer_cand.segment_ordinal,
        raw_value=payer_cand.identifier_raw,
    )
    provider_ref = _build_source_segment_ref(
        artifact_id=artifact_id,
        transaction_control_number=tx_control,
        scope="PARTY",
        segment_id="N1",
        segment_ordinal=provider_cand.segment_ordinal,
        raw_value=provider_cand.identifier_raw,
    )
    payer_party = RemittanceParty(
        entity_type_qualifier=payer_cand.entity_identifier_code,
        identifier_qualifier=payer_cand.identifier_qualifier,
        identifier=payer_cand.identifier_raw,
        name=payer_cand.name_raw,
        source_ref=payer_ref,
        resolved_organization_id=payer_resolution.organization_id,
    )
    provider_party = RemittanceParty(
        entity_type_qualifier=provider_cand.entity_identifier_code,
        identifier_qualifier=provider_cand.identifier_qualifier,
        identifier=provider_cand.identifier_raw,
        name=provider_cand.name_raw,
        source_ref=provider_ref,
        resolved_organization_id=provider_resolution.organization_id,
    )

    # Provider Level Adjustments (PLB) - preserved separately at transaction level
    provider_adjustments = tuple(
        adjustment
        for seg in projection.provider_adjustment_segments
        for adjustment in _build_provider_adjustments(
            segment=seg,
            artifact_id=artifact_id,
            transaction_control_number=tx_control,
            ruleset_version=ruleset_ver,
        )
    )

    # Convert Claims
    canonical_claims: list[RemittanceClaimAdjudication] = []
    for info in approved_claims_info:
        claim: RawClaimCandidate = info["claim"]
        adjudication_id = info["canonical_adjudication_id"]
        clp_ref = _build_source_segment_ref(
            artifact_id=artifact_id,
            transaction_control_number=tx_control,
            scope="CLAIM",
            segment_id="CLP",
            segment_ordinal=claim.segment_ordinal,
            raw_value=claim.submitted_charge_raw,
        )

        submitted_money = _build_money_evidence(
            amount=claim.submitted_charge,
            source_ref=clp_ref,
            raw_value=claim.submitted_charge_raw,
            ruleset_version=ruleset_ver,
        )
        paid_money = _build_money_evidence(
            amount=claim.payer_paid,
            source_ref=clp_ref,
            raw_value=claim.payer_paid_raw,
            ruleset_version=ruleset_ver,
        )
        pr_money = None
        if claim.patient_responsibility is not None and claim.patient_responsibility_raw:
            pr_money = _build_money_evidence(
                amount=claim.patient_responsibility,
                source_ref=clp_ref,
                raw_value=claim.patient_responsibility_raw,
                ruleset_version=ruleset_ver,
            )

        claim_adjustments = tuple(
            _build_adjustment_evidence(
                candidate=adj,
                artifact_id=artifact_id,
                transaction_control_number=tx_control,
                ruleset_version=ruleset_ver,
                index=idx,
            )
            for idx, adj in enumerate(claim.claim_adjustments, start=1)
        )

        service_lines = tuple(
            _build_service_line_adjudication(
                candidate=line,
                artifact_id=artifact_id,
                transaction_control_number=tx_control,
                adjudication_id=adjudication_id,
                ruleset_version=ruleset_ver,
            )
            for line in claim.service_lines
        )

        # Lineage handling
        lineage_override = (lineage_overrides or {}).get(claim.occurrence_id)
        if lineage_override is None:
            lineage_override = (lineage_overrides or {}).get(adjudication_id)
        if lineage_override:
            lineage = CorrectionLineage(**lineage_override)
        else:
            event_type = "ORIGINAL"
            chain_state = "ACTIVE"
            if claim.claim_status_code == "22":
                event_type = "REVERSAL"
                chain_state = "REVERSED"
            elif claim.claim_status_code in ("19", "20"):
                event_type = "REPLACEMENT"
                chain_state = "ACTIVE"
            lineage = CorrectionLineage(
                event_type=event_type,
                chain_state=chain_state,
                raw_clp_status_code=claim.claim_status_code,
                source_refs=(clp_ref,),
            )

        claim_allowed_money = None
        if claim.claim_allowed_amount is not None and claim.claim_allowed_amount_raw is not None:
            claim_amt_ref = _build_source_segment_ref(
                artifact_id=artifact_id,
                transaction_control_number=tx_control,
                scope="CLAIM",
                segment_id="AMT",
                segment_ordinal=claim.claim_allowed_amount_segment_ordinal or claim.segment_ordinal,
                raw_value=claim.claim_allowed_amount_raw,
            )
            claim_allowed_money = _build_money_evidence(
                amount=claim.claim_allowed_amount,
                source_ref=claim_amt_ref,
                raw_value=claim.claim_allowed_amount_raw,
                ruleset_version=ruleset_ver,
            )

        canonical_claims.append(
            RemittanceClaimAdjudication(
                adjudication_id=adjudication_id,
                transaction_id=tx_id,
                payer_claim_control_number=claim.payer_claim_control_number,
                provider_claim_identifier=claim.patient_control_number,
                patient_control_number=claim.patient_control_number,
                claim_status_code=claim.claim_status_code,
                claim_filing_indicator_code=claim.claim_filing_indicator,
                payer_reported_submitted_charge=submitted_money,
                payer_paid_amount=paid_money,
                patient_responsibility_amount=pr_money,
                payer_reported_allowed_amount=claim_allowed_money,
                adjustments=claim_adjustments,
                service_lines=service_lines,
                payer_identifier=payer_party,
                provider_identifier=provider_party,
                lineage=lineage,
                source_refs=(clp_ref,),
            )
        )

    # 8. Build Transaction and Batch
    payment_tx = PaymentTransaction(
        transaction_id=tx_id,
        transaction_control_number=tx_control,
        payment_amount=payment_amount_money,
        payer=payer_party,
        payee=provider_party,
        claims=tuple(canonical_claims),
        provider_adjustments=provider_adjustments,
        source_refs=(bpr_ref,),
    )

    artifact_ref = ProtectedArtifactRef(
        artifact_id=artifact_record.artifact_id,
        storage_key=artifact_record.storage_key,
        content_sha256=artifact_record.content_sha256,
        access_policy_id=artifact_record.access_policy_id,
        retention_policy_id=artifact_record.retention_policy_id,
    )
    provenance = SourceProvenance(
        source_format="X12_835_5010",
        source_file_id=artifact_id,
        artifact=artifact_ref,
        source_received_at=artifact_record.created_at,
        ingested_at=now,
        parser_name="x12-835-reader",
        parser_version="1.0.0",
        implementation_guide="005010X221A1",
        ruleset_name="x12-835-005010X221A1-verified",
        ruleset_version=ruleset_ver,
        interchange_control_number=projection.interchange_control_number,
        group_control_number=projection.functional_group_control_number,
    )
    idempotency_key = file_idempotency_key(authenticated_client_id, artifact_record.content_sha256)
    ingestion = IngestionOutcome(
        disposition="ACCEPTED",
        idempotency=IdempotencyIdentity(
            idempotency_key=idempotency_key,
            identity_algorithm="file-delivery-v1",
            source_file_hash=artifact_record.content_sha256,
            source_transaction_control_number=tx_control,
        ),
        recorded_at=now,
    )
    validation = ValidationResult(
        status="VALID",
        ruleset_name="x12-835-005010X221A1-verified",
        ruleset_version=ruleset_ver,
        issues=(),
    )
    canonical_batch = RemittanceBatch(
        batch_id=batch_id,
        contract_version="1.0",
        provenance=provenance,
        ingestion=ingestion,
        validation=validation,
        transactions=(payment_tx,),
    )

    # 9. Persist into Canonical Persistence (Reusing persist_validated_batch)
    is_duplicate = False
    try:
        batch_record = persist_validated_batch(
            db,
            batch=canonical_batch,
            sender_id=authenticated_client_id,
            artifact_metadata=artifact_ref.model_dump(mode="json"),
        )
    except DuplicateRemittanceError as dup:
        batch_record = db.get(RemittanceBatchRecord, dup.batch_id)
        is_duplicate = True

    # 10. Persist Match Decisions for each Claim Adjudication
    integrated_results: list[IntegratedAdjudicationResult] = []
    for info in approved_claims_info:
        claim = info["claim"]
        canonical_adjudication_id = info["canonical_adjudication_id"]
        target_source_type = info["target_source_type"]
        target_claim_id = info["target_claim_id"]
        clp_decision = info["clp_decision"]
        svc_mappings = info["svc_mappings"]

        adjudication_row = db.scalar(
            select(RemittanceAdjudicationRecord).where(
                RemittanceAdjudicationRecord.batch_id == batch_record.batch_id,
                RemittanceAdjudicationRecord.adjudication_id
                == canonical_adjudication_id,
            )
        )
        if adjudication_row is None:
            raise CanonicalRemittanceIntegrationError(
                f"Adjudication record {canonical_adjudication_id} was not persisted."
            )

        target_payload = (
            {"source_type": target_source_type, "dispute_claim_id": str(target_claim_id)}
            if target_source_type == "CANONICAL"
            else {"source_type": target_source_type, "claim_intake_id": str(target_claim_id)}
        )

        # Check if match decision already exists (idempotency check)
        existing_decision = db.scalar(
            select(RemittanceMatchDecisionRecord).where(
                RemittanceMatchDecisionRecord.adjudication_record_id == adjudication_row.record_id,
                RemittanceMatchDecisionRecord.status == "MATCHED",
            )
        )
        if existing_decision is not None:
            decision_record = existing_decision
        else:
            decision_payload = {
                "accepted_target": target_payload,
                "result": {
                    "target": target_payload,
                    "confidence": "1.00",
                    "evidence": [
                        {
                            "field": "payer_claim_control_number",
                            "source_value": claim.payer_claim_control_number,
                            "candidate_value": None,
                            "method": "EXACT",
                            "result": "MATCH",
                        }
                    ],
                },
                "service_line_matches": svc_mappings,
                "reviewer_provenance": {
                    "decision": "APPROVED",
                    "actor_client_id": authenticated_client_id,
                    "claim_association": _reviewer_provenance(clp_decision),
                    "service_line_associations": [
                        {
                            "service_line_adjudication_id": item[
                                "service_line_adjudication_id"
                            ],
                            **item["reviewer_provenance"],
                        }
                        for item in svc_mappings
                    ],
                    "payer_mapping_ids": list(payer_resolution.mapping_ids),
                    "provider_mapping_ids": list(provider_resolution.mapping_ids),
                },
            }
            decision_record = append_match_decision(
                db,
                adjudication_record_id=adjudication_row.record_id,
                status="MATCHED",
                ruleset_version=ruleset_ver,
                actor_client_id=authenticated_client_id,
                payload=decision_payload,
            )

        integrated_results.append(
            IntegratedAdjudicationResult(
                adjudication_record_id=adjudication_row.record_id,
                adjudication_id=canonical_adjudication_id,
                target_source_type=target_source_type,
                target_claim_id=target_claim_id,
                match_decision_id=decision_record.decision_id,
                payer_paid_amount=claim.payer_paid,
                service_line_count=len(claim.service_lines),
            )
        )

    db.flush()

    return CanonicalRemittanceIntegrationResult(
        batch_id=batch_record.batch_id,
        artifact_id=artifact_id,
        idempotency_key=idempotency_key,
        status="DUPLICATE" if is_duplicate else "INTEGRATED",
        is_verified=True,
        semantic_specification_version=ruleset_ver,
        adjudications=tuple(integrated_results),
        message=(
            "Previously ingested batch and adjudications reused."
            if is_duplicate
            else "Semantically verified 835 evidence successfully integrated into canonical remittance pipeline."
        ),
    )
