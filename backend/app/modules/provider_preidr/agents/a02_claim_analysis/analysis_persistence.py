from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import math
import random
import time
from typing import Any, Literal, TypeVar
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.analysis import (
    ClaimAnalysis,
    ClaimLineAnalysis,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimConsistencyResult,
    ClaimFinancialAnalysis,
    RemittanceReconciliationResult,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyDetectionResult
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationResult,
)
from backend.app.modules.provider_preidr.services.A01_claim_intake.fhir_pos_parser import (
    extract_pos_from_item_dict,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditContext,
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
    record_business_audit_event,
)

T = TypeVar("T")

SNAPSHOT_SCHEMA_VERSION = "1.0"
NS_STAGED_INTAKE = 1
NS_CANONICAL_DISPUTE = 2


class PersistenceError(Exception):
    """Base error raised by the A02 persistence layer."""


class SourceClaimNotFoundError(PersistenceError):
    """Raised when the target staged intake or canonical dispute claim does not exist."""


class MissingSourceLineError(PersistenceError):
    """Raised when an analysis service line lacks a valid source line UUID mapping."""


class StaleSourceConflictError(PersistenceError):
    """Raised when Phase C live locked source rows diverge from Phase A snapshot hash."""


def _normalize_for_snapshot(value: Any) -> Any:
    """Convert domain/Python objects into deterministic JSON-compatible primitives."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float not permitted in canonical JSON: {value}")
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Non-finite Decimal not permitted in canonical JSON: {value}")
        return format(value, "f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _normalize_for_snapshot(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_for_snapshot(item) for item in value]
    return str(value)


def _format_rfc8785_number(num: int | float) -> str:
    """Format finite numbers using ECMAScript/RFC 8785 shortest representation."""
    if isinstance(num, bool):
        return "true" if num else "false"
    if isinstance(num, int):
        return str(num)
    if not math.isfinite(num):
        raise ValueError(f"Non-finite float cannot be serialized per RFC 8785: {num}")
    if num == 0.0:
        return "0"
    if num.is_integer() and abs(num) < 1e21:
        return str(int(num))
    return json.dumps(num)


def _serialize_rfc8785(node: Any) -> str:
    """Serialize normalized JSON data strictly following RFC 8785 JCS ordering & syntax."""
    if node is None:
        return "null"
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, (int, float)):
        return _format_rfc8785_number(node)
    if isinstance(node, str):
        return json.dumps(node, ensure_ascii=False)
    if isinstance(node, list):
        return "[" + ",".join(_serialize_rfc8785(item) for item in node) + "]"
    if isinstance(node, dict):
        # RFC 8785 Section 3.2.3: sort object keys by UTF-16 code unit lexicographical order
        sorted_items = sorted(node.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        members = [
            f"{json.dumps(k, ensure_ascii=False)}:{_serialize_rfc8785(v)}"
            for k, v in sorted_items
        ]
        return "{" + ",".join(members) + "}"
    raise TypeError(f"Unsupported type for RFC 8785 serialization: {type(node)!r}")


def canonicalize_snapshot(payload: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    """
    Build the normalized snapshot dict, RFC 8785 canonical UTF-8 text, and SHA-256 hex digest.

    Verifies that snapshot_schema_version == '1.0'.
    """
    normalized = _normalize_for_snapshot(payload)
    if normalized.get("snapshot_schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise ValueError(
            f"source_snapshot must declare snapshot_schema_version == '{SNAPSHOT_SCHEMA_VERSION}'."
        )
    canonical_text = _serialize_rfc8785(normalized)
    digest = hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
    return normalized, canonical_text, digest


def _analysis_result_fingerprint(row: ClaimAnalysis, *, line_values=None) -> str:
    """Fingerprint persisted analysis content, excluding identity/version bookkeeping."""
    def normalize_fingerprint_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            if not value.is_finite():
                raise ValueError(f"Non-finite Decimal not permitted in analysis fingerprint: {value}")
            if value == 0:
                return "0"
            formatted = format(value, "f")
            return formatted.rstrip("0").rstrip(".") if "." in formatted else formatted
        if isinstance(value, dict):
            return {str(key): normalize_fingerprint_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [normalize_fingerprint_value(item) for item in value]
        return _normalize_for_snapshot(value)

    excluded = {"analysis_id", "analysis_version", "is_latest", "created_at"}
    payload = {
        column.key: getattr(row, column.key)
        for column in ClaimAnalysis.__table__.columns
        if column.key not in excluded
    }
    details = dict(payload.get("analysis_details") or {})
    # Retry counts describe execution, not analysis evidence or outcome.
    details.pop("orchestration", None)
    anomaly_details = details.get("anomaly")
    if isinstance(anomaly_details, dict):
        def stable_anomaly(value):
            # These describe this execution, including nested per-line cohort
            # lookups. Keep cohort fingerprints, policies, evidence and outcomes.
            if isinstance(value, dict):
                return {key: stable_anomaly(item) for key, item in value.items()
                        if key not in {"inference_timestamp", "input_analysis_version", "cohort_selection_timestamp"}}
            if isinstance(value, list):
                return [stable_anomaly(item) for item in value]
            return value

        details["anomaly"] = stable_anomaly(anomaly_details)
    payload["analysis_details"] = details

    if line_values is None:
        lines = list(row.lines)
    else:
        lines = list(line_values)
    line_excluded = {"line_analysis_id", "analysis_id", "created_at"}
    normalized_lines = []
    for line in lines:
        if isinstance(line, dict):
            values = line
        else:
            values = {
                column.key: getattr(line, column.key)
                for column in ClaimLineAnalysis.__table__.columns
                if column.key not in line_excluded
            }
        normalized_lines.append(values)
    payload["lines"] = sorted(
        normalized_lines, key=lambda item: int(item.get("line_number", 0))
    )
    canonical = json.dumps(
        normalize_fingerprint_value(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_idempotent_analysis(existing, candidate, candidate_line_values) -> bool:
    return (
        existing is not None
        and existing.source_snapshot_hash == candidate.source_snapshot_hash
        and _analysis_result_fingerprint(existing)
        == _analysis_result_fingerprint(candidate, line_values=candidate_line_values)
    )


@dataclass(frozen=True)
class LockedClaimSource:
    """Locked A01 claim snapshot bundle produced inside Phase C."""

    target_type: Literal["STAGED", "CANONICAL"]
    claim_id: UUID
    dispute_id: UUID | None
    line_id_by_number: dict[int, UUID]
    snapshot: dict[str, Any]
    canonical_text: str
    snapshot_hash: str


def build_staged_source_snapshot(
    claim_row: dict[str, Any],
    line_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Construct deterministic staged claim snapshot envelope from A01 rows."""
    raw_source = claim_row.get("raw_source")
    if isinstance(raw_source, str):
        try:
            raw_source = json.loads(raw_source)
        except json.JSONDecodeError:
            raw_source = None

    pos_by_sequence: dict[int, dict[str, Any]] = {}
    if isinstance(raw_source, dict) and isinstance(raw_source.get("item"), list):
        for item in raw_source["item"]:
            if not isinstance(item, dict) or not isinstance(item.get("sequence"), int):
                continue
            pos = extract_pos_from_item_dict(item)
            pos_by_sequence[item["sequence"]] = {
                "normalized_code": pos.normalized_code,
                "raw_value": pos.raw_value,
                "status": pos.status,
            }

    return {
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "source_type": "STAGED_INTAKE",
        "claim": {
            "intake_id": claim_row["intake_id"],
            "source_system": claim_row["source_system"],
            "source_claim_id": claim_row["source_claim_id"],
            "claim_type": claim_row.get("claim_type"),
            "claim_status": claim_row.get("claim_status"),
            "payer_organization_id": claim_row.get("payer_organization_id"),
            "billed_amount": claim_row.get("billed_amount"),
            "allowed_amount": claim_row.get("allowed_amount"),
            "paid_amount": claim_row.get("paid_amount"),
            "currency": claim_row.get("currency"),
            "intake_status": claim_row.get("intake_status"),
        },
        "lines": [
            {
                "intake_line_id": row["intake_line_id"],
                "line_number": row["line_number"],
                "service_code_system": row.get("service_code_system"),
                "service_code": row.get("service_code"),
                "service_date": row.get("service_date"),
                "place_of_service": pos_by_sequence.get(
                    int(row["line_number"]),
                    {"normalized_code": None, "raw_value": None, "status": "MISSING"},
                ),
                "units": row.get("units"),
                "source_net_amount": row.get("source_net_amount"),
                "currency": row.get("currency"),
            }
            for row in line_rows
        ],
        "adjustments": [],
    }


