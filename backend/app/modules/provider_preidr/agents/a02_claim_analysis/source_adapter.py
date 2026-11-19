"""Phase A source adapter mapping A01 staged & canonical DB records into Phase 1/2/3 inputs."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimAdjustmentItem,
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyInput,
    AnomalyLineInput,
)
from backend.app.modules.provider_preidr.schemas.orchestration import SourceType
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationInput,
    SegmentLineInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    SourceClaimNotFoundError,
    build_canonical_source_snapshot,
    build_staged_source_snapshot,
    canonicalize_snapshot,
)
from backend.app.modules.provider_preidr.services.A01_claim_intake.fhir_pos_parser import (
    ExtractedPOSResult,
    extract_pos_from_item_dict,
    normalize_pos_code,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _clean_currency(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    return cleaned.upper() if cleaned else None


def _extract_fhir_pos_by_sequence(raw_source: Any) -> dict[int, ExtractedPOSResult]:
    """Extract normalized Place-of-Service outcomes from FHIR Claim.item by sequence."""
    parsed = raw_source
    if isinstance(raw_source, str):
        try:
            parsed = json.loads(raw_source)
        except json.JSONDecodeError:
            return {}
    if not isinstance(parsed, dict):
        return {}

    pos_by_seq: dict[int, ExtractedPOSResult] = {}
    items = parsed.get("item")
    if not isinstance(items, list):
        return pos_by_seq

    for item in items:
        if not isinstance(item, dict):
            continue
        seq = item.get("sequence")
        if not isinstance(seq, int):
            continue
        pos_by_seq[seq] = extract_pos_from_item_dict(item)
    return pos_by_seq


@dataclass(frozen=True)
class AdaptedClaimSource:
    """Unlocked Phase A A01 payload mapped to Phase 1, Phase 2, and Phase 3 baseline contracts."""

    source_type: SourceType
    source_id: UUID
    dispute_id: UUID | None
    snapshot: dict[str, Any]
    canonical_text: str
    expected_snapshot_hash: str
    financial_input: ClaimFinancialInput
    segmentation_input: ClaimSegmentationInput
    anomaly_input: AnomalyInput
    adjustments: list[ClaimAdjustmentItem]


def resolve_source_target(
    *,
    source_type: SourceType | None = None,
    source_id: UUID | None = None,
    intake_id: UUID | None = None,
    dispute_claim_id: UUID | None = None,
) -> tuple[SourceType, UUID]:
    """Validate and resolve either (source_type, source_id) or (intake_id / dispute_claim_id)."""
    if intake_id is not None and dispute_claim_id is not None:
        raise ValueError("Provide either intake_id or dispute_claim_id, not both.")

    if intake_id is not None:
        if source_type is not None and source_type != "STAGED":
            raise ValueError("intake_id requires source_type='STAGED'.")
        if source_id is not None and source_id != intake_id:
            raise ValueError("source_id does not match intake_id.")
        return "STAGED", intake_id

    if dispute_claim_id is not None:
        if source_type is not None and source_type != "CANONICAL":
            raise ValueError("dispute_claim_id requires source_type='CANONICAL'.")
        if source_id is not None and source_id != dispute_claim_id:
            raise ValueError("source_id does not match dispute_claim_id.")
        return "CANONICAL", dispute_claim_id

    if source_type is None or source_id is None:
        raise ValueError(
            "Provide either (source_type and source_id) or one of intake_id / dispute_claim_id."
        )
    if source_type not in ("STAGED", "CANONICAL"):
        raise ValueError(f"Unsupported source_type '{source_type}'. Expected 'STAGED' or 'CANONICAL'.")
    return source_type, source_id


INELIGIBLE_STAGED_INTAKE_STATUSES = frozenset({"REFERENCE_FAILED", "VALIDATION_FAILED"})

# Intake statuses that represent a claim that has been explicitly reviewed and
# approved for canonical persistence via the A01 approval workflow. Only claims
# in one of these states should be promoted to production A02 analysis via the
# canonical (dispute_claim) route.  The staged route is for DIAGNOSTIC_PREVIEW
# only and must never produce authoritative analysis results.
APPROVED_CANONICAL_INTAKE_STATUSES = frozenset({
    "APPROVED",
    "PERSISTED",
    "CANONICAL_LINKED",
})


class StagedClaimIneligibleError(ValueError):
    """Raised when a staged claim failed required A01 reference or business validation."""


class CanonicalClaimNotApprovedError(ValueError):
    """Raised when a canonical dispute_claim does not have a verified approval record.

    Production A02 analysis requires that the underlying claim went through the
    full A01 intake → human review → approval workflow before being promoted to
    a canonical dispute_claim.  If the approval record is absent or in an
    ineligible state, A02 execution is blocked.
    """


def _load_staged_source(db: Session, intake_id: UUID) -> AdaptedClaimSource:
    """Load unlocked claim_intake + claim_intake_line rows and build Phase 1/2/3 inputs.

    DIAGNOSTIC PREVIEW ONLY: The staged analysis route is reserved for diagnostic
    preview of claims that have not yet completed the A01 approval workflow.  It must
    not be treated as an authoritative production analysis result.  For production
    analysis, use _load_canonical_source() via the dispute_claim route after the claim
    has been approved and promoted to a canonical dispute_claim record.
    """
    claim_row = (
        db.execute(
            text(
                """
                SELECT intake_id, source_system, source_claim_id, claim_type, claim_status,
                       payer_organization_id, billed_amount, allowed_amount, paid_amount,
                       currency, intake_status, raw_source
                  FROM public.claim_intake
                 WHERE intake_id = :intake_id
                """
            ),
            {"intake_id": intake_id},
        )
        .mappings()
        .one_or_none()
    )
    if claim_row is None:
        raise SourceClaimNotFoundError(f"Staged claim_intake {intake_id} not found.")

    intake_status = str(claim_row.get("intake_status") or "").strip().upper()
    if intake_status in INELIGIBLE_STAGED_INTAKE_STATUSES:
        raise StagedClaimIneligibleError(
            f"Staged claim {intake_id} has intake_status='{intake_status}' and cannot run A02 "
            "analysis until required entity reference and business validation issues are resolved."
        )

    line_rows = (
        db.execute(
            text(
                """
                SELECT intake_line_id, intake_id, line_number, service_code_system,
                       service_code, service_date, units, source_net_amount, currency
                  FROM public.claim_intake_line
                 WHERE intake_id = :intake_id
                 ORDER BY line_number ASC
                """
            ),
            {"intake_id": intake_id},
        )
        .mappings()
        .all()
    )

    pos_by_seq = _extract_fhir_pos_by_sequence(claim_row.get("raw_source"))

    # Pass raw row dicts matching acquire_locked_staged_source so snapshot hashes match 1:1
    raw_snapshot = build_staged_source_snapshot(
        dict(claim_row),
        [dict(r) for r in line_rows],
    )
    raw_snapshot["accepted_remittance"] = accepted_remittance_snapshot(
        db, source_type="STAGED", source_id=intake_id
    )
    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    claim_id_str = str(intake_id)
    fin_lines: list[LineFinancialInput] = []
    seg_lines: list[SegmentLineInput] = []

    for row in line_rows:
        line_num = int(row["line_number"])
        svc_code = _clean_text(row.get("service_code"))
        pos_res = pos_by_seq.get(line_num)

        # Staged lines only capture source_net_amount; allowed/paid are unavailable at staging.
        fin_lines.append(
            LineFinancialInput(
                line_number=line_num,
                billed_amount=row.get("source_net_amount"),
                allowed_amount=None,
                paid_amount=None,
                currency=_clean_currency(row.get("currency")),
                service_code=svc_code,
                service_date=row.get("service_date"),
                units=row.get("units"),
            )
        )
        seg_lines.append(
            SegmentLineInput(
                line_number=line_num,
                service_code=svc_code,
                place_of_service=pos_res.normalized_code if pos_res else None,
                place_of_service_raw=pos_res.raw_value if pos_res else None,
                place_of_service_status=pos_res.status if pos_res else "MISSING",
                billed_amount=row.get("source_net_amount"),
            )
        )

    header_billed: Decimal | None = claim_row.get("billed_amount")
    header_allowed: Decimal | None = claim_row.get("allowed_amount")
    header_paid: Decimal | None = claim_row.get("paid_amount")
    payer_id = (
        str(claim_row["payer_organization_id"])
        if claim_row.get("payer_organization_id") is not None
        else None
    )

    anom_lines = [
        AnomalyLineInput(
            line_number=fl.line_number,
            service_code=fl.service_code,
            place_of_service=sl.place_of_service,
            billed_amount=fl.billed_amount,
            allowed_amount=fl.allowed_amount,
            paid_amount=fl.paid_amount,
            units=fl.units,
            currency=fl.currency,
        )
        for fl, sl in zip(fin_lines, seg_lines)
    ]

    financial_input = ClaimFinancialInput(
        claim_id=claim_id_str,
        billed_amount=header_billed,
        allowed_amount=header_allowed,
        paid_amount=header_paid,
        currency=_clean_currency(claim_row.get("currency")),
        lines=fin_lines,
    )
    segmentation_input = ClaimSegmentationInput(
        claim_id=claim_id_str,
        billed_amount=header_billed,
        lines=seg_lines,
    )
    anomaly_input = AnomalyInput(
        claim_id=claim_id_str,
        service_code=seg_lines[0].service_code if len(seg_lines) == 1 else None,
        payer_id=payer_id,
        place_of_service=seg_lines[0].place_of_service if len(seg_lines) == 1 else None,
        billed_amount=header_billed,
        allowed_amount=header_allowed,
        paid_amount=header_paid,
        lines=anom_lines,
    )

    return AdaptedClaimSource(
        source_type="STAGED",
        source_id=intake_id,
        dispute_id=None,
        snapshot=norm_snap,
        canonical_text=canonical_text,
        expected_snapshot_hash=digest,
        financial_input=financial_input,
        segmentation_input=segmentation_input,
        anomaly_input=anomaly_input,
        adjustments=[],
    )


def _load_canonical_source(db: Session, dispute_claim_id: UUID) -> AdaptedClaimSource:
    """Load unlocked dispute_claim + dispute_case + dispute_line_item + claim_adjustment rows."""
    claim_row = (
        db.execute(
            text(
                """
                SELECT c.dispute_claim_id, c.dispute_id, c.claim_number, c.claim_type,
                       c.claim_status, c.billed_amount, c.allowed_amount, c.paid_amount,
                       c.currency, c.source_system, dc.opposing_organization_id
                  FROM public.dispute_claim c
                  JOIN public.dispute_case dc ON dc.dispute_id = c.dispute_id
                 WHERE c.dispute_claim_id = :dispute_claim_id
                """
            ),
            {"dispute_claim_id": dispute_claim_id},
        )
        .mappings()
        .one_or_none()
    )
    if claim_row is None:
        raise SourceClaimNotFoundError(
            f"Canonical dispute_claim {dispute_claim_id} not found."
        )

    line_rows = (
        db.execute(
            text(
                """
                SELECT line_item_id, dispute_claim_id, dispute_id, line_number,
                       service_code_system, service_code, place_of_service, service_date,
                       units, billed_amount, allowed_amount, paid_amount, disputed_amount,
                       currency
                  FROM public.dispute_line_item
                 WHERE dispute_claim_id = :dispute_claim_id
                 ORDER BY line_number ASC
                """
            ),
            {"dispute_claim_id": dispute_claim_id},
        )
        .mappings()
        .all()
    )

    adjustment_rows = (
        db.execute(
            text(
                """
                SELECT adjustment_id, dispute_claim_id, group_code, reason_code,
                       adjustment_amount, source_system, source_reference
                  FROM public.claim_adjustment
                 WHERE dispute_claim_id = :dispute_claim_id
                 ORDER BY adjustment_id ASC
                """
            ),
            {"dispute_claim_id": dispute_claim_id},
        )
        .mappings()
        .all()
    )

    raw_snapshot = build_canonical_source_snapshot(
        dict(claim_row),
        [dict(r) for r in line_rows],
        [dict(r) for r in adjustment_rows],
    )
    raw_snapshot["accepted_remittance"] = accepted_remittance_snapshot(
        db, source_type="CANONICAL", source_id=dispute_claim_id
    )
    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    claim_id_str = str(dispute_claim_id)
    fin_lines: list[LineFinancialInput] = []
    seg_lines: list[SegmentLineInput] = []

    for row in line_rows:
        line_num = int(row["line_number"])
        svc_code = _clean_text(row.get("service_code"))
        pos_raw = _clean_text(row.get("place_of_service"))
        pos_norm, pos_status = normalize_pos_code(pos_raw)

        fin_lines.append(
            LineFinancialInput(
                line_number=line_num,
                billed_amount=row.get("billed_amount"),
                allowed_amount=row.get("allowed_amount"),
                paid_amount=row.get("paid_amount"),
                currency=_clean_currency(row.get("currency")),
                service_code=svc_code,
                service_date=row.get("service_date"),
                units=row.get("units"),
            )
        )
        seg_lines.append(
            SegmentLineInput(
                line_number=line_num,
                service_code=svc_code,
                place_of_service=pos_norm,
                place_of_service_raw=pos_raw,
                place_of_service_status=pos_status,
                billed_amount=row.get("billed_amount"),
            )
        )

    adjustments = [
        ClaimAdjustmentItem(
            group_code=str(adj["group_code"]).strip(),
            reason_code=str(adj["reason_code"]).strip(),
            adjustment_amount=adj["adjustment_amount"],
            source_system=adj.get("source_system"),
            source_reference=adj.get("source_reference"),
        )
        for adj in adjustment_rows
    ]

    header_billed: Decimal | None = claim_row.get("billed_amount")
    header_allowed: Decimal | None = claim_row.get("allowed_amount")
    header_paid: Decimal | None = claim_row.get("paid_amount")
    payer_id = (
        str(claim_row["opposing_organization_id"])
        if claim_row.get("opposing_organization_id") is not None
        else None
    )

    anom_lines = [
        AnomalyLineInput(
            line_number=fl.line_number,
            service_code=fl.service_code,
            place_of_service=sl.place_of_service,
            billed_amount=fl.billed_amount,
            allowed_amount=fl.allowed_amount,
            paid_amount=fl.paid_amount,
            units=fl.units,
            currency=fl.currency,
        )
        for fl, sl in zip(fin_lines, seg_lines)
    ]

    financial_input = ClaimFinancialInput(
        claim_id=claim_id_str,
        billed_amount=header_billed,
        allowed_amount=header_allowed,
        paid_amount=header_paid,
        currency=_clean_currency(claim_row.get("currency")),
        lines=fin_lines,
    )
    segmentation_input = ClaimSegmentationInput(
        claim_id=claim_id_str,
        billed_amount=header_billed,
        lines=seg_lines,
    )
    anomaly_input = AnomalyInput(
        claim_id=claim_id_str,
        service_code=seg_lines[0].service_code if len(seg_lines) == 1 else None,
        payer_id=payer_id,
        place_of_service=seg_lines[0].place_of_service if len(seg_lines) == 1 else None,
        billed_amount=header_billed,
        allowed_amount=header_allowed,
        paid_amount=header_paid,
        lines=anom_lines,
    )

    return AdaptedClaimSource(
        source_type="CANONICAL",
        source_id=dispute_claim_id,
        dispute_id=claim_row["dispute_id"],
        snapshot=norm_snap,
        canonical_text=canonical_text,
        expected_snapshot_hash=digest,
        financial_input=financial_input,
        segmentation_input=segmentation_input,
        anomaly_input=anomaly_input,
        adjustments=adjustments,
    )


def load_and_adapt_source(
    db: Session,
    *,
    source_type: SourceType | None = None,
    source_id: UUID | None = None,
    intake_id: UUID | None = None,
    dispute_claim_id: UUID | None = None,
) -> AdaptedClaimSource:
    """Load A01 source records without acquiring row locks and build Phase 1/2/3 inputs."""
    resolved_type, resolved_id = resolve_source_target(
        source_type=source_type,
        source_id=source_id,
        intake_id=intake_id,
        dispute_claim_id=dispute_claim_id,
    )
    if resolved_type == "STAGED":
        return _load_staged_source(db, resolved_id)
    return _load_canonical_source(db, resolved_id)
