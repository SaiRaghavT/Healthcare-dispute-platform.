
from datetime import date
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest

from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    DuplicateCandidate,
    DuplicateDetectionResult,
)


def _get_service_codes(claim: NormalizedClaim) -> set[str]:
    """Extract non-empty service codes from a normalized claim."""

    return {
        line.service_code.strip().upper()
        for line in claim.lines
        if line.service_code and line.service_code.strip()
    }


def _get_service_dates(claim: NormalizedClaim) -> set[date]:
    """Extract known service dates from a normalized claim."""

    dates = {
        line.service_date
        for line in claim.lines
        if line.service_date is not None
    }

    if claim.date_of_service is not None:
        dates.add(claim.date_of_service)

    return dates


def detect_duplicate_candidates(
    incoming_claim: NormalizedClaim,
    existing_claims: list[NormalizedClaim],
) -> DuplicateDetectionResult:
    """
    Identify potential duplicate claims.

    Matching strategy:

    1. Exact source system + source claim ID:
       High-confidence duplicate candidate.

    2. Attribute-based matching requires:
       - Same patient
       - Same provider
       - Same payer
       - At least one overlapping service code
       - No conflicting known service dates

    Missing service dates do not automatically reject a candidate.
    They produce a manual-review warning reason.

    Duplicate candidates are flagged for review.
    Claims are never automatically rejected.

    This function performs in-memory matching only.
    Database retrieval is handled separately.
    """

    candidates: list[DuplicateCandidate] = []

    incoming_codes = _get_service_codes(incoming_claim)
    incoming_dates = _get_service_dates(incoming_claim)

    for existing in existing_claims:

        # --------------------------------------------------
        # 1. Exact source identifier match
        # --------------------------------------------------

        if (
            incoming_claim.source_system == existing.source_system
            and incoming_claim.source_claim_id
            == existing.source_claim_id
        ):
            match_type = "EXACT_SOURCE_ID"
            if incoming_claim.provenance.import_profile == "R4_A01_V1":
                old_version = existing.provenance.resource_version
                new_version = incoming_claim.provenance.resource_version
                match_type = ("RESOURCE_REVISION" if old_version != new_version else
                              "RESOURCE_REPLAY" if source_digest(incoming_claim.raw_source) == source_digest(existing.raw_source) else
                              "RESOURCE_CONFLICT")
            candidates.append(
                DuplicateCandidate(
                    existing_claim_id=existing.source_claim_id,
                    match_type=match_type,
                    confidence="HIGH",
                    reasons=[
                        "Source system matches",
                        "Source claim identifier matches",
                    ],
                )
            )
            continue

        incoming_identifier = incoming_claim.selected_business_identifier
        existing_identifier = existing.selected_business_identifier
        if (incoming_claim.source_system == existing.source_system and incoming_identifier and existing_identifier
                and (incoming_identifier.system, incoming_identifier.value) == (existing_identifier.system, existing_identifier.value)):
            candidates.append(DuplicateCandidate(existing_claim_id=existing.source_claim_id,
                match_type="BUSINESS_IDENTIFIER", confidence="HIGH", reasons=["Selected namespaced business identifier matches; review required"]))
            continue

        # --------------------------------------------------
        # 2. Patient, provider and payer matching
        # --------------------------------------------------

        same_patient = (
            incoming_claim.patient_reference is not None
            and existing.patient_reference is not None
            and incoming_claim.patient_reference
            == existing.patient_reference
        )

        same_provider = (
            incoming_claim.provider_reference is not None
            and existing.provider_reference is not None
            and incoming_claim.provider_reference
            == existing.provider_reference
        )

        same_payer = (
            incoming_claim.payer_reference is not None
            and existing.payer_reference is not None
            and incoming_claim.payer_reference
            == existing.payer_reference
        )

        if not (same_patient and same_provider and same_payer):
            continue

        # --------------------------------------------------
        # 3. Service code matching
        # --------------------------------------------------

        existing_codes = _get_service_codes(existing)

        overlapping_codes = incoming_codes.intersection(existing_codes)

        if not overlapping_codes:
            continue

        # --------------------------------------------------
        # 4. Service date matching
        # --------------------------------------------------

        existing_dates = _get_service_dates(existing)

        if incoming_dates and existing_dates:

            # Both claims have known service dates.
            # If they do not overlap, do not flag a candidate.
            if not incoming_dates.intersection(existing_dates):
                continue

        # --------------------------------------------------
        # 5. Build matching reasons
        # --------------------------------------------------

        reasons = [
            "Patient reference matches",
            "Provider reference matches",
            "Payer reference matches",
            "At least one service code matches",
        ]

        if incoming_dates and existing_dates:
            reasons.append("Service date matches")
        else:
            reasons.append(
                "Service date unavailable; manual review recommended"
            )

        # Additional supporting attributes

        if (
            incoming_claim.claim_type
            and existing.claim_type
            and incoming_claim.claim_type == existing.claim_type
        ):
            reasons.append("Claim type matches")

        if (
            incoming_claim.billed_amount is not None
            and existing.billed_amount is not None
            and incoming_claim.billed_amount
            == existing.billed_amount
        ):
            reasons.append("Billed amount matches")

        # --------------------------------------------------
        # 6. Record candidate
        # --------------------------------------------------

        candidates.append(
            DuplicateCandidate(
                existing_claim_id=existing.source_claim_id,
                match_type="ATTRIBUTE_MATCH",
                confidence="MEDIUM",
                reasons=reasons,
            )
        )

    # ------------------------------------------------------
    # 7. Return result without rejecting or modifying claims
    # ------------------------------------------------------

    return DuplicateDetectionResult(
        is_duplicate=len(candidates) > 0,
        candidates=candidates,
    )