def build_canonical_source_snapshot(
    claim_row: dict[str, Any],
    line_rows: list[dict[str, Any]],
    adjustment_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Construct deterministic canonical dispute claim snapshot envelope from A01 rows."""
    return {
        "snapshot_schema_version": SNAPSHOT_SCHEMA_VERSION,
        "source_type": "CANONICAL_DISPUTE",
        "claim": {
            "dispute_claim_id": claim_row["dispute_claim_id"],
            "dispute_id": claim_row["dispute_id"],
            "claim_number": claim_row["claim_number"],
            "claim_type": claim_row.get("claim_type"),
            "claim_status": claim_row.get("claim_status"),
            "opposing_organization_id": claim_row.get("opposing_organization_id"),
            "billed_amount": claim_row.get("billed_amount"),
            "allowed_amount": claim_row.get("allowed_amount"),
            "paid_amount": claim_row.get("paid_amount"),
            "currency": claim_row.get("currency"),
            "source_system": claim_row.get("source_system"),
        },
        "lines": [
            {
                "line_item_id": row["line_item_id"],
                "line_number": row["line_number"],
                "service_code_system": row.get("service_code_system"),
                "service_code": row.get("service_code"),
                "service_date": row.get("service_date"),
                "place_of_service": row.get("place_of_service"),
                "units": row.get("units"),
                "billed_amount": row.get("billed_amount"),
                "allowed_amount": row.get("allowed_amount"),
                "paid_amount": row.get("paid_amount"),
                "disputed_amount": row.get("disputed_amount"),
                "currency": row.get("currency"),
            }
            for row in line_rows
        ],
        "adjustments": [
            {
                "adjustment_id": row["adjustment_id"],
                "group_code": row["group_code"],
                "reason_code": row["reason_code"],
                "adjustment_amount": row["adjustment_amount"],
                "source_system": row.get("source_system"),
                "source_reference": row.get("source_reference"),
            }
            for row in adjustment_rows
        ],
    }


def acquire_locked_staged_source(db: Session, intake_id: UUID) -> LockedClaimSource:
    """
    Acquire Level 1 advisory lock, Level 2 claim_intake FOR UPDATE, and Level 3 claim_intake_line FOR SHARE.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(public.fn_derive_claim_lock_key(:ns, :claim_id))"),
        {"ns": NS_STAGED_INTAKE, "claim_id": intake_id},
    )

    claim_row = (
        db.execute(
            text("""
                SELECT intake_id, source_system, source_claim_id, claim_type, claim_status,
                       payer_organization_id, billed_amount, allowed_amount, paid_amount,
                       currency, intake_status, raw_source
                  FROM public.claim_intake
                 WHERE intake_id = :intake_id
                   FOR UPDATE
            """),
            {"intake_id": intake_id},
        )
        .mappings()
        .one_or_none()
    )
    if claim_row is None:
        raise SourceClaimNotFoundError(f"Staged claim_intake {intake_id} not found.")

    line_rows = (
        db.execute(
            text("""
                SELECT intake_line_id, intake_id, line_number, service_code_system,
                       service_code, service_date, units, source_net_amount, currency
                  FROM public.claim_intake_line
                 WHERE intake_id = :intake_id
                 ORDER BY line_number ASC
                   FOR SHARE
            """),
            {"intake_id": intake_id},
        )
        .mappings()
        .all()
    )

    raw_snapshot = build_staged_source_snapshot(dict(claim_row), [dict(r) for r in line_rows])
    raw_snapshot["accepted_remittance"] = accepted_remittance_snapshot(
        db, source_type="STAGED", source_id=intake_id, lock_for_share=True
    )
    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)
    line_map = {int(r["line_number"]): r["intake_line_id"] for r in line_rows}

    return LockedClaimSource(
        target_type="STAGED",
        claim_id=intake_id,
        dispute_id=None,
        line_id_by_number=line_map,
        snapshot=norm_snap,
        canonical_text=canonical_text,
        snapshot_hash=digest,
    )


