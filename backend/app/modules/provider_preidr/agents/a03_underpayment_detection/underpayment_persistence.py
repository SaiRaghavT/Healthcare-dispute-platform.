"""
Result persistence service for Agent A03 - Underpayment Detection.

Responsibilities:
- Persist immutable UnderpaymentAssessment results separately from A02 ClaimAnalysis.
- Persist line-level UnderpaymentFindingRecord child rows atomically.
- Preserve exact A02 analysis provenance (analysis_id, analysis_version, source_snapshot_hash).
- Verify A02 ClaimAnalysis COMPLETED status, version, snapshot hash, and service lines.
- Validate that every finding's analysis_id, analysis_version, and source_snapshot_hash
  strictly match the parent assessment and persisted A02 record.
- Validate currencies strictly: reject malformed codes or monetary findings with missing currency.
- Safely aggregate financial totals: prohibit cross-currency aggregation; set parent total and currency
  to NULL when mixed currencies are present; use Decimal exclusively without currency conversion.
- Resolve authoritative provider organization ownership via resolve_analysis_owner().
- Reject mismatched caller-supplied provider organization IDs.
- Enforce mandatory tenant organization scope across all retrieval operations.
- Implement PostgreSQL transaction-level advisory locking keyed deterministically by analysis_id.
- Lock existing latest assessment rows with row-level locks before evaluating version transitions.
- Track allocated finding primary keys across historical records AND within the incoming batch to prevent
  duplicate primary-key collisions.
- Preserve domain finding identities via domain identity tracking in evidence references when persistence
  UUID substitution occurs.
- Include all material assessment fields (including parent currency, total, finding details, structured evidence,
  PUF reference signals, and limitations) in deterministic canonical JSON fingerprinting.
- Implement project-specific canonical JSON serialization (RFC 8785-aligned) that preserves exact Decimal values
  without rounding or float precision loss.
- Verify that reference signals are strictly non-authoritative and reject any authoritative reference signal flags.
- Handle duplicate invocations idempotently by returning the active latest assessment.
- Increment assessment_version and transition prior active records (is_latest=False) when material evidence changes.
- Execute within SQLAlchemy savepoints (begin_nested) without prematurely committing or rolling back caller work.
- Explicitly document SQLAlchemy's pre-savepoint autoflush behavior and handle failures consistently.
- Never modify A02 ClaimAnalysis or ClaimLineAnalysis records.
- Never promote non-contractual CMS PUF reference signals into contractual evidence.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import math
from typing import Any
from uuid import UUID
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.modules.provider_preidr.models.analysis import (
    ClaimAnalysis,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    UnderpaymentAssessment,
    UnderpaymentFindingRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    UnderpaymentAssessmentResponse,
    UnderpaymentFinding,
    UnderpaymentFindingType,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import (
    ClaimOwnerNotFoundError,
    ClaimOwnerValidationError,
    resolve_analysis_owner,
)


class UnderpaymentPersistenceError(Exception):
    """Base exception for A03 Underpayment Assessment persistence errors."""


class UnderpaymentAnalysisNotFoundError(UnderpaymentPersistenceError):
    """Raised when the target A02 ClaimAnalysis record does not exist."""


class UnderpaymentProvenanceError(UnderpaymentPersistenceError):
    """Raised when A02 analysis version, snapshot hash, status, lines, or finding provenance mismatch."""


class TenantIsolationError(UnderpaymentPersistenceError):
    """Base exception for multi-tenant boundary violations."""


class TenantMismatchError(TenantIsolationError):
    """Raised when caller-supplied organization ID conflicts with authoritative A02 ownership."""


class TenantResolutionError(TenantIsolationError):
    """Raised when authoritative provider organization cannot be verified from A02 sources."""


# ============================================================================
# CANONICAL SERIALIZATION & FINGERPRINTING (RFC 8785-ALIGNED)
# ============================================================================

def _normalize_for_canonical_json(value: Any) -> Any:
    """Normalize values for deterministic canonical JSON serialization."""

    if value is None or isinstance(value, (bool, str, int)):
        return value

    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(
                f"Non-finite float not permitted in canonical JSON: {value}"
            )
        return value

    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(
                f"Non-finite Decimal not permitted in canonical JSON: {value}"
            )
        return format(value, "f")

    if isinstance(value, UUID):
        return str(value)

    if isinstance(value, datetime):
        return value.isoformat()

    if isinstance(value, date):
        return value.isoformat()

    if hasattr(value, "value"):
        return str(value.value)

    if isinstance(value, dict):
        return {
            str(k): _normalize_for_canonical_json(v)
            for k, v in value.items()
        }

    if isinstance(value, (set, frozenset)):
        normalized_items = [
            _normalize_for_canonical_json(item)
            for item in value
        ]
        return sorted(
            normalized_items,
            key=_serialize_canonical_json,
        )

    if isinstance(value, (list, tuple)):
        return [
            _normalize_for_canonical_json(item)
            for item in value
        ]

    return str(value)


def _format_canonical_number(num: int | float) -> str:
    """Format finite numbers using shortest representation without exponents for standard integers."""
    if isinstance(num, bool):
        return "true" if num else "false"
    if isinstance(num, int):
        return str(num)
    if not math.isfinite(num):
        raise ValueError(f"Non-finite float cannot be serialized in canonical JSON: {num}")
    if num == 0.0:
        return "0"
    if num.is_integer() and abs(num) < 1e21:
        return str(int(num))
    return json.dumps(num)


def _serialize_canonical_json(node: Any) -> str:
    """
    Serialize normalized data following deterministic canonical JSON rules (RFC 8785-aligned).

    Rules:
    - Object keys sorted in lexicographical order by UTF-16 code units.
    - No whitespace between tokens (compact separators).
    - UTF-8 unescaped strings unless required by RFC 8259.
    - Exact Decimal strings preserved without floating-point conversion.
    """
    if node is None:
        return "null"
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, (int, float)):
        return _format_canonical_number(node)
    if isinstance(node, str):
        return json.dumps(node, ensure_ascii=False)
    if isinstance(node, list):
        return "[" + ",".join(_serialize_canonical_json(item) for item in node) + "]"
    if isinstance(node, dict):
        sorted_items = sorted(node.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        members = [
            f"{json.dumps(k, ensure_ascii=False)}:{_serialize_canonical_json(v)}"
            for k, v in sorted_items
        ]
        return "{" + ",".join(members) + "}"
    raise TypeError(f"Unsupported type for canonical JSON serialization: {type(node)!r}")


def _canonicalize_evidence_reference(ref: Any) -> Any:
    """
    Canonicalize a single evidence reference.

    If the reference is a string containing JSON (starts with { or [),
    it is parsed, normalized recursively, and canonicalized to guarantee
    that nested structured references are deterministically formatted.
    """
    if isinstance(ref, str):
        trimmed = ref.strip()
        if (trimmed.startswith("{") and trimmed.endswith("}")) or (
            trimmed.startswith("[") and trimmed.endswith("]")
        ):
            try:
                parsed = json.loads(trimmed)
                return _normalize_for_canonical_json(parsed)
            except Exception:
                return trimmed
        return trimmed
    return _normalize_for_canonical_json(ref)


def _canonical_sort_key(value: Any) -> str:
    """Return a stable canonical key for deterministic ordering of structured values."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return _serialize_canonical_json(_normalize_for_canonical_json(value))


def _filter_evidence_references_for_fingerprint(refs: Any) -> list[str]:
    """
    Sort and serialize evidence references for fingerprinting.

    Internal domain identity tags added during persistence collision handling
    are filtered out so that fingerprints remain identical before and after persistence.
    """
    if not refs:
        return []
    filtered = []
    for ref in refs:
        if isinstance(ref, str) and ref.startswith("domain_finding_id:"):
            continue
        if isinstance(ref, dict) and "domain_finding_id" in ref and len(ref) == 1:
            continue
        canon_item = _canonicalize_evidence_reference(ref)
        filtered.append(_serialize_canonical_json(canon_item))
    filtered.sort()
    return filtered


def _extract_domain_finding_id(
    finding: Any,
) -> str:
    """Extract domain finding identity from evidence references or fallback to persistence finding_id."""
    for ref in getattr(finding, "evidence_references", None) or []:
        if isinstance(ref, str) and ref.startswith("domain_finding_id:"):
            return ref.split(":", 1)[1]
        if isinstance(ref, dict) and "domain_finding_id" in ref:
            return str(ref["domain_finding_id"])
    return str(finding.finding_id)


def _format_decimal_exact(val: Decimal | str | None) -> str | None:
    """Format Decimal exactly without rounding or truncating digits."""
    if val is None:
        return None
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"Non-finite Decimal cannot be fingerprinted: {val}")
        return format(val, "f")
    try:
        dec = Decimal(str(val))
        if not dec.is_finite():
            raise ValueError(f"Non-finite Decimal cannot be fingerprinted: {val}")
        return format(dec, "f")
    except Exception as exc:
        raise ValueError(f"Invalid Decimal value: {val}") from exc


def _finding_fingerprint_payload(
    finding: Any,
    *,
    domain_finding_id: str,
) -> dict[str, Any]:
    """Build the identical fingerprint representation for domain and ORM findings."""
    finding_type = finding.finding_type
    if hasattr(finding_type, "value"):
        finding_type = finding_type.value

    confidence = finding.evidence_confidence
    if hasattr(confidence, "value"):
        confidence = confidence.value

    return {
        "domain_finding_id": str(domain_finding_id),
        "line_number": finding.line_number,
        "finding_type": str(finding_type),
        "evidence_confidence": str(confidence),
        "benchmark_id": (
            str(finding.benchmark_id)
            if finding.benchmark_id is not None
            else None
        ),
        "benchmark_version": finding.benchmark_version,
        "currency": finding.currency,
        "expected_allowed_amount": _format_decimal_exact(
            finding.expected_allowed_amount
        ),
        "actual_allowed_amount": _format_decimal_exact(
            finding.actual_allowed_amount
        ),
        "actual_paid_amount": _format_decimal_exact(
            finding.actual_paid_amount
        ),
        "potential_underpayment_amount": _format_decimal_exact(
            finding.potential_underpayment_amount
        ),
        "explanation": finding.explanation,
        "evidence_references": _filter_evidence_references_for_fingerprint(
            getattr(finding, "evidence_references", None) or []
        ),
        "requires_human_review": bool(finding.requires_human_review),
    }


def _reference_signal_fingerprint_payload(signal: Any) -> dict[str, Any]:
    """Build the identical fingerprint representation for domain and ORM reference signals."""
    if isinstance(signal, dict):
        ref_type = signal.get("reference_type")
        if hasattr(ref_type, "value"):
            ref_type = ref_type.value
        return {
            "reference_id": str(signal.get("reference_id", "")),
            "reference_type": str(ref_type or ""),
            "service_code": signal.get("service_code"),
            "geography": signal.get("geography"),
            "currency": signal.get("currency"),
            "reference_amount": _format_decimal_exact(signal.get("reference_amount")),
            "reference_period_start": (
                signal.get("reference_period_start").isoformat()
                if hasattr(signal.get("reference_period_start"), "isoformat")
                else (str(signal["reference_period_start"]) if signal.get("reference_period_start") else None)
            ),
            "reference_period_end": (
                signal.get("reference_period_end").isoformat()
                if hasattr(signal.get("reference_period_end"), "isoformat")
                else (str(signal["reference_period_end"]) if signal.get("reference_period_end") else None)
            ),
            "source_description": signal.get("source_description", ""),
            "is_authoritative_contractual_evidence": bool(
                signal.get("is_authoritative_contractual_evidence", False)
            ),
        }

    ref_type = signal.reference_type
    if hasattr(ref_type, "value"):
        ref_type = ref_type.value

    return {
        "reference_id": str(signal.reference_id),
        "reference_type": str(ref_type),
        "service_code": signal.service_code,
        "geography": signal.geography,
        "currency": signal.currency,
        "reference_amount": _format_decimal_exact(signal.reference_amount),
        "reference_period_start": (
            signal.reference_period_start.isoformat()
            if signal.reference_period_start
            else None
        ),
        "reference_period_end": (
            signal.reference_period_end.isoformat()
            if signal.reference_period_end
            else None
        ),
        "source_description": signal.source_description or "",
        "is_authoritative_contractual_evidence": bool(signal.is_authoritative_contractual_evidence),
    }


def _finding_sort_key(payload_dict: dict[str, Any]) -> tuple[Any, ...]:
    """
    Deterministic sort key for finding fingerprint payloads.
    Uses canonical JSON serialization as a tie-breaker so ordering is fully deterministic
    even when business keys are identical.
    """
    return (
        payload_dict["line_number"] if payload_dict["line_number"] is not None else -1,
        payload_dict["finding_type"],
        payload_dict["benchmark_id"] or "",
        payload_dict["explanation"] or "",
        _serialize_canonical_json(_normalize_for_canonical_json(payload_dict)),
    )


def _reference_signal_sort_key(payload_dict: dict[str, Any]) -> tuple[Any, ...]:
    """
    Deterministic sort key for reference signal fingerprint payloads.
    Uses canonical JSON serialization as a tie-breaker.
    """
    return (
        payload_dict["reference_type"],
        payload_dict["service_code"] or "",
        payload_dict["reference_id"],
        _serialize_canonical_json(_normalize_for_canonical_json(payload_dict)),
    )


MAX_NUMERIC_18_2_MAGNITUDE = Decimal("10000000000000000")  # 10^16


def _validate_monetary_decimal(
    value: Decimal | None,
    *,
    field_name: str,
    finding_id: UUID | None = None,
) -> None:
    """
    Validate a monetary Decimal value against database Numeric(18,2) precision and scale.

    Rules:
    - Must be a finite Decimal (or None).
    - Scale: at most 2 fractional digits. Values with more than 2 fractional digits
      (e.g., Decimal("180.005") with exponent < -2) are rejected explicitly.
      Silent rounding or truncation is strictly prohibited.
    - Precision: at most 18 total digits with at most 16 integer digits.
      Absolute value must be strictly less than 10^16 (i.e. <= 9999999999999999.99).
      Values exceeding this magnitude are rejected explicitly.
    """
    if value is None:
        return
    if not isinstance(value, Decimal):
        try:
            value = Decimal(str(value))
        except Exception as exc:
            raise UnderpaymentProvenanceError(
                f"Monetary field '{field_name}' must be a Decimal: {value}"
            ) from exc

    if not value.is_finite():
        raise UnderpaymentProvenanceError(
            f"Monetary field '{field_name}' must be finite: {value}"
        )

    tup = value.as_tuple()
    if tup.exponent < -2:
        ctx = f" on finding {finding_id}" if finding_id else ""
        raise UnderpaymentProvenanceError(
            f"Monetary field '{field_name}'{ctx} has unsupported scale: "
            f"value {value} has more than 2 fractional digits (scale cannot exceed 2 for Numeric(18,2))."
        )

    if abs(value) >= MAX_NUMERIC_18_2_MAGNITUDE:
        ctx = f" on finding {finding_id}" if finding_id else ""
        raise UnderpaymentProvenanceError(
            f"Monetary field '{field_name}'{ctx} exceeds Numeric(18,2) precision: "
            f"value {value} exceeds maximum supported magnitude (< 10^16)."
        )


def _validate_finding_monetary_decimals(
    findings: Iterable[UnderpaymentFinding],
) -> None:
    """Validate all monetary Decimals across findings against Numeric(18,2) scale and precision."""
    for f in findings:
        _validate_monetary_decimal(
            f.expected_allowed_amount,
            field_name="expected_allowed_amount",
            finding_id=f.finding_id,
        )
        _validate_monetary_decimal(
            f.actual_allowed_amount,
            field_name="actual_allowed_amount",
            finding_id=f.finding_id,
        )
        _validate_monetary_decimal(
            f.actual_paid_amount,
            field_name="actual_paid_amount",
            finding_id=f.finding_id,
        )
        _validate_monetary_decimal(
            f.potential_underpayment_amount,
            field_name="potential_underpayment_amount",
            finding_id=f.finding_id,
        )


def _validate_finding_currencies(findings: Iterable[UnderpaymentFinding]) -> None:
    """
    Validate currency-code syntax and monetary currency presence.

    This performs syntax validation only (three uppercase ASCII letters); it does
    not claim that a code is currently assigned by ISO 4217.
    Any finding with monetary amounts must declare a currency.
    """
    for f in findings:
        monetary_values = [
            f.expected_allowed_amount,
            f.actual_allowed_amount,
            f.actual_paid_amount,
            f.potential_underpayment_amount,
        ]
        has_monetary = any(v is not None for v in monetary_values)

        if has_monetary and f.currency is None:
            raise UnderpaymentProvenanceError(
                f"Finding {f.finding_id} declares monetary amounts but has no currency."
            )

        if f.currency is not None:
            if (
                not isinstance(f.currency, str)
                or len(f.currency) != 3
                or not f.currency.isupper()
                or not f.currency.isascii()
                or not f.currency.isalpha()
            ):
                raise UnderpaymentProvenanceError(
                    f"Finding {f.finding_id} has invalid currency code '{f.currency}'. "
                    "Currencies must be 3 uppercase ASCII letters (e.g., 'USD')."
                )


def _validate_reference_signals(signals: Iterable[Any]) -> None:
    """
    Validate that reference signals are strictly non-authoritative.

    CMS PUF and all other reference benchmark signals are non-binding reference signals.
    Flagging any reference signal as authoritative contractual evidence is strictly forbidden
    and rejected with UnderpaymentProvenanceError.
    """
    for s in signals:
        is_auth = (
            s.is_authoritative_contractual_evidence
            if hasattr(s, "is_authoritative_contractual_evidence")
            else (s.get("is_authoritative_contractual_evidence") if isinstance(s, dict) else False)
        )
        if is_auth:
            ref_id = (
                getattr(s, "reference_id", None)
                or (s.get("reference_id") if isinstance(s, dict) else "")
            )
            raise UnderpaymentProvenanceError(
                f"Reference signal '{ref_id}' cannot be marked as authoritative contractual evidence. "
                "Non-contractual signals must have is_authoritative_contractual_evidence=False."
            )


def _aggregate_assessment_currency_and_total(
    findings: Iterable[UnderpaymentFinding | UnderpaymentFindingRecord],
) -> tuple[str | None, Decimal | None]:
    """
    Aggregate assessment currency and potential underpayment total safely.

    Rules:
    - Never convert currencies.
    - If findings declare multiple different currencies, cross-currency aggregation is prohibited:
      returns (None, None).
    - If all findings with underpayment amounts declare the same currency, returns (currency, total).
    - If no underpayment amounts are present, returns (currency, Decimal('0.00')) if currency exists,
      or (None, None) if no currency exists.
    - Total is validated against Numeric(18,2) precision and scale.
    """
    observed_currencies: set[str] = set()
    for f in findings:
        if f.currency:
            observed_currencies.add(f.currency)

    if len(observed_currencies) > 1:
        # Cross-currency aggregation prohibited
        return None, None

    if len(observed_currencies) == 1:
        currency = next(iter(observed_currencies))
        underpayment_amounts = [
            f.potential_underpayment_amount
            for f in findings
            if f.potential_underpayment_amount is not None
        ]
        if underpayment_amounts:
            total = Decimal("0.00")
            for amt in underpayment_amounts:
                if not isinstance(amt, Decimal):
                    amt = Decimal(str(amt))
                total += amt
            _validate_monetary_decimal(total, field_name="total_potential_underpayment")
            return currency, total
        return currency, Decimal("0.00")

    return None, None


def compute_underpayment_assessment_fingerprint(
    assessment_response: UnderpaymentAssessmentResponse,
    *,
    engine_version: str = "1.0.0",
) -> str:
    """
    Compute deterministic SHA-256 fingerprint over all material assessment fields,
    parent currency and total, findings, benchmark evidence, PUF references, and limitations.

    Excludes execution timestamps (assessed_at, created_at) and database
    bookkeeping fields (assessment_id, assessment_version, is_latest).
    Preserves exact Decimal representations without truncation or rounding.
    """
    _validate_finding_currencies(assessment_response.findings)
    _validate_finding_monetary_decimals(assessment_response.findings)
    _validate_reference_signals(assessment_response.reference_signals)
    currency, total_potential_underpayment = _aggregate_assessment_currency_and_total(
        assessment_response.findings
    )

    # Sort findings deterministically with canonical tie-breaker
    findings_list = sorted(
        [
            _finding_fingerprint_payload(
                f,
                domain_finding_id=_extract_domain_finding_id(f),
            )
            for f in assessment_response.findings
        ],
        key=_finding_sort_key,
    )

    # Sort reference signals deterministically with canonical tie-breaker
    reference_signals_list = sorted(
        [
            _reference_signal_fingerprint_payload(s)
            for s in assessment_response.reference_signals
        ],
        key=_reference_signal_sort_key,
    )

    finding_counts = {
        UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT.value: 0,
        UnderpaymentFindingType.PAYMENT_VARIANCE.value: 0,
        UnderpaymentFindingType.INSUFFICIENT_EVIDENCE.value: 0,
    }
    for f in assessment_response.findings:
        ft = (
            f.finding_type.value
            if hasattr(f.finding_type, "value")
            else str(f.finding_type)
        )
        finding_counts[ft] = finding_counts.get(ft, 0) + 1

    payload = {
        "analysis_id": str(assessment_response.analysis_id),
        "analysis_version": int(assessment_response.analysis_version),
        "source_snapshot_hash": str(assessment_response.source_snapshot_hash),
        "assessment_status": (
            assessment_response.status.value
            if hasattr(assessment_response.status, "value")
            else str(assessment_response.status)
        ),
        "currency": currency,
        "total_potential_underpayment": _format_decimal_exact(total_potential_underpayment),
        "summary": assessment_response.summary,
        "federal_idr_eligibility_assessed": assessment_response.federal_idr_eligibility_assessed,
        "engine_version": str(engine_version),
        "findings": findings_list,
        "reference_signals": reference_signals_list,
        "limitations": sorted(list(assessment_response.limitations)),
        "finding_counts": finding_counts,
    }

    normalized = _normalize_for_canonical_json(payload)
    canonical_text = _serialize_canonical_json(normalized)
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def _compute_fingerprint_from_persisted_row(assessment_row: UnderpaymentAssessment) -> str:
    """Reconstruct canonical fingerprint directly from persisted database row and child findings."""
    _validate_reference_signals(assessment_row.reference_signals or [])

    # Sort findings deterministically with canonical tie-breaker
    findings_list = sorted(
        [
            _finding_fingerprint_payload(
                f,
                domain_finding_id=_extract_domain_finding_id(f),
            )
            for f in (assessment_row.findings or [])
        ],
        key=_finding_sort_key,
    )

    # Sort reference signals deterministically with canonical tie-breaker
    reference_signals_list = sorted(
        [
            _reference_signal_fingerprint_payload(s)
            for s in (assessment_row.reference_signals or [])
        ],
        key=_reference_signal_sort_key,
    )

    engine_version = "1.0.0"
    if assessment_row.assessment_details and "engine_version" in assessment_row.assessment_details:
        engine_version = str(assessment_row.assessment_details["engine_version"])

    payload = {
        "analysis_id": str(assessment_row.analysis_id),
        "analysis_version": int(assessment_row.analysis_version),
        "source_snapshot_hash": str(assessment_row.source_snapshot_hash),
        "assessment_status": str(assessment_row.assessment_status),
        "currency": assessment_row.currency,
        "total_potential_underpayment": _format_decimal_exact(assessment_row.total_potential_underpayment),
        "summary": assessment_row.summary,
        "federal_idr_eligibility_assessed": assessment_row.federal_idr_eligibility_assessed,
        "engine_version": engine_version,
        "findings": findings_list,
        "reference_signals": reference_signals_list,
        "limitations": sorted(list(assessment_row.limitations or [])),
        "finding_counts": assessment_row.finding_counts or {},
    }

    normalized = _normalize_for_canonical_json(payload)
    canonical_text = _serialize_canonical_json(normalized)
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def _extract_fingerprint_from_row(assessment_row: UnderpaymentAssessment) -> str:
    """Recompute persisted content and verify any stored fingerprint against it."""
    computed = _compute_fingerprint_from_persisted_row(assessment_row)
    if getattr(assessment_row, "analysis_kind", "LEGACY") == "CANONICAL_CLAIM":
        provenance = {key: assessment_row.assessment_details[key] for key in (
            "analysis_kind", "service_line_source_references", "contractual_benchmark_sources")}
        computed = hashlib.sha256((computed + _serialize_canonical_json(
            _normalize_for_canonical_json(provenance))).encode()).hexdigest()
    stored = None
    if assessment_row.assessment_details:
        stored = assessment_row.assessment_details.get("fingerprint")
    if stored is not None and str(stored) != computed:
        raise UnderpaymentPersistenceError(
            "Stored A03 assessment fingerprint does not match the persisted assessment content."
        )
    return computed


# ============================================================================
# CONCURRENCY & LOCKING
# ============================================================================

def _acquire_analysis_advisory_lock(db: Session, analysis_id: UUID) -> None:
    """
    Acquire a PostgreSQL transaction-scoped advisory lock derived deterministically
    from the analysis_id UUID.

    pg_advisory_xact_lock(bigint) holds until the current transaction commits or rolls back.
    Non-PostgreSQL dialects (such as SQLite in test harnesses) are gracefully skipped.
    """
    if db.bind and db.bind.dialect.name == "postgresql":
        lock_bytes = hashlib.sha256(
            b"a03_underpayment_assessment:" + analysis_id.bytes
        ).digest()[:8]
        lock_key = int.from_bytes(lock_bytes, byteorder="big", signed=True)
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": lock_key},
        )


