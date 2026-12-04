"""A02 execution over persisted canonical claims and payer remittance."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from uuid import uuid4

from sqlalchemy import select, text

from backend.app.modules.provider_preidr.models import CanonicalClaim, CanonicalClaimAnalysis
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    record_business_audit_event, BusinessAuditEventType as Event,
    BusinessAuditResourceType as Resource, BusinessAuditOutcome as Outcome,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import calculate_claim_financials
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import check_claim_consistency
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_reconciler import reconcile_claim_remittance
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.claim_segmenter import segment_claim
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import PaymentAnomalyDetector
from backend.app.modules.provider_preidr.schemas.analysis import ClaimAdjustmentItem, ClaimFinancialInput, LineFinancialInput
from backend.app.modules.provider_preidr.schemas.segmentation import ClaimSegmentationInput, SegmentLineInput
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyInput, AnomalyLineInput


class RemittanceRequired(ValueError):
    pass


def compute_canonical_analysis(canonical, db, *, require_remittance=True):
    """Pure orchestration over a persisted registration, never an EHR payload."""
    data = canonical.normalized_claim
    claim_id = str(canonical.canonical_claim_id)
    financial_lines = [LineFinancialInput(
        line_number=line["line_number"], service_code=line.get("service_code"),
        service_date=line.get("service_date"), units=line.get("units"),
        billed_amount=line.get("source_net_amount"), allowed_amount=None,
        paid_amount=None, currency=line.get("currency"),
    ) for line in data.get("lines", [])]
    if not financial_lines:
        raise ValueError("The registered claim has no service lines.")
    financial_input = ClaimFinancialInput(
        claim_id=claim_id, billed_amount=data.get("billed_amount"),
        allowed_amount=None, paid_amount=None,
        currency=data.get("currency"), lines=financial_lines,
    )
    from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import accepted_remittance_snapshot
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_financial_projection import project_accepted_remittance_payments
    from backend.app.modules.provider_preidr.schemas.snapshot_integrity import canonicalize_snapshot
    source_snapshot = {
        "snapshot_schema_version": "1.0", "source_type": "CANONICAL_CLAIM",
        "claim": {**data, "canonical_claim_id": claim_id}, "lines": data["lines"],
        "accepted_remittance": accepted_remittance_snapshot(db, source_type="CANONICAL_CLAIM", source_id=canonical.canonical_claim_id, lock_for_share=True),
    }
    if require_remittance and not source_snapshot["accepted_remittance"]["active_adjudications"]:
        raise RemittanceRequired("Accepted active payer remittance is required for A02 analysis.")
    source_snapshot, source_canonical, source_hash = canonicalize_snapshot(source_snapshot)
    projection = project_accepted_remittance_payments(source_snapshot=source_snapshot, financial_input=financial_input,
        source_type="CANONICAL_CLAIM", source_id=claim_id)
    financial_input = projection.financial_input
    financial = calculate_claim_financials(financial_input)
    consistency = check_claim_consistency(financial_input)
    segment_input = ClaimSegmentationInput(claim_id=claim_id, billed_amount=data.get("billed_amount"), lines=[
        SegmentLineInput(line_number=line.line_number, service_code=line.service_code,
                         place_of_service=source.get("place_of_service"),
                         place_of_service_raw=source.get("place_of_service_raw"),
                         place_of_service_status=(
                             "VALID" if source.get("place_of_service_status") == "VALIDATED"
                             else source.get("place_of_service_status")
                         ),
                         billed_amount=line.billed_amount)
        for line, source in zip(financial_lines, data["lines"])
    ])
    segmentation = segment_claim(segment_input)
    anomaly = PaymentAnomalyDetector().detect_anomaly(db, AnomalyInput(
        claim_id=claim_id, payer_id=data.get("payer_organization_id"),
        billed_amount=financial.billed_amount_effective if consistency.currency_consistent else None,
        allowed_amount=financial.allowed_amount_effective if consistency.currency_consistent else None,
        paid_amount=financial.paid_amount_effective if consistency.currency_consistent else None,
        currency=financial.currency,
        lines=[AnomalyLineInput(line_number=line.line_number, service_code=line.service_code,
                               place_of_service=source.get("place_of_service"), units=line.units,
                               billed_amount=line.billed_amount, currency=line.currency)
               for line, source in zip(financial_lines, data["lines"])],
    ))
    adj_bucket = projection.details.get("adjustments") or {}
    raw_adjs = adj_bucket.get("claim") or adj_bucket.get("service_lines") or []
    reconcile_adjustments = [
        ClaimAdjustmentItem(
            group_code=str(item["group_code"]),
            reason_code=str(item["carc"]),
            adjustment_amount=Decimal(str(item["amount"]["amount"])),
            source_system="ERA_835",
            source_reference=str(item.get("adjustment_id") or "") or None,
        )
        for item in raw_adjs
        if item.get("group_code")
        and item.get("carc")
        and isinstance(item.get("amount"), dict)
        and item["amount"].get("amount") is not None
        and item.get("calculation_status") != "DUPLICATE_IDENTITY_NOT_APPLIED"
    ]
    remittance = reconcile_claim_remittance(
        claim_id, financial.billed_amount_effective if consistency.currency_consistent else None,
        financial.paid_amount_effective if consistency.currency_consistent else None, reconcile_adjustments,
    )
    return {
        "analysis_status": "COMPLETED",
        "source_type": "CANONICAL_CLAIM", "canonical_claim_id": claim_id,
        "snapshot_contract_version": "independent-a02-v1",
        "source_snapshot": source_snapshot, "source_snapshot_canonical": source_canonical,
        "source_snapshot_hash": source_hash, "canonical_claim_hash": source_digest(data),
        "financial_evidence": projection.details,
        "patient_responsibility": projection.details.get("remittance_reported", {}).get("patient_responsibility", []),
        "financial": financial.model_dump(mode="json"),
        "consistency": consistency.model_dump(mode="json"),
        "segmentation": segmentation.model_dump(mode="json"),
        "anomaly": anomaly.model_dump(mode="json"),
        "remittance": remittance.model_dump(mode="json"),
        "limitations": ["External claim amounts are source-reported, not verified remittance or contractual evidence."],
    }


def _material_result(value):
    if isinstance(value, dict):
        return {key: _material_result(item) for key, item in value.items()
                if key not in {"cohort_selection_timestamp", "inference_timestamp", "input_analysis_version",
                               "analysis_id", "analysis_version", "created_at"}}
    if isinstance(value, list):
        return [_material_result(item) for item in value]
    return value


def analyze_registered_claim(db, *, canonical_claim_id, provider_id, user_id, request=None):
    """Serialize per canonical record, persist immutable, idempotent A02 versions."""
    try:
        # Immutable registrations only grant SELECT/INSERT. Advisory locking
        # serializes versions without requiring UPDATE on canonical history.
        lock_key = int.from_bytes(hashlib.sha256(
            f"canonical-claim-analysis:{canonical_claim_id}".encode()
        ).digest()[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        canonical = db.scalar(select(CanonicalClaim).where(
            CanonicalClaim.canonical_claim_id == canonical_claim_id,
            CanonicalClaim.provider_organization_id == provider_id,
        ))
        if canonical is None:
            raise LookupError("Canonical claim not found.")
        result = compute_canonical_analysis(canonical, db, require_remittance=True)
        previous = db.scalar(select(CanonicalClaimAnalysis).where(
            CanonicalClaimAnalysis.canonical_claim_id == canonical_claim_id,
        ).order_by(CanonicalClaimAnalysis.analysis_version.desc()).limit(1))
        replay = (
            previous is not None
            and previous.review_status is None
            and _material_result(previous.result) == _material_result(result)
        )
        if replay:
            row = previous
        else:
            row = CanonicalClaimAnalysis(
                analysis_id=uuid4(), canonical_claim_id=canonical_claim_id,
                analysis_version=1 if previous is None else previous.analysis_version + 1,
                source_snapshot_hash=result["source_snapshot_hash"], result=result,
                created_at=datetime.now(timezone.utc),
            )
            db.add(row)
            db.flush()
        record_business_audit_event(
            db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A02_ANALYSIS_EXECUTED, resource_type=Resource.CANONICAL_CLAIM,
            resource_id=canonical_claim_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"analysis_id": row.analysis_id, "analysis_version": row.analysis_version, "idempotent": replay}, request=request,
        )
        db.commit()
        return row
    except Exception:
        db.rollback()
        raise
