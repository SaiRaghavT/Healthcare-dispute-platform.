"""Agent A02 Phase 4 end-to-end deterministic analysis pipeline orchestrator."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.schemas.anomaly import (
    AnomalyInput,
    PaymentAnomalyMLResult,
)
from backend.app.modules.provider_preidr.schemas.orchestration import (
    A02PipelineResult,
    PipelineAnalysisStatus,
    SourceType,
)
from backend.app.modules.provider_preidr.schemas.warnings import (
    WarningEvidence,
    _warning_type,
    build_a02_typed_warnings,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    StaleSourceConflictError,
    execute_with_deadlock_retry,
    persist_claim_analysis,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    PaymentAnomalyDetector,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.claim_segmenter import segment_claim
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import (
    check_claim_consistency,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_reconciler import (
    reconcile_claim_remittance,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_financial_projection import (
    project_accepted_remittance_payments,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.source_adapter import (
    load_and_adapt_source,
    resolve_source_target,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditContext,
)

ZERO_LINES_FAILURE_REASON = (
    "ZERO_SOURCE_LINES: Claim has zero service lines; persisted with "
    "analysis_status='FAILED' because COMPLETED analyses require at least one line item."
)


def _financial_warning_messages(financial: Any, consistency: Any) -> list[WarningEvidence]:
    """Collect financial warnings with scope and stable producer identity."""
    raw = [
        *((warning, "CLAIM", None) for warning in financial.warnings),
        *(
            (warning, "SERVICE_LINE", line_result.line_number)
            for line_result in financial.lines
            for warning in line_result.warnings
        ),
        *((warning, "CLAIM", None) for warning in consistency.issues),
    ]
    parsed = [(_warning_type(message), message, scope, line_number) for message, scope, line_number in raw]
    claim_codes = {parts[0][0] for parts in parsed if parts[2] == "CLAIM"}
    line_codes = {parts[0][0] for parts in parsed if parts[2] == "SERVICE_LINE"}
    single_line = len(financial.lines) == 1
    line = financial.lines[0] if single_line else None
    claim_line_equivalences: set[str] = set()
    if line is not None:
        comparisons = {
            "OVERPAYMENT": (financial.billed_amount_effective, line.billed_amount, financial.paid_amount_effective, line.paid_amount),
            "NEGATIVE_DISALLOWED": (financial.billed_amount_effective, line.billed_amount, financial.allowed_amount_effective, line.allowed_amount),
            "PAYMENT_RATIO_ZERO_BILLED": (financial.billed_amount_effective, line.billed_amount),
            "PAYMENT_RATIO_ZERO_ALLOWED": (financial.allowed_amount_effective, line.allowed_amount),
        }
        for code, values in comparisons.items():
            if code in claim_codes and code in line_codes and all(value is not None for value in values):
                if all(values[index] == values[index + 1] for index in range(0, len(values), 2)):
                    claim_line_equivalences.add(code)

    output: list[WarningEvidence] = []
    for index, ((code, inferred_scope, inferred_line), message, producer_scope, producer_line) in enumerate(parsed):
        scope = producer_scope if producer_scope != "CLAIM" or inferred_scope == "CLAIM" else inferred_scope
        line_number = producer_line if producer_line is not None else inferred_line
        equivalent = code in claim_line_equivalences
        if equivalent:
            scope = "CLAIM_AND_LINE"
            line_number = line.line_number
            identity = f"CLAIM_AND_LINE:{code}:{line_number}"
            aliases = (
                f"FINANCIAL_DATA_COMPLETENESS:{code}:CLAIM:",
                f"FINANCIAL_DATA_COMPLETENESS:{code}:SERVICE_LINE:{line_number}",
            )
        else:
            identity = (
                f"{scope}:{line_number if line_number is not None else ''}:{code}"
                if code != "UNCLASSIFIED"
                else f"{scope}:{line_number if line_number is not None else ''}:producer:{index}"
            )
            aliases = ()
        output.append(WarningEvidence(
            explanation=message,
            code=code,
            scope=scope,
            line_number=line_number,
            evidence_identity=identity,
            legacy_identity_keys=aliases,
        ))
    return output


def _payment_evidence_provenance(
    amount: Any,
    reliability: str,
    financial_source: str,
    *,
    currency_consistent: bool,
) -> dict[str, Any]:
    if not currency_consistent:
        selected_source = "UNAVAILABLE_CURRENCY_CONFLICT"
    elif amount is None:
        selected_source = "UNAVAILABLE"
    elif reliability == "REMITTANCE_VERIFIED":
        selected_source = "ACCEPTED_REMITTANCE"
    elif reliability == "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED":
        selected_source = "CLAIM_SOURCE_ONLY"
    elif reliability == "NOT_RELIABLE_CONFLICTING_EVIDENCE":
        selected_source = "ACCEPTED_REMITTANCE_WITH_SOURCE_CONFLICT"
    elif reliability.startswith("NOT_RELIABLE"):
        selected_source = "CLAIM_SOURCE_RETAINED_WITH_UNUSABLE_REMITTANCE"
    else:
        selected_source = "UNKNOWN"
    return {
        "selected_evidence_source": selected_source,
        "calculation_reliability": reliability,
        "financial_amount_source": financial_source,
    }


def _ml_evidence_status(
    status: str,
    reliability: str,
    *,
    currency_consistent: bool,
) -> str:
    if not currency_consistent or reliability == "NOT_RELIABLE_CURRENCY_CONFLICT":
        return "CURRENCY_CONFLICT"
    if reliability == "REMITTANCE_VERIFIED" and status in {
        "COMPLETE",
        "DERIVED_FROM_COMPLETE_LINES",
    }:
        return "ELIGIBLE"
    if "AMBIGUOUS" in status or "AMBIGUOUS" in reliability:
        return "AMBIGUOUS"
    if "CONFLICT" in status or "CONFLICT" in reliability:
        return "CONFLICTING"
    if "INCOMPLETE" in status or "INCOMPLETE" in reliability:
        return "INCOMPLETE"
    return "UNVERIFIED"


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
    business_audit_context: BusinessAuditContext | None = None,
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

                remittance_projection = project_accepted_remittance_payments(
                    source_snapshot=adapted.snapshot,
                    financial_input=adapted.financial_input,
                    source_type=adapted.source_type,
                    source_id=str(adapted.source_id),
                )
                analysis_financial_input = remittance_projection.financial_input

                # Phase B (Phase 1): Deterministic financials, consistency, remittance
                financial = calculate_claim_financials(analysis_financial_input)
                consistency = check_claim_consistency(analysis_financial_input)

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
                    billed_source=(
                        financial.billed_amount_source
                        if consistency.currency_consistent
                        else "UNAVAILABLE"
                    ),
                )

                # Phase B (Phase 2): Claim segmentation & anomaly detection
                segmentation = segment_claim(adapted.segmentation_input)

                projection_details = remittance_projection.details
                projection_currency_consistent = bool(
                    projection_details.get("currency_consistent", False)
                )
                claim_ml_status = _ml_evidence_status(
                    str(projection_details.get("claim_payment_status", "NOT_PRESENT")),
                    str(
                        (projection_details.get("calculation_reliability") or {}).get(
                            "claim_payment", "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED"
                        )
                    ),
                    currency_consistent=(
                        consistency.currency_consistent
                        and projection_currency_consistent
                    ),
                )
                line_ml_status = _ml_evidence_status(
                    str(
                        projection_details.get(
                            "service_line_payment_status", "NOT_PRESENT"
                        )
                    ),
                    str(
                        (projection_details.get("calculation_reliability") or {}).get(
                            "service_line_payment",
                            "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
                        )
                    ),
                    currency_consistent=(
                        consistency.currency_consistent
                        and projection_currency_consistent
                    ),
                )
                orig_lines = adapted.anomaly_input.lines
                claim_payment_reliability = str(
                    (projection_details.get("calculation_reliability") or {}).get(
                        "claim_payment", "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED"
                    )
                )
                line_payment_reliability = str(
                    (projection_details.get("calculation_reliability") or {}).get(
                        "service_line_payment", "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED"
                    )
                )
                if orig_lines:
                    if consistency.currency_consistent:
                        anom_lines = [
                            line.model_copy(update={
                                "paid_amount": fin_line.paid_amount,
                                "allowed_amount": fin_line.allowed_amount,
                                "payment_evidence_provenance": _payment_evidence_provenance(
                                    fin_line.paid_amount,
                                    line_payment_reliability,
                                    "SERVICE_LINE_VALUE" if fin_line.paid_amount is not None else "UNAVAILABLE",
                                    currency_consistent=consistency.currency_consistent and projection_currency_consistent,
                                ),
                                "ml_evidence_status": line_ml_status,
                                "ml_correction_lineage_validated": (
                                    line_ml_status == "ELIGIBLE"
                                ),
                                "ml_attribution_status": (
                                    "EXACT"
                                    if line_ml_status == "ELIGIBLE"
                                    else "UNVERIFIED"
                                ),
                            })
                            for line, fin_line in zip(orig_lines, analysis_financial_input.lines)
                        ]
                    else:
                        anom_lines = [
                            line.model_copy(
                                update={
                                    "billed_amount": None,
                                    "allowed_amount": None,
                                    "paid_amount": None,
                                    "ml_evidence_status": "CURRENCY_CONFLICT",
                                    "ml_correction_lineage_validated": False,
                                    "payment_evidence_provenance": _payment_evidence_provenance(
                                        None, line_payment_reliability, "UNAVAILABLE",
                                        currency_consistent=False,
                                    ),
                                }
                            )
                            for line in orig_lines
                        ]
                else:
                    anom_lines = []

                if len(anom_lines) == 1:
                    eff_anom_svc = (
                        anom_lines[0].service_code
                        or adapted.anomaly_input.service_code
                        or segmentation.primary_service_code
                    )
                    eff_anom_pos = (
                        anom_lines[0].place_of_service
                        or adapted.anomaly_input.place_of_service
                        or segmentation.primary_place_of_service
                    )
                else:
                    # Multi-line claims preserve per-line CPT/POS in lines[] without line-0 attribution
                    eff_anom_svc = adapted.anomaly_input.service_code if not anom_lines else None
                    eff_anom_pos = adapted.anomaly_input.place_of_service if not anom_lines else None

                if consistency.currency_consistent:
                    anom_billed = financial.billed_amount_effective
                    anom_allowed = financial.allowed_amount_effective
                    anom_paid = financial.paid_amount_effective
                    anom_paid_source = financial.paid_amount_source
                else:
                    anom_billed = None
                    anom_allowed = None
                    anom_paid = None
                    anom_paid_source = "UNAVAILABLE"

                anomaly_in = AnomalyInput(
                    claim_id=adapted.anomaly_input.claim_id,
                    service_code=eff_anom_svc,
                    payer_id=adapted.anomaly_input.payer_id,
                    place_of_service=eff_anom_pos,
                    billed_amount=anom_billed,
                    allowed_amount=anom_allowed,
                    paid_amount=anom_paid,
                    paid_amount_source=anom_paid_source,
                    currency=analysis_financial_input.currency,
                    payment_evidence_provenance=_payment_evidence_provenance(
                        anom_paid,
                        claim_payment_reliability,
                        financial.paid_amount_source,
                        currency_consistent=consistency.currency_consistent and projection_currency_consistent,
                    ),
                    input_snapshot_hash=adapted.expected_snapshot_hash,
                    ml_evidence_status=claim_ml_status,
                    ml_correction_lineage_validated=(
                        claim_ml_status == "ELIGIBLE"
                    ),
                    ml_attribution_status=(
                        "CLAIM_LEVEL_COMPLETE"
                        if claim_ml_status == "ELIGIBLE"
                        else "UNVERIFIED"
                    ),
                    lines=anom_lines,
                )
                anomaly = detector.detect_anomaly(db, anomaly_in)

                # Zero-line claims cannot persist as COMPLETED per DB trigger
                pipeline_warnings: list[str] = []
                pipeline_warnings.extend(financial.warnings)
                for line_res in financial.lines:
                    pipeline_warnings.extend(line_res.warnings)
                pipeline_warnings.extend(consistency.issues)
                pipeline_warnings.extend(remittance.notes)
                pipeline_warnings.extend(remittance_projection.warnings)
                pipeline_warnings.extend(segmentation.warnings)
                pipeline_warnings.extend(anomaly.warnings)

                merged_extra: dict[str, Any] = dict(extra_details) if extra_details else {}
                merged_extra["remittance_evidence_analysis"] = remittance_projection.details
                structured_warnings = build_a02_typed_warnings(
                    financial_messages=_financial_warning_messages(financial, consistency),
                    claim_record_adjustment_messages=remittance.notes,
                    accepted_remittance_messages=remittance_projection.warnings,
                    segmentation_messages=[*segmentation.warnings, *segmentation.limitations],
                    anomaly_messages=[*anomaly.warnings, *anomaly.limitations],
                )
                merged_extra["structured_warnings"] = [
                    item.model_dump(mode="json") for item in structured_warnings
                ]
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
                    business_audit_context=business_audit_context,
                )

                stored_anomaly = (persisted.analysis_details or {}).get("anomaly")
                stored_ml_results = (
                    stored_anomaly.get("ml_results")
                    if isinstance(stored_anomaly, dict)
                    else None
                )
                if isinstance(stored_ml_results, list):
                    anomaly = anomaly.model_copy(
                        update={
                            "ml_results": [
                                PaymentAnomalyMLResult.model_validate(item)
                                for item in stored_ml_results
                            ]
                        }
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
                    claim_record_adjustment_comparison=remittance,
                    segmentation=segmentation,
                    anomaly=anomaly,
                    warnings=pipeline_warnings,
                    structured_warnings=structured_warnings,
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