# ============================================================================
# RESULT PERSISTENCE SERVICE
# ============================================================================

def persist_underpayment_assessment(
    db: Session,
    *,
    assessment_response: UnderpaymentAssessmentResponse,
    provider_organization_id: UUID | None = None,
    engine_version: str = "1.0.0",
    analysis_kind: str = "LEGACY",
) -> tuple[UnderpaymentAssessment, bool]:
    """
    Persist an immutable UnderpaymentAssessment and its child finding records atomically.

    Transaction & Savepoint Behavior:
    - Wraps operations in a nested transaction (savepoint via db.begin_nested()).
    - IMPORTANT: In SQLAlchemy, entering db.begin_nested() triggers an autoflush of any
      pending modifications in the session prior to establishing the savepoint. Callers
      must ensure session state is coherent before calling this function.
    - If persistence fails, only the savepoint is rolled back (ROLLBACK TO SAVEPOINT),
      preserving caller operations in the outer transaction without premature commit/rollback.
    - Idempotent duplicate invocations return (existing_assessment, True) without database writes.
    - When evidence changes, increments assessment_version and transitions prior active records
      to is_latest=False.
    - Verifies parent A02 status and ensures every finding's provenance matches parent A02 analysis.
    - Validates currencies strictly and rejects malformed codes or missing currencies on monetary lines.
    - Tracks finding UUIDs across existing records AND within the incoming batch to prevent duplicate PKs.
    - Preserves domain finding identity in evidence references when persistence UUID substitution occurs.
    - Enforces that reference signals must be strictly non-authoritative.

    Args:
        db: Active SQLAlchemy database session.
        assessment_response: Complete assessment response from A03 underpayment detection.
        provider_organization_id: Optional caller-supplied provider organization ID.
            If provided, must match authoritative provider ownership resolved from A02.
        engine_version: Rules engine version string.

    Returns:
        tuple[UnderpaymentAssessment, bool]:
            - (existing_assessment, True) if an idempotent duplicate was detected.
            - (new_assessment, False) if a new assessment version was created and persisted.

    Raises:
        UnderpaymentAnalysisNotFoundError: If A02 ClaimAnalysis does not exist.
        UnderpaymentProvenanceError: If A02 version, snapshot hash, status, lines, currencies, or provenance mismatch.
        TenantResolutionError: If authoritative provider organization cannot be verified from A02.
        TenantMismatchError: If caller-supplied provider_organization_id contradicts A02 ownership.
        UnderpaymentPersistenceError: On database or integrity constraint errors.
    """
    if not isinstance(assessment_response, UnderpaymentAssessmentResponse):
        raise ValueError(
            "assessment_response must be an instance of UnderpaymentAssessmentResponse."
        )

    analysis_id = assessment_response.analysis_id

    # Execute inside a savepoint so that persistence failures rollback only this operation
    with db.begin_nested():
        # 1. Verify A02 ClaimAnalysis existence and provenance
        if analysis_kind == "CANONICAL_CLAIM":
            from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import get_independent_snapshot
            try:
                analysis_row = get_independent_snapshot(db, analysis_id)
            except (ValueError, KeyError, TypeError) as exc:
                raise UnderpaymentProvenanceError("Invalid independent snapshot") from exc
        elif analysis_kind == "LEGACY":
            analysis_row = db.execute(
                select(ClaimAnalysis)
                .options(selectinload(ClaimAnalysis.lines))
                .where(ClaimAnalysis.analysis_id == analysis_id)
            ).scalar_one_or_none()
        else:
            raise UnderpaymentProvenanceError("Unknown analysis storage kind")

        if analysis_row is None:
            raise UnderpaymentAnalysisNotFoundError(
                f"A02 ClaimAnalysis record '{analysis_id}' was not found."
            )

        if analysis_row.analysis_status != "COMPLETED":
            raise UnderpaymentProvenanceError(
                f"A02 ClaimAnalysis '{analysis_id}' status is '{analysis_row.analysis_status}'. "
                "Underpayment assessment persistence requires a COMPLETED analysis."
            )

        if analysis_row.analysis_version != assessment_response.analysis_version:
            raise UnderpaymentProvenanceError(
                f"A02 analysis_version mismatch: persisted analysis is version {analysis_row.analysis_version}, "
                f"but assessment response references version {assessment_response.analysis_version}."
            )

        if analysis_row.source_snapshot_hash != assessment_response.source_snapshot_hash:
            raise UnderpaymentProvenanceError(
                f"A02 source_snapshot_hash mismatch: persisted analysis hash is "
                f"'{analysis_row.source_snapshot_hash}', but assessment response references "
                f"'{assessment_response.source_snapshot_hash}'."
            )

        persisted_line_numbers = {
            line.line_number for line in (analysis_row.lines or [])
        }

        # Validate every finding's provenance against parent assessment and persisted A02 record
        for finding in assessment_response.findings:
            if finding.analysis_id != analysis_id:
                raise UnderpaymentProvenanceError(
                    f"Finding {finding.finding_id} analysis_id '{finding.analysis_id}' does not match "
                    f"assessment/persisted A02 analysis_id '{analysis_id}'."
                )
            if finding.analysis_version != assessment_response.analysis_version:
                raise UnderpaymentProvenanceError(
                    f"Finding {finding.finding_id} analysis_version {finding.analysis_version} does not match "
                    f"assessment/persisted A02 analysis_version {assessment_response.analysis_version}."
                )
            if finding.source_snapshot_hash != assessment_response.source_snapshot_hash:
                raise UnderpaymentProvenanceError(
                    f"Finding {finding.finding_id} source_snapshot_hash '{finding.source_snapshot_hash}' does not match "
                    f"assessment/persisted A02 source_snapshot_hash '{assessment_response.source_snapshot_hash}'."
                )
            if (
                finding.line_number is not None
                and finding.line_number not in persisted_line_numbers
            ):
                raise UnderpaymentProvenanceError(
                    f"Finding {finding.finding_id} references line_number={finding.line_number}, "
                    f"which does not exist in A02 ClaimAnalysis '{analysis_id}' lines: "
                    f"{sorted(persisted_line_numbers)}."
                )

        if assessment_response.federal_idr_eligibility_assessed:
            raise UnderpaymentProvenanceError(
                "A03 must not assess Federal IDR eligibility. "
                "That responsibility belongs strictly to Agent A05."
            )

        # Validate finding currencies strictly
        _validate_finding_currencies(assessment_response.findings)

        # Validate finding monetary decimals against Numeric(18,2) precision and scale
        _validate_finding_monetary_decimals(assessment_response.findings)

        # Validate that reference signals are non-authoritative
        _validate_reference_signals(assessment_response.reference_signals)

        # 2. Resolve authoritative provider organization ownership from A02
        try:
            if analysis_kind == "CANONICAL_CLAIM":
                from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import resolve_independent_owner
                try:
                    authoritative_provider_org_id = resolve_independent_owner(db, analysis_id)
                except LookupError as exc:
                    raise ClaimOwnerNotFoundError("Independent owner not found") from exc
            else:
                authoritative_provider_org_id = resolve_analysis_owner(db, analysis_id=analysis_id)
        except ClaimOwnerNotFoundError as exc:
            raise TenantResolutionError(
                f"Authoritative provider organization for analysis '{analysis_id}' was not found."
            ) from exc
        except ClaimOwnerValidationError as exc:
            raise TenantResolutionError(
                f"Authoritative provider organization for analysis '{analysis_id}' "
                f"could not be established: {exc}"
            ) from exc

        if provider_organization_id is not None:
            if not isinstance(provider_organization_id, UUID):
                try:
                    provider_organization_id = UUID(str(provider_organization_id))
                except ValueError as exc:
                    raise TenantMismatchError(
                        f"Caller-supplied provider_organization_id '{provider_organization_id}' "
                        "is not a valid UUID."
                    ) from exc

            if provider_organization_id != authoritative_provider_org_id:
                raise TenantMismatchError(
                    f"Caller-supplied provider_organization_id '{provider_organization_id}' "
                    f"does not match authoritative A02 claim owner '{authoritative_provider_org_id}'."
                )
        else:
            provider_organization_id = authoritative_provider_org_id

        # 3. Concurrency Protection: Acquire PostgreSQL advisory lock on analysis_id
        _acquire_analysis_advisory_lock(db, analysis_id)

        # 4. Lock and retrieve current active latest assessment row
        prev_latest = db.execute(
            select(UnderpaymentAssessment)
            .options(selectinload(UnderpaymentAssessment.findings))
            .where(
                UnderpaymentAssessment.analysis_id == analysis_id,
                UnderpaymentAssessment.is_latest.is_(True),
            )
            .with_for_update()
        ).scalar_one_or_none()

        # 5. Compute deterministic candidate fingerprint
        candidate_fingerprint = compute_underpayment_assessment_fingerprint(
            assessment_response,
            engine_version=engine_version,
        )
        independent_provenance = {}
        if analysis_kind == "CANONICAL_CLAIM":
            from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import validate_a02_evidence
            from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.service_line_evidence_adapter import adapt_service_line_evidence
            from backend.app.modules.provider_preidr.models.underpayment import ContractualBenchmarkRecord
            adapted = adapt_service_line_evidence(analysis_row, validate_a02_evidence(analysis_row))
            benchmarks = []
            keys = sorted({(f.benchmark_id, f.benchmark_version) for f in assessment_response.findings if f.benchmark_id})
            for key in keys:
                benchmark = db.get(ContractualBenchmarkRecord, key, with_for_update={"read": True})
                if benchmark is None or benchmark.verification_status != "VERIFIED":
                    raise UnderpaymentProvenanceError("The referenced verified benchmark is unavailable")
                if any(f.expected_allowed_amount != benchmark.expected_allowed_amount for f in assessment_response.findings
                       if (f.benchmark_id, f.benchmark_version) == key):
                    raise UnderpaymentProvenanceError("Contractual benchmark changed during assessment")
                benchmarks.append({"benchmark_id": str(key[0]), "benchmark_version": key[1],
                    "source_document_id": str(benchmark.source_document_id),
                    "source_document_hash": benchmark.source_document_hash})
            independent_provenance = {"analysis_kind": analysis_kind,
                "service_line_source_references": list(adapted.source_references),
                "contractual_benchmark_sources": benchmarks}
            candidate_fingerprint = hashlib.sha256((candidate_fingerprint + _serialize_canonical_json(
                _normalize_for_canonical_json(independent_provenance))).encode()).hexdigest()

        # 6. Check Idempotency against active latest
        if prev_latest is not None:
            prev_fingerprint = _extract_fingerprint_from_row(prev_latest)
            if prev_fingerprint == candidate_fingerprint:
                # Idempotent duplicate detected: return active record without inserting duplicate
                return prev_latest, True

        # 7. Determine the next version from ALL historical records. This also
        # repairs the no-latest-but-history-exists case without reusing version 1.
        max_version = db.execute(
            select(
                func.coalesce(func.max(UnderpaymentAssessment.assessment_version), 0)
            ).where(UnderpaymentAssessment.analysis_id == analysis_id)
        ).scalar_one()
        if prev_latest is not None:
            prev_latest.is_latest = False
        next_version = int(max_version) + 1

        # 8. Currency and Underpayment Financial Aggregation
        currency, total_underpayment = _aggregate_assessment_currency_and_total(
            assessment_response.findings
        )

        # 9. Finding Counts
        finding_counts = {
            UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT.value: 0,
            UnderpaymentFindingType.PAYMENT_VARIANCE.value: 0,
            UnderpaymentFindingType.INSUFFICIENT_EVIDENCE.value: 0,
        }
        for f in assessment_response.findings:
            ft = (
                f.finding_type.value
                if hasattr(f.finding_type, "value")
                else str(f.finding_type)
            )
            finding_counts[ft] = finding_counts.get(ft, 0) + 1

        status_str = (
            assessment_response.status.value
            if hasattr(assessment_response.status, "value")
            else str(assessment_response.status)
        )

        # 10. Historical Identity Check for Assessment UUID
        target_assessment_id = assessment_response.assessment_id
        existing_assessment = db.scalars(
            select(UnderpaymentAssessment.assessment_id).where(
                UnderpaymentAssessment.assessment_id == target_assessment_id
            )
        ).first()

        if existing_assessment is not None:
            target_assessment_id = uuid.uuid4()

        # Check against ALL historical findings across all assessments
        candidate_finding_ids = [f.finding_id for f in assessment_response.findings]
        existing_finding_ids: set[UUID] = set()
        if candidate_finding_ids:
            existing_finding_ids = set(
                db.scalars(
                    select(UnderpaymentFindingRecord.finding_id).where(
                        UnderpaymentFindingRecord.finding_id.in_(candidate_finding_ids)
                    )
                ).all()
            )

        # Track allocated finding IDs within this transaction batch to prevent duplicate PKs
        allocated_finding_ids: set[UUID] = set(existing_finding_ids)

        new_assessment = UnderpaymentAssessment(
            assessment_id=target_assessment_id,
            analysis_id=analysis_id,
            analysis_kind=analysis_kind,
            legacy_analysis_id=analysis_id if analysis_kind == "LEGACY" else None,
            canonical_analysis_id=analysis_id if analysis_kind == "CANONICAL_CLAIM" else None,
            provider_organization_id=provider_organization_id,
            assessment_version=next_version,
            is_latest=True,
            assessment_status=status_str,
            analysis_version=assessment_response.analysis_version,
            source_snapshot_hash=assessment_response.source_snapshot_hash,
            currency=currency,
            total_potential_underpayment=total_underpayment,
            finding_counts=finding_counts,
            summary=assessment_response.summary,
            limitations=list(assessment_response.limitations),
            reference_signals=[
                s.model_dump(mode="json")
                for s in assessment_response.reference_signals
            ],
            assessment_details={
                **independent_provenance,
                "fingerprint": candidate_fingerprint,
                "engine_version": engine_version,
                "assessed_at": assessment_response.assessed_at.isoformat(),
            },
            federal_idr_eligibility_assessed=False,
            assessed_at=assessment_response.assessed_at,
        )

        # 11. Build child finding records atomically, tracking batch IDs and preserving domain identity
        finding_records = []
        for finding in assessment_response.findings:
            finding_type_str = (
                finding.finding_type.value
                if hasattr(finding.finding_type, "value")
                else str(finding.finding_type)
            )
            confidence_str = (
                finding.evidence_confidence.value
                if hasattr(finding.evidence_confidence, "value")
                else str(finding.evidence_confidence)
            )

            target_finding_id = finding.finding_id
            if target_finding_id in allocated_finding_ids:
                # Collision detected with database or earlier finding in batch: assign fresh persistence UUID
                target_finding_id = uuid.uuid4()
                while target_finding_id in allocated_finding_ids:
                    target_finding_id = uuid.uuid4()
            allocated_finding_ids.add(target_finding_id)

            # Preserve domain identity separately if persistence UUID substitution occurred
            evidence_refs = list(finding.evidence_references)
            if target_finding_id != finding.finding_id:
                domain_id_tag = f"domain_finding_id:{finding.finding_id}"
                if domain_id_tag not in evidence_refs:
                    evidence_refs.append(domain_id_tag)

            finding_record = UnderpaymentFindingRecord(
                finding_id=target_finding_id,
                assessment_id=new_assessment.assessment_id,
                line_number=finding.line_number,
                finding_type=finding_type_str,
                evidence_confidence=confidence_str,
                analysis_id=finding.analysis_id,
                analysis_version=finding.analysis_version,
                source_snapshot_hash=finding.source_snapshot_hash,
                benchmark_id=finding.benchmark_id,
                benchmark_version=finding.benchmark_version,
                currency=finding.currency,
                expected_allowed_amount=finding.expected_allowed_amount,
                actual_allowed_amount=finding.actual_allowed_amount,
                actual_paid_amount=finding.actual_paid_amount,
                potential_underpayment_amount=finding.potential_underpayment_amount,
                explanation=finding.explanation,
                evidence_references=evidence_refs,
                requires_human_review=finding.requires_human_review,
            )
            finding_records.append(finding_record)

        new_assessment.findings = finding_records
        db.add(new_assessment)
        for fr in finding_records:
            db.add(fr)

        try:
            db.flush()
        except IntegrityError as exc:
            raise UnderpaymentPersistenceError(
                f"Database integrity conflict during assessment persistence for analysis '{analysis_id}': {exc}"
            ) from exc
        except DBAPIError as exc:
            raise UnderpaymentPersistenceError(
                f"Database error during assessment persistence for analysis '{analysis_id}': {exc}"
            ) from exc

        return new_assessment, False


