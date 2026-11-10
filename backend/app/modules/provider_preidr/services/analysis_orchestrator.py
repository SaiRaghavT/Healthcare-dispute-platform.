"""Agent A02 Phase 4 end-to-end deterministic analysis pipeline orchestrator."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyInput
from backend.app.modules.provider_preidr.schemas.orchestration import (
    A02PipelineResult,
    PipelineAnalysisStatus,
    SourceType,
)
from backend.app.modules.provider_preidr.services.analysis_persistence import (
    StaleSourceConflictError,
    execute_with_deadlock_retry,
    persist_claim_analysis,
)
from backend.app.modules.provider_preidr.services.anomaly_detector import (
    PaymentAnomalyDetector,
)
from backend.app.modules.provider_preidr.services.claim_segmenter import segment_claim
from backend.app.modules.provider_preidr.services.consistency_checker import (
    check_claim_consistency,
)
from backend.app.modules.provider_preidr.services.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.services.remittance_reconciler import (
    reconcile_claim_remittance,
)
from backend.app.modules.provider_preidr.services.source_adapter import (
    load_and_adapt_source,
    resolve_source_target,
)

ZERO_LINES_FAILURE_REASON = (
    "ZERO_SOURCE_LINES: Claim has zero service lines; persisted with "
    "analysis_status='FAILED' because COMPLETED analyses require at least one line item."
)


def run_a02_analysis_pipeline(
    db: Session,
    *,
    source_type: SourceType | None = None,
    source_id: UUID | None = None,
    intake_id: UUID | None = None,
    dispute_claim_id: UUID | None = None,
    max_stale_retries: int = 3,
    max_deadlock_retries: int = 3,
    lock_timeout_ms: int = 2000,
    anomaly_detector: PaymentAnomalyDetector | None = None,
    extra_details: dict[str, Any] | None = None,
) -> A02PipelineResult:
    """
    Execute the complete deterministic Agent A02 Phase 4 pipeline for a staged or canonical claim.

    Flow:
      1. Validate target identifier and source type.
      2. Phase A (unlocked): load A01 source records, build baseline snapshot & hash.
      3. Phase B (unlocked): run Phase 1 (financials, consistency, remittance) & Phase 2
         (segmentation, anomaly detection).
      4. Phase C (locked): persist atomically via persist_claim_analysis() with
         expected_snapshot_hash, deadlock/serialization retry, and bounded full-recompute
         retry on StaleSourceConflictError.
    """
    if max_stale_retries < 0:
        raise ValueError("max_stale_retries must be non-negative.")
    if max_deadlock_retries < 0:
        raise ValueError("max_deadlock_retries must be non-negative.")
    if lock_timeout_ms <= 0:
        raise ValueError("lock_timeout_ms must be a positive integer.")

    resolved_type, resolved_id = resolve_source_target(
        source_type=source_type,
        source_id=source_id,
        intake_id=intake_id,
        dispute_claim_id=dispute_claim_id,
    )

    detector = anomaly_detector or PaymentAnomalyDetector()
    stale_retries = 0
    deadlock_retries = 0

    while True:
        cycle_attempts = 0

        def _execute_cycle() -> A02PipelineResult:
            nonlocal cycle_attempts
            cycle_attempts += 1

            try:
                # Phase A: Unlocked A01 read + schema mapping + baseline hash
                adapted = load_and_adapt_source(
                    db,
                    source_type=resolved_type,
                    source_id=resolved_id,
                )

                # Phase B (Phase 1): Deterministic financials, consistency, remittance
                financial = calculate_claim_financials(adapted.financial_input)
                consistency = check_claim_consistency(adapted.financial_input)

                if consistency.currency_consistent:
                    rem_billed = financial.billed_amount_effective
                    rem_paid = financial.paid_amount_effective
                else:
                    # Preserve CHECK chk_claim_analysis_currency_mismatch_integrity when currencies clash
                    rem_billed = None
                    rem_paid = None

                remittance = reconcile_claim_remittance(
                    claim_id=str(adapted.source_id),
                    billed_amount=rem_billed,
                    paid_amount=rem_paid,
                    adjustments=adapted.adjustments,
                )

                # Phase B (Phase 2): Claim segmentation & anomaly detection
                segmentation = segment_claim(adapted.segmentation_input)

                eff_anom_svc = (
                    adapted.anomaly_input.service_code or segmentation.primary_service_code
                )
                eff_anom_pos = (
                    adapted.anomaly_input.place_of_service
                    or segmentation.primary_place_of_service
                )
                if consistency.currency_consistent:
                    anom_billed = financial.billed_amount_effective
                    anom_allowed = financial.allowed_amount_effective
                    anom_paid = financial.paid_amount_effective
                else:
                    anom_billed = None
                    anom_allowed = None
                    anom_paid = None

                anomaly_in = AnomalyInput(
                    claim_id=adapted.anomaly_input.claim_id,
                    service_code=eff_anom_svc,
                    payer_id=adapted.anomaly_input.payer_id,
                    place_of_service=eff_anom_pos,
                    billed_amount=anom_billed,
                    allowed_amount=anom_allowed,
                    paid_amount=anom_paid,
                )
                anomaly = detector.detect_anomaly(db, anomaly_in)

                # Zero-line claims cannot persist as COMPLETED per DB trigger
                pipeline_warnings: list[str] = []
                pipeline_warnings.extend(financial.warnings)
                for line_res in financial.lines:
                    pipeline_warnings.extend(line_res.warnings)
                pipeline_warnings.extend(consistency.issues)
                pipeline_warnings.extend(remittance.notes)
                pipeline_warnings.extend(anomaly.warnings)

                merged_extra: dict[str, Any] = dict(extra_details) if extra_details else {}
                if not financial.lines:
                    target_status: PipelineAnalysisStatus = "FAILED"
                    pipeline_warnings.append(ZERO_LINES_FAILURE_REASON)
                    merged_extra["failure_reason"] = ZERO_LINES_FAILURE_REASON
                else:
                    target_status = "COMPLETED"

                merged_extra["orchestration"] = {
                    "source_type": adapted.source_type,
                    "stale_retries": stale_retries,
                    "deadlock_retries": deadlock_retries + (cycle_attempts - 1),
                }

                # Phase C: Locked persistence + stale-hash enforcement + atomic commit
                persisted = persist_claim_analysis(
                    db,
                    intake_id=adapted.source_id if adapted.source_type == "STAGED" else None,
                    dispute_claim_id=(
                        adapted.source_id if adapted.source_type == "CANONICAL" else None
                    ),
                    analysis_status=target_status,
                    financial=financial,
                    consistency=consistency,
                    remittance=remittance,
                    segmentation=segmentation,
                    anomaly=anomaly,
                    expected_snapshot_hash=adapted.expected_snapshot_hash,
                    extra_details=merged_extra,
                    lock_timeout_ms=lock_timeout_ms,
                )

                return A02PipelineResult(
                    analysis_id=persisted.analysis_id,
                    source_type=adapted.source_type,
                    source_id=adapted.source_id,
                    dispute_id=persisted.dispute_id,
                    analysis_version=persisted.analysis_version,
                    is_latest=persisted.is_latest,
                    analysis_status=target_status,
                    source_snapshot_hash=persisted.source_snapshot_hash,
                    financial=financial,
                    consistency=consistency,
                    remittance=remittance,
                    segmentation=segmentation,
                    anomaly=anomaly,
                    warnings=pipeline_warnings,
                    stale_retries=stale_retries,
                    deadlock_retries=deadlock_retries + (cycle_attempts - 1),
                    details=dict(persisted.analysis_details or {}),
                    created_at=persisted.created_at,
                )
            except DBAPIError:
                db.rollback()
                raise

        try:
            return execute_with_deadlock_retry(
                _execute_cycle,
                max_retries=max_deadlock_retries,
            )
        except StaleSourceConflictError:
            db.rollback()
            deadlock_retries += max(0, cycle_attempts - 1)
            if stale_retries >= max_stale_retries:
                raise
            stale_retries += 1
        except Exception:
            db.rollback()
            raise