def acquire_locked_canonical_source(
    db: Session,
    dispute_claim_id: UUID,
) -> LockedClaimSource:
    """
    Acquire Level 1 advisory lock, Level 2 dispute_claim FOR UPDATE, Level 3 dispute_line_item FOR SHARE,
    and Level 4 claim_adjustment FOR NO KEY UPDATE.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(public.fn_derive_claim_lock_key(:ns, :claim_id))"),
        {"ns": NS_CANONICAL_DISPUTE, "claim_id": dispute_claim_id},
    )

    claim_row = (
        db.execute(
            text("""
                SELECT c.dispute_claim_id, c.dispute_id, c.claim_number, c.claim_type,
                       c.claim_status, c.billed_amount, c.allowed_amount, c.paid_amount,
                       c.currency, c.source_system, dc.opposing_organization_id
                  FROM public.dispute_claim c
                  JOIN public.dispute_case dc ON dc.dispute_id = c.dispute_id
                 WHERE c.dispute_claim_id = :dispute_claim_id
                   FOR UPDATE OF c
            """),
            {"dispute_claim_id": dispute_claim_id},
        )
        .mappings()
        .one_or_none()
    )
    if claim_row is None:
        raise SourceClaimNotFoundError(f"Canonical dispute_claim {dispute_claim_id} not found.")

    line_rows = (
        db.execute(
            text("""
                SELECT line_item_id, dispute_claim_id, dispute_id, line_number,
                       service_code_system, service_code, place_of_service, service_date, units, billed_amount,
                       allowed_amount, paid_amount, disputed_amount, currency
                  FROM public.dispute_line_item
                 WHERE dispute_claim_id = :dispute_claim_id
                 ORDER BY line_number ASC
                   FOR SHARE
            """),
            {"dispute_claim_id": dispute_claim_id},
        )
        .mappings()
        .all()
    )

    adjustment_rows = (
        db.execute(
            text("""
                SELECT adjustment_id, dispute_claim_id, group_code, reason_code,
                       adjustment_amount, source_system, source_reference
                  FROM public.claim_adjustment
                 WHERE dispute_claim_id = :dispute_claim_id
                 ORDER BY adjustment_id ASC
                   FOR NO KEY UPDATE
            """),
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
        db, source_type="CANONICAL", source_id=dispute_claim_id, lock_for_share=True
    )
    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)
    line_map = {int(r["line_number"]): r["line_item_id"] for r in line_rows}

    return LockedClaimSource(
        target_type="CANONICAL",
        claim_id=dispute_claim_id,
        dispute_id=claim_row["dispute_id"],
        line_id_by_number=line_map,
        snapshot=norm_snap,
        canonical_text=canonical_text,
        snapshot_hash=digest,
    )


def _map_remittance_fields(
    remittance: RemittanceReconciliationResult | None,
) -> tuple[str | None, bool, Decimal | None, Decimal | None]:
    """Map Phase 1 RemittanceReconciliationResult into DB constraint-compliant fields."""
    if remittance is None:
        return None, False, None, None

    if remittance.status == "MISSING_REMITTANCE":
        # DB constraint chk_claim_analysis_remittance_integrity requires NULL adjustments & delta
        return remittance.status, False, None, None
    if remittance.status == "MISSING_CLAIM_TOTALS":
        if remittance.total_adjustments is None:
            # The current DB constraint requires an adjustment total for this status.
            # Preserve the precise status and nulls in immutable analysis_details.
            return "MISSING_REMITTANCE", False, None, None
        return remittance.status, False, remittance.total_adjustments, None
    return (
        remittance.status,
        remittance.is_reconciled,
        remittance.total_adjustments,
        remittance.unreconciled_delta,
    )


def _build_analysis_details(
    financial: ClaimFinancialAnalysis | None,
    consistency: ClaimConsistencyResult | None,
    remittance: RemittanceReconciliationResult | None,
    segmentation: ClaimSegmentationResult | None,
    anomaly: AnomalyDetectionResult | None,
    extra_details: dict[str, Any] | None,
    analysis_version: int,
) -> dict[str, Any]:
    details: dict[str, Any] = {}
    if financial is not None:
        details["financial_warnings"] = list(financial.warnings)
        details["line_aggregates"] = {
            "billed": financial.line_billed_aggregate.model_dump(mode="json"),
            "allowed": financial.line_allowed_aggregate.model_dump(mode="json"),
            "paid": financial.line_paid_aggregate.model_dump(mode="json"),
        }
    if consistency is not None:
        details["consistency"] = consistency.model_dump(mode="json")
    if remittance is not None:
        comparison = remittance.model_dump(mode="json")
        details["claim_record_adjustment_comparison"] = comparison
        # Retained for older API clients and immutable historical snapshot readers.
        details["remittance"] = comparison
    if segmentation is not None:
        details["segmentation"] = {
            "service_category": segmentation.service_category,
            "service_category_status": segmentation.service_category_status,
            "taxonomy_version": segmentation.taxonomy_version,
            "mapping_provenance": list(segmentation.mapping_provenance),
            "care_setting": segmentation.care_setting,
            "pos_values": list(segmentation.pos_values),
            "pos_raw_values": list(segmentation.pos_raw_values),
            "financial_value_category": segmentation.financial_value_category,
            "financial_value_threshold": segmentation.financial_value_threshold,
            "confidence_interpretation": segmentation.confidence_interpretation,
            "matched_rules": list(segmentation.matched_rules),
            "segment_rationale": segmentation.segment_rationale,
            "line_count": segmentation.line_count,
            "primary_service_code": segmentation.primary_service_code,
            "primary_place_of_service": segmentation.primary_place_of_service,
            "pos_status": segmentation.pos_status,
            "pos_raw": segmentation.pos_raw,
            "evidence_used": list(segmentation.evidence_used),
            "limitations": list(segmentation.limitations),
            "warnings": list(segmentation.warnings),
        }
    if anomaly is not None:
        details["anomaly"] = {
            "anomaly_score": anomaly.anomaly_score,
            "evaluation_status": anomaly.evaluation_status,
            "anomaly_decision": anomaly.anomaly_decision,
            "not_evaluated_reason": anomaly.not_evaluated_reason,
            "evaluation_scope": anomaly.evaluation_scope,
            "line_attribution_status": anomaly.line_attribution_status,
            "methodology_summary": anomaly.methodology_summary,
            "evaluated_line_count": anomaly.evaluated_line_count,
            "total_line_count": anomaly.total_line_count,
            "payment_data_available": anomaly.payment_data_available,
            "internal_cohort_available": anomaly.internal_cohort_available,
            "internal_cohort_size": anomaly.internal_cohort_size,
            "internal_payer_cohort_size": anomaly.internal_payer_cohort_size,
            "internal_service_code_cohort_size": anomaly.internal_service_code_cohort_size,
            "internal_cohort_min_threshold": anomaly.internal_cohort_min_threshold,
            "internal_comparison_used": anomaly.internal_comparison_used,
            "external_benchmark_available": anomaly.external_benchmark_available,
            "external_benchmark_sample_count": anomaly.external_benchmark_sample_count,
            "external_benchmark_selection": anomaly.external_benchmark_selection,
            "actual_benchmark_source": anomaly.actual_benchmark_source,
            "fallback_reason": anomaly.fallback_reason,
            "evaluated_metrics": list(anomaly.evaluated_metrics),
            "unevaluated_metrics": list(anomaly.unevaluated_metrics),
            "features_evaluated": dict(anomaly.features_evaluated),
            "metric_baselines": dict(anomaly.metric_baselines),
            "cohort_policy_notes": list(anomaly.cohort_policy_notes),
            "cohort_reproducibility": dict(anomaly.cohort_reproducibility),
            "payment_evidence_provenance": dict(anomaly.payment_evidence_provenance),
            "contributing_factors": [
                f.model_dump(mode="json") for f in anomaly.contributing_factors
            ],
            "line_results": [
                lr.model_dump(mode="json") for lr in anomaly.line_results
            ],
            "ml_results": [
                {
                    **result.model_dump(mode="json"),
                    "input_analysis_version": analysis_version,
                }
                for result in anomaly.ml_results
            ],
            "puf_benchmark_comparison": anomaly.puf_benchmark_comparison,
            "limitations": list(anomaly.limitations),
            "warnings": list(anomaly.warnings),
        }
    if extra_details:
        details.update(extra_details)
    return _normalize_for_snapshot(details)


def persist_claim_analysis(
    db: Session,
    *,
    intake_id: UUID | None = None,
    dispute_claim_id: UUID | None = None,
    analysis_status: Literal["COMPLETED", "FAILED"] = "COMPLETED",
    financial: ClaimFinancialAnalysis | None = None,
    consistency: ClaimConsistencyResult | None = None,
    remittance: RemittanceReconciliationResult | None = None,
    segmentation: ClaimSegmentationResult | None = None,
    anomaly: AnomalyDetectionResult | None = None,
    expected_snapshot_hash: str | None = None,
    extra_details: dict[str, Any] | None = None,
    lock_timeout_ms: int = 2000,
    business_audit_context: BusinessAuditContext | None = None,
) -> ClaimAnalysis:
    """
    Persist a complete immutable ClaimAnalysis and its ClaimLineAnalysis rows atomically.

    Owns the transaction commit/rollback boundary: rolls back completely on any failure.
    Never modifies A01 source records or recomputes Phase 1/Phase 2 domain metrics.
    """
    if (intake_id is None and dispute_claim_id is None) or (
        intake_id is not None and dispute_claim_id is not None
    ):
        raise ValueError(
            "Exactly one of intake_id or dispute_claim_id must be provided."
        )

    if analysis_status == "COMPLETED":
        if any(
            obj is None
            for obj in (financial, consistency, remittance, segmentation, anomaly)
        ):
            raise ValueError(
                "COMPLETED analysis requires financial, consistency, remittance, "
                "segmentation, and anomaly results."
            )

    if business_audit_context is not None and business_audit_context.audit_committed:
        raise ValueError("Business audit context has already been committed.")

    try:
        db.execute(
            text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'")
        )

        # Acquire ordered locks and build live canonical source snapshot
        if intake_id is not None:
            locked = acquire_locked_staged_source(db, intake_id)
            parent_filter = ClaimAnalysis.intake_id == intake_id
        else:
            assert dispute_claim_id is not None
            locked = acquire_locked_canonical_source(db, dispute_claim_id)
            parent_filter = ClaimAnalysis.dispute_claim_id == dispute_claim_id

        if expected_snapshot_hash is not None and locked.snapshot_hash != expected_snapshot_hash:
            raise StaleSourceConflictError(
                f"Source claim mutated since Phase A snapshot: expected {expected_snapshot_hash}, "
                f"live {locked.snapshot_hash}."
            )

        # The source advisory lock above serializes execution keys per claim.
        # Resolve a replay before allocating a version so concurrent retries
        # return the committed row even if cohort context changed in Phase B.
        idempotency_key = (extra_details or {}).get("idempotency_key")
        if idempotency_key:
            prior = db.execute(
                select(ClaimAnalysis)
                .where(
                    parent_filter,
                    ClaimAnalysis.analysis_details["idempotency_key"].astext
                    == idempotency_key,
                )
                .order_by(ClaimAnalysis.analysis_version.desc())
                .limit(1)
                .with_for_update()
            ).scalar_one_or_none()
            if prior is not None:
                if prior.source_snapshot_hash != locked.snapshot_hash:
                    raise ValueError(
                        "Idempotency-Key was already used for a different source snapshot."
                    )
                if business_audit_context is not None:
                    _record_execution_audit(
                        db, business_audit_context, analysis=prior,
                        source_type=locked.target_type, source_id=locked.claim_id,
                        idempotent=True,
                    )
                db.commit()
                if business_audit_context is not None:
                    business_audit_context.audit_committed = True
                db.refresh(prior)
                return prior

        # Level 5: Lock prior latest row and transition is_latest = TRUE -> FALSE
        prev_latest = db.execute(
            select(ClaimAnalysis)
            .where(parent_filter, ClaimAnalysis.is_latest.is_(True))
            .with_for_update()
        ).scalar_one_or_none()

        max_version = db.execute(
            select(func.coalesce(func.max(ClaimAnalysis.analysis_version), 0)).where(
                parent_filter
            )
        ).scalar_one()

        next_version = int(max_version) + 1

        currency_consistent = (
            consistency.currency_consistent if consistency is not None else True
        )

        if financial is not None and currency_consistent:
            currency = financial.currency
            header_billed = financial.total_billed_header
            header_allowed = financial.total_allowed_header
            header_paid = financial.total_paid_header
            line_total_billed = financial.total_billed_lines
            line_total_allowed = financial.total_allowed_lines
            line_total_paid = financial.total_paid_lines
            eff_billed = financial.billed_amount_effective
            eff_billed_src = financial.billed_amount_source
            eff_allowed = financial.allowed_amount_effective
            eff_allowed_src = financial.allowed_amount_source
            eff_paid = financial.paid_amount_effective
            eff_paid_src = financial.paid_amount_source
            total_disallowed = financial.total_disallowed_calculated
            total_disputed = financial.total_disputed_calculated
            ratio_billed = financial.payment_ratio_billed
            ratio_allowed = financial.payment_ratio_allowed
            data_completeness = financial.data_completeness
        else:
            # Currency mismatch or FAILED run
            currency = None
            header_billed = financial.total_billed_header if financial else None
            header_allowed = financial.total_allowed_header if financial else None
            header_paid = financial.total_paid_header if financial else None
            line_total_billed = None
            line_total_allowed = None
            line_total_paid = None
            eff_billed = None
            eff_billed_src = "UNAVAILABLE"
            eff_allowed = None
            eff_allowed_src = "UNAVAILABLE"
            eff_paid = None
            eff_paid_src = "UNAVAILABLE"
            total_disallowed = (
                financial.total_disallowed_calculated
                if (financial and currency_consistent)
                else None
            )
            total_disputed = (
                financial.total_disputed_calculated
                if (financial and currency_consistent)
                else None
            )
            ratio_billed = None
            ratio_allowed = None
            data_completeness = (
                financial.data_completeness if financial is not None else None
            )

        rem_status, rem_reconciled, rem_adj, rem_delta = _map_remittance_fields(
            remittance
        )

        analysis_row = ClaimAnalysis(
            intake_id=intake_id if locked.target_type == "STAGED" else None,
            dispute_claim_id=(
                dispute_claim_id if locked.target_type == "CANONICAL" else None
            ),
            dispute_id=locked.dispute_id if locked.target_type == "CANONICAL" else None,
            analysis_version=next_version,
            is_latest=True,
            analysis_status=analysis_status,
            source_snapshot=locked.snapshot,
            source_snapshot_canonical=locked.canonical_text,
            source_snapshot_hash=locked.snapshot_hash,
            currency=currency,
            currency_consistent=currency_consistent,
            header_billed_amount=header_billed,
            header_allowed_amount=header_allowed,
            header_paid_amount=header_paid,
            line_total_billed_amount=line_total_billed,
            line_total_allowed_amount=line_total_allowed,
            line_total_paid_amount=line_total_paid,
            effective_billed_amount=eff_billed,
            effective_billed_source=eff_billed_src,
            effective_allowed_amount=eff_allowed,
            effective_allowed_source=eff_allowed_src,
            effective_paid_amount=eff_paid,
            effective_paid_source=eff_paid_src,
            total_disallowed_amount=total_disallowed,
            total_disputed_amount=total_disputed,
            payment_ratio_billed=ratio_billed,
            payment_ratio_allowed=ratio_allowed,
            data_completeness=data_completeness,
            consistency_status=consistency.status if consistency is not None else None,
            remittance_status=rem_status,
            is_remittance_reconciled=rem_reconciled,
            remittance_total_adjustments=rem_adj,
            remittance_unreconciled_delta=rem_delta,
            assigned_segment=segmentation.assigned_segment if segmentation else None,
            segmentation_confidence=segmentation.confidence if segmentation else None,
            segmentation_model_version=segmentation.model_version if segmentation else None,
            is_anomaly=anomaly.is_anomaly if anomaly else False,
            # NOT_EVALUATED / INSUFFICIENT_DATA analyses persist SQL NULL; evaluated analyses
            # persist their computed numeric score (including legitimate 0.0).
            anomaly_score=(
                None
                if (
                    anomaly is None
                    or anomaly.evaluation_status == "NOT_EVALUATED"
                    or anomaly.severity == "INSUFFICIENT_DATA"
                )
                else anomaly.anomaly_score
            ),
            anomaly_severity=anomaly.severity if anomaly else None,
            detection_method=anomaly.detection_method if anomaly else None,
            anomaly_cohort_key=anomaly.cohort_key if anomaly else None,
            anomaly_cohort_size=anomaly.cohort_size if anomaly else None,
            anomaly_model_version=anomaly.model_version if anomaly else None,
            analysis_details=_build_analysis_details(
                financial,
                consistency,
                remittance,
                segmentation,
                anomaly,
                extra_details,
                next_version,
            ),
        )

        candidate_line_values = []
        if financial is not None and financial.lines:
            for line_res in financial.lines:
                src_line_id = locked.line_id_by_number.get(line_res.line_number)
                if src_line_id is None:
                    raise MissingSourceLineError(
                        f"Missing source line for line_number={line_res.line_number} "
                        f"on {locked.target_type} claim {locked.claim_id}."
                    )
                candidate_line_values.append({
                    "intake_line_id": src_line_id if locked.target_type == "STAGED" else None,
                    "line_item_id": src_line_id if locked.target_type == "CANONICAL" else None,
                    "line_number": line_res.line_number,
                    "currency": line_res.currency,
                    "billed_amount": line_res.billed_amount,
                    "allowed_amount": line_res.allowed_amount,
                    "paid_amount": line_res.paid_amount,
                    "disallowed_amount": line_res.disallowed_amount,
                    "disputed_amount": line_res.disputed_amount,
                    "payment_ratio_billed": line_res.payment_ratio_billed,
                    "payment_ratio_allowed": line_res.payment_ratio_allowed,
                    "line_details": {"warnings": list(line_res.warnings)},
                })

        if _is_idempotent_analysis(prev_latest, analysis_row, candidate_line_values):
            if business_audit_context is not None:
                _record_execution_audit(
                    db,
                    business_audit_context,
                    analysis=prev_latest,
                    source_type=locked.target_type,
                    source_id=locked.claim_id,
                    idempotent=True,
                )
            db.commit()
            if business_audit_context is not None:
                business_audit_context.audit_committed = True
            db.refresh(prev_latest)
            return prev_latest

        if prev_latest is not None:
            db.execute(
                update(ClaimAnalysis)
                .where(ClaimAnalysis.analysis_id == prev_latest.analysis_id)
                .values(is_latest=False)
            )

        db.add(analysis_row)
        db.flush()

        # Persist child claim_line_analysis rows atomically
        if financial is not None and financial.lines:
            for line_res in financial.lines:
                src_line_id = locked.line_id_by_number.get(line_res.line_number)
                if src_line_id is None:
                    raise MissingSourceLineError(
                        f"Missing source line for line_number={line_res.line_number} "
                        f"on {locked.target_type} claim {locked.claim_id}."
                    )

                child_row = ClaimLineAnalysis(
                    analysis_id=analysis_row.analysis_id,
                    intake_line_id=(
                        src_line_id if locked.target_type == "STAGED" else None
                    ),
                    line_item_id=(
                        src_line_id if locked.target_type == "CANONICAL" else None
                    ),
                    line_number=line_res.line_number,
                    currency=line_res.currency,
                    billed_amount=line_res.billed_amount,
                    allowed_amount=line_res.allowed_amount,
                    paid_amount=line_res.paid_amount,
                    disallowed_amount=line_res.disallowed_amount,
                    disputed_amount=line_res.disputed_amount,
                    payment_ratio_billed=line_res.payment_ratio_billed,
                    payment_ratio_allowed=line_res.payment_ratio_allowed,
                    line_details={"warnings": list(line_res.warnings)},
                )
                db.add(child_row)

            db.flush()

        if business_audit_context is not None:
            _record_execution_audit(
                db,
                business_audit_context,
                analysis=analysis_row,
                source_type=locked.target_type,
                source_id=locked.claim_id,
                idempotent=False,
            )

        db.commit()
        if business_audit_context is not None:
            business_audit_context.audit_committed = True
        db.refresh(analysis_row)
        return analysis_row

    except Exception:
        db.rollback()
        raise


def _record_execution_audit(
    db: Session,
    context: BusinessAuditContext,
    *,
    analysis: ClaimAnalysis,
    source_type: str,
    source_id: UUID,
    idempotent: bool,
) -> None:
    """Add the execution event before the owning analysis transaction commits."""
    expected_resource_type = (
        BusinessAuditResourceType.STAGED_CLAIM
        if source_type == "STAGED"
        else BusinessAuditResourceType.DISPUTE_CLAIM
        if source_type == "CANONICAL"
        else None
    )
    if (
        expected_resource_type is None
        or context.resource_type != expected_resource_type
        or context.resource_id != source_id
    ):
        raise ValueError("Business audit context does not match the persisted claim source.")

    persisted_status = str(analysis.analysis_status).upper()
    if persisted_status not in {"COMPLETED", "FAILED"}:
        raise ValueError("Persisted analysis has an unsupported status for auditing.")
    outcome = (
        BusinessAuditOutcome.SUCCESS
        if persisted_status == "COMPLETED"
        else BusinessAuditOutcome.FAILURE
    )
    metadata: dict[str, Any] = {
        "analysis_id": analysis.analysis_id,
        "analysis_version": analysis.analysis_version,
        "source_type": source_type,
        "idempotent": idempotent,
    }
    if persisted_status == "FAILED":
        metadata["failure_code"] = "ANALYSIS_PERSISTED_FAILED"

    record_business_audit_event(
        db,
        user_id=context.user_id,
        organization_id=context.organization_id,
        event_type=BusinessAuditEventType.A02_ANALYSIS_EXECUTED,
        resource_type=context.resource_type,
        resource_id=context.resource_id,
        request_id=context.request_id,
        outcome=outcome,
        metadata=metadata,
        request=context.request,
    )


def execute_with_deadlock_retry(
    operation: Callable[[], T],
    *,
    max_retries: int = 3,
    base_delay_seconds: float = 0.05,
    max_delay_seconds: float = 1.0,
) -> T:
    """
    Execute a full Phase A -> B -> C analysis & persistence workflow with retry on SQLSTATE 40P01 / 40001.

    Restarts the entire operation (including fresh MVCC snapshot read) rather than reusing stale state.
    """
    attempt = 0
    while True:
        try:
            return operation()
        except DBAPIError as exc:
            pgcode = getattr(exc.orig, "pgcode", None)
            if pgcode in ("40P01", "40001") and attempt < max_retries:
                cap = min(max_delay_seconds, base_delay_seconds * (2**attempt))
                time.sleep(random.uniform(0.0, cap))
                attempt += 1
                continue
            raise