# ============================================================================
# TENANT-SCOPED RETRIEVAL FUNCTIONS
# ============================================================================

def get_underpayment_assessment_by_id(
    db: Session,
    *,
    assessment_id: UUID,
    authorized_organization_id: UUID,
) -> UnderpaymentAssessment | None:
    """
    Retrieve an assessment by primary key, strictly scoped to the authorized tenant.

    Returns None if the record does not exist or belongs to another organization.
    """
    if not isinstance(assessment_id, UUID):
        raise ValueError("assessment_id must be a UUID.")
    if not isinstance(authorized_organization_id, UUID):
        raise ValueError("authorized_organization_id must be a UUID.")

    statement = (
        select(UnderpaymentAssessment)
        .options(selectinload(UnderpaymentAssessment.findings))
        .where(
            UnderpaymentAssessment.assessment_id == assessment_id,
            UnderpaymentAssessment.provider_organization_id == authorized_organization_id,
        )
    )
    return db.scalars(statement).one_or_none()


def get_latest_assessment_for_analysis(
    db: Session,
    *,
    analysis_id: UUID,
    authorized_organization_id: UUID,
) -> UnderpaymentAssessment | None:
    """
    Retrieve the active latest assessment for an A02 analysis, scoped to the authorized tenant.

    Returns None if no assessment exists for this analysis or belongs to another organization.
    """
    if not isinstance(analysis_id, UUID):
        raise ValueError("analysis_id must be a UUID.")
    if not isinstance(authorized_organization_id, UUID):
        raise ValueError("authorized_organization_id must be a UUID.")

    statement = (
        select(UnderpaymentAssessment)
        .options(selectinload(UnderpaymentAssessment.findings))
        .where(
            UnderpaymentAssessment.analysis_id == analysis_id,
            UnderpaymentAssessment.is_latest.is_(True),
            UnderpaymentAssessment.provider_organization_id == authorized_organization_id,
        )
    )
    return db.scalars(statement).one_or_none()


def list_assessment_history_for_analysis(
    db: Session,
    *,
    analysis_id: UUID,
    authorized_organization_id: UUID,
) -> list[UnderpaymentAssessment]:
    """
    List all historical assessment versions for an analysis, scoped to the authorized tenant.

    Ordered from latest version to earliest version.
    Returns an empty list if no assessments exist or belong to another organization.
    """
    if not isinstance(analysis_id, UUID):
        raise ValueError("analysis_id must be a UUID.")
    if not isinstance(authorized_organization_id, UUID):
        raise ValueError("authorized_organization_id must be a UUID.")

    statement = (
        select(UnderpaymentAssessment)
        .options(selectinload(UnderpaymentAssessment.findings))
        .where(
            UnderpaymentAssessment.analysis_id == analysis_id,
            UnderpaymentAssessment.provider_organization_id == authorized_organization_id,
        )
        .order_by(UnderpaymentAssessment.assessment_version.desc())
    )
    return list(db.scalars(statement).all())


def _reference_signal_fingerprint_payload(signal: Any) -> dict[str, Any]:
    """Build a consistent fingerprint payload for Pydantic and persisted signals."""

    def get_value(name: str, default: Any = None) -> Any:
        if isinstance(signal, dict):
            return signal.get(name, default)
        return getattr(signal, name, default)

    reference_type = get_value("reference_type")
    if hasattr(reference_type, "value"):
        reference_type = reference_type.value

    reference_period_start = get_value("reference_period_start")
    reference_period_end = get_value("reference_period_end")

    if isinstance(reference_period_start, (date, datetime)):
        reference_period_start = reference_period_start.isoformat()

    if isinstance(reference_period_end, (date, datetime)):
        reference_period_end = reference_period_end.isoformat()

    return {
        "reference_id": str(get_value("reference_id", "")),
        "reference_type": str(reference_type) if reference_type is not None else None,
        "service_code": get_value("service_code"),
        "geography": get_value("geography"),
        "currency": get_value("currency"),
        "reference_amount": _format_decimal_exact(
            get_value("reference_amount")
        ),
        "reference_period_start": reference_period_start,
        "reference_period_end": reference_period_end,
        "source_description": get_value("source_description", ""),
        "is_authoritative_contractual_evidence": bool(
            get_value("is_authoritative_contractual_evidence", False)
        ),
    }
