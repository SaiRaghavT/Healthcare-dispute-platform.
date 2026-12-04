
"""
Trusted adapter for extracting verified service-line payment evidence
from an immutable A02 Claim Analysis snapshot.

Responsibilities:
- Consume the A02 accepted_remittance snapshot.
- Require independently validated A02 remittance evidence.
- Bind evidence validation to the exact A02 analysis ID, version and hash.
- Extract original service-line MoneyEvidence.
- Accept only reported service-line allowed amounts.
- Match remittance service lines to A02 source lines.
- Reject ambiguous or conflicting matches.
- Preserve original X12 source references.
- Construct VerifiedServiceLinePaymentEvidence objects.

Important boundaries:
- Never use claim-level allowed or paid amounts as service-line evidence.
- Never use transaction-level payment amounts as service-line evidence.
- Never aggregate multiple adjudications into one service-line amount.
- Never use excluded, inactive, unaccepted, or invalid-lineage evidence.
- Does not calculate underpayments.
- Does not resolve contractual benchmarks.
- Does not assess Federal IDR eligibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
    VerifiedServiceLinePaymentEvidence,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    EvidenceValidationResult,
)


@dataclass(frozen=True)
class ServiceLineEvidenceAdapterResult:
    """Immutable output from the trusted A02-to-A03 evidence adapter."""

    payment_evidence: tuple[VerifiedServiceLinePaymentEvidence, ...]
    source_references: tuple[dict[str, Any], ...]
    limitations: tuple[str, ...]
    errors: tuple[str, ...]

    @property
    def is_successful(self) -> bool:
        return not self.errors

    @property
    def evidence_count(self) -> int:
        return len(self.payment_evidence)


@dataclass(frozen=True)
class _SourceLine:
    line_number: int
    service_code: str
    service_date: date
    currency: str
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class _CandidateEvidence:
    evidence: VerifiedServiceLinePaymentEvidence
    source_references: dict[str, Any]


def _as_dict(value: Any) -> dict[str, Any]:
    """Accept dictionaries and Pydantic v2 models."""

    if isinstance(value, dict):
        return value

    if hasattr(value, "model_dump"):
        result = value.model_dump(mode="python")

        if isinstance(result, dict):
            return result

    raise TypeError("Expected a dictionary or Pydantic model.")


def _non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_decimal(value: Any) -> Decimal | None:
    """
    Parse a monetary value without accepting binary floats or booleans.
    """

    if value is None or isinstance(value, (bool, float)):
        return None

    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None

    if not result.is_finite():
        return None

    return result


def _normalize_code(value: Any) -> str | None:
    if not _non_empty_string(value):
        return None

    return value.strip().casefold()


def _parse_date(value: Any) -> date | None:
    """
    Parse a date-only value.

    Datetime values are deliberately rejected because this adapter
    requires an unambiguous service date.
    """

    if isinstance(value, date):
        # datetime is a subclass of date.
        from datetime import datetime

        if isinstance(value, datetime):
            return None

        return value

    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None

    return None


def _source_lines(
    source_snapshot: dict[str, Any],
) -> tuple[_SourceLine, ...]:
    """
    Read original A02 source lines.

    The adapter does not use ClaimLineAnalysis financial aggregates.
    It uses source_snapshot.lines to identify the original service.
    """

    raw_lines = source_snapshot.get("lines")

    if not isinstance(raw_lines, list):
        raise ValueError("A02 source snapshot lines must be a list.")

    result: list[_SourceLine] = []
    seen_line_numbers: set[int] = set()

    for raw_line in raw_lines:
        if not isinstance(raw_line, dict):
            raise ValueError("An A02 source line is not a dictionary.")
        raw_mods = (
            raw_line.get("modifier_concepts") or ()
            if source_snapshot.get("source_type") == "CANONICAL_CLAIM"
            else ()
        )
        line_modifiers = tuple(
            sorted(
                {
                    str(
                        m.get("selected", {}).get("code")
                        if isinstance(m, dict)
                        else m
                    )
                    .strip()
                    .upper()
                    for m in raw_mods
                    if (
                        m.get("selected", {}).get("code")
                        if isinstance(m, dict)
                        else m
                    )
                }
            )
        )

        line_number = raw_line.get("line_number")
        service_code = raw_line.get("service_code")

        if (
            isinstance(line_number, bool)
            or not isinstance(line_number, int)
            or line_number < 1
        ):
            raise ValueError("A02 source line has an invalid line number.")

        if line_number in seen_line_numbers:
            raise ValueError(
                f"Duplicate A02 source line number: {line_number}."
            )

        if not _non_empty_string(service_code):
            raise ValueError(
                f"A02 source line {line_number} has no service code."
            )

        currency = raw_line.get("currency")

        if not _non_empty_string(currency):
            raise ValueError(
                f"A02 source line {line_number} has no currency."
            )

        service_date = _parse_date(raw_line.get("service_date"))

        if service_date is None:
            raise ValueError(
                f"A02 source line {line_number} has no valid service date."
            )

        result.append(
            _SourceLine(
                line_number=line_number,
                service_code=service_code.strip(),
                service_date=service_date,
                currency=currency.strip().upper(),
                modifiers=line_modifiers,
            )
        )

        seen_line_numbers.add(line_number)

    return tuple(result)


def _service_date(
    remittance_line: dict[str, Any],
) -> tuple[date | None, str | None]:
    """
    Extract the service date from X12 service-line date evidence.

    DTM qualifier 472 identifies the service date.
    Missing or conflicting dates are rejected.
    """

    dates = remittance_line.get("dates") or []

    if not isinstance(dates, (list, tuple)):
        return None, "SERVICE_LINE_DATES_INVALID"

    matching_dates: list[date] = []

    for item in dates:
        if not isinstance(item, dict):
            continue

        if str(item.get("qualifier", "")).strip() != "472":
            continue

        parsed = _parse_date(item.get("value"))

        if parsed is None:
            return None, "INVALID_472_SERVICE_DATE"

        matching_dates.append(parsed)

    unique_dates = set(matching_dates)

    if len(unique_dates) > 1:
        return None, "AMBIGUOUS_472_SERVICE_DATE"

    if not unique_dates:
        return None, "SERVICE_DATE_472_MISSING"

    return next(iter(unique_dates)), None


def _validate_source_reference(
    source_ref: Any,
    *,
    field_name: str,
    expected_transaction_control_number: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Validate the source segment reference for a monetary value.

    A source reference must identify a service-line segment and the
    transaction containing the adjudication.
    """

    if not isinstance(source_ref, dict):
        return None, f"{field_name.upper()}_SOURCE_REF_MISSING"

    if source_ref.get("scope") != "SERVICE_LINE":
        return None, f"{field_name.upper()}_SOURCE_SCOPE_INVALID"

    if not _non_empty_string(source_ref.get("artifact_id")):
        return None, f"{field_name.upper()}_ARTIFACT_ID_MISSING"

    if not _non_empty_string(source_ref.get("segment_id")):
        return None, f"{field_name.upper()}_SEGMENT_ID_MISSING"

    segment_ordinal = source_ref.get("segment_ordinal")

    if (
        isinstance(segment_ordinal, bool)
        or not isinstance(segment_ordinal, int)
        or segment_ordinal < 1
    ):
        return None, f"{field_name.upper()}_SEGMENT_ORDINAL_INVALID"

    source_transaction_control_number = source_ref.get(
        "transaction_control_number"
    )

    if not _non_empty_string(source_transaction_control_number):
        return None, f"{field_name.upper()}_TRANSACTION_REF_MISSING"

    if (
        source_transaction_control_number.strip()
        != expected_transaction_control_number.strip()
    ):
        return None, f"{field_name.upper()}_TRANSACTION_REF_MISMATCH"

    return dict(source_ref), None


def _money_evidence(
    remittance_line: dict[str, Any],
    field_name: str,
    *,
    expected_transaction_control_number: str,
) -> tuple[
    Decimal | None,
    str | None,
    dict[str, Any] | None,
    str | None,
]:
    """
    Extract and validate a reported MoneyEvidence dictionary.

    Derived amounts are deliberately rejected for this version.

    Returns:
        amount, currency, source_reference, error
    """

    money = remittance_line.get(field_name)

    if not isinstance(money, dict):
        return None, None, None, f"{field_name.upper()}_MISSING"

    amount = _parse_decimal(money.get("amount"))

    if amount is None:
        return None, None, None, f"{field_name.upper()}_INVALID_AMOUNT"

    if amount < 0:
        return None, None, None, f"{field_name.upper()}_NEGATIVE_AMOUNT"

    currency = money.get("currency")

    if not _non_empty_string(currency):
        return None, None, None, f"{field_name.upper()}_CURRENCY_MISSING"

    if money.get("basis") != "REPORTED":
        return None, None, None, (
            f"{field_name.upper()}_MUST_BE_REPORTED"
        )

    if money.get("formula") is not None:
        return None, None, None, (
            f"{field_name.upper()}_REPORTED_HAS_FORMULA"
        )

    if money.get("input_evidence_ids"):
        return None, None, None, (
            f"{field_name.upper()}_REPORTED_HAS_INPUTS"
        )

    source_ref, source_ref_error = _validate_source_reference(
        money.get("source_ref"),
        field_name=field_name,
        expected_transaction_control_number=(
            expected_transaction_control_number
        ),
    )

    if source_ref_error:
        return None, None, None, source_ref_error

    return (
        amount,
        currency.strip().upper(),
        source_ref,
        None,
    )


def _match_source_line(
    remittance_line: dict[str, Any],
    source_lines: tuple[_SourceLine, ...],
) -> tuple[_SourceLine | None, str | None]:
    """
    Match a remittance service line to exactly one A02 source line.

    Matching rules:
    - Exact normalized procedure code.
    - Exact service date.
    - No guessing when multiple candidates remain.

    Procedure qualifier and modifiers are not used as tie-breakers
    because the current A02 source contract does not reliably retain
    all comparable service-code metadata.
    """

    identifier = remittance_line.get("service_identifier")

    if not isinstance(identifier, dict):
        return None, "SERVICE_IDENTIFIER_MISSING"

    procedure_code = _normalize_code(
        identifier.get("procedure_code")
    )

    if procedure_code is None:
        return None, "PROCEDURE_CODE_MISSING"

    remittance_date, date_error = _service_date(remittance_line)

    if date_error and date_error != "SERVICE_DATE_472_MISSING":
        return None, date_error

    if remittance_date is not None:
        candidates = [
            line
            for line in source_lines
            if (
                _normalize_code(line.service_code) == procedure_code
                and line.service_date == remittance_date
            )
        ]

        if not candidates:
            return None, "SERVICE_CODE_AND_DATE_NOT_FOUND"

        if len(candidates) > 1:
            return None, "AMBIGUOUS_SERVICE_LINE_MATCH"

        return candidates[0], None

    # When X12 SVC omits DTM*472, allow matching only if the procedure code
    # uniquely identifies a single A02 source line with a verified service_date.
    candidates = [
        line
        for line in source_lines
        if _normalize_code(line.service_code) == procedure_code
    ]

    if not candidates:
        return None, "SERVICE_CODE_NOT_FOUND"

    if len(candidates) > 1:
        return None, "AMBIGUOUS_SERVICE_LINE_MATCH"

    if candidates[0].service_date is None:
        return None, "SERVICE_DATE_472_MISSING"

    return candidates[0], None


def _validate_adjudication(
    item: dict[str, Any],
) -> tuple[bool, str | None]:
    """Independently verify evidence eligibility flags."""

    adjudication = item.get("adjudication")
    matching = item.get("matching")
    transaction = item.get("transaction")

    if not isinstance(adjudication, dict):
        return False, "ADJUDICATION_DETAILS_MISSING"

    if not isinstance(matching, dict):
        return False, "MATCHING_DETAILS_MISSING"

    if not isinstance(transaction, dict):
        return False, "TRANSACTION_DETAILS_MISSING"

    if matching.get("status") != "MATCHED":
        return False, "ADJUDICATION_NOT_MATCHED"

    if matching.get("acceptance_status") != "ACCEPTED":
        return False, "ADJUDICATION_NOT_ACCEPTED"

    if adjudication.get("active_for_payment") is not True:
        return False, "ADJUDICATION_NOT_ACTIVE"

    lineage = adjudication.get("lineage_validation")

    if not isinstance(lineage, dict):
        return False, "CORRECTION_LINEAGE_MISSING"

    if lineage.get("status") != "VALIDATED":
        return False, "CORRECTION_LINEAGE_NOT_VALIDATED"

    if not _non_empty_string(adjudication.get("adjudication_id")):
        return False, "ADJUDICATION_ID_MISSING"

    if not _non_empty_string(transaction.get("transaction_id")):
        return False, "TRANSACTION_ID_MISSING"

    transaction_control_number = transaction.get(
        "transaction_control_number"
    )

    if not _non_empty_string(transaction_control_number):
        return False, "TRANSACTION_CONTROL_NUMBER_MISSING"

    return True, None


def _extract_candidate(
    item: dict[str, Any],
    remittance_line: dict[str, Any],
    source_line: _SourceLine,
    payer_identifier: str,
) -> tuple[_CandidateEvidence | None, str | None]:
    """Build one verified service-line evidence object."""

    adjudication = item["adjudication"]
    transaction = item["transaction"]

    evidence = adjudication.get("evidence")

    if not isinstance(evidence, dict):
        return None, "ADJUDICATION_EVIDENCE_MISSING"

    service_line_id = remittance_line.get(
        "service_line_adjudication_id"
    )

    if not _non_empty_string(service_line_id):
        return None, "SERVICE_LINE_ADJUDICATION_ID_MISSING"

    identifier = remittance_line.get("service_identifier")

    if not isinstance(identifier, dict):
        return None, "SERVICE_IDENTIFIER_MISSING"

    procedure_code = identifier.get("procedure_code")

    if not _non_empty_string(procedure_code):
        return None, "PROCEDURE_CODE_MISSING"

    transaction_control_number = transaction.get(
        "transaction_control_number"
    )

    if not _non_empty_string(transaction_control_number):
        return None, "TRANSACTION_CONTROL_NUMBER_MISSING"

    allowed_amount, allowed_currency, allowed_ref, allowed_error = (
        _money_evidence(
            remittance_line,
            "payer_reported_allowed_amount",
            expected_transaction_control_number=(
                transaction_control_number
            ),
        )
    )

    if allowed_error:
        return None, allowed_error

    paid_amount, paid_currency, paid_ref, paid_error = (
        _money_evidence(
            remittance_line,
            "payer_paid_amount",
            expected_transaction_control_number=(
                transaction_control_number
            ),
        )
    )

    # Paid amount is optional. Allowed amount is mandatory.
    if paid_error and paid_error != "PAYER_PAID_AMOUNT_MISSING":
        return None, paid_error

    if paid_amount is not None and paid_currency != allowed_currency:
        return None, "PAID_ALLOWED_CURRENCY_MISMATCH"

    if allowed_currency != source_line.currency:
        return None, "SOURCE_AND_REMITTANCE_CURRENCY_MISMATCH"

    service_date, date_error = _service_date(remittance_line)

    if date_error and date_error != "SERVICE_DATE_472_MISSING":
        return None, date_error

    if service_date is None:
        service_date = source_line.service_date

    if service_date is None:
        return None, "SERVICE_DATE_472_MISSING"

    if service_date != source_line.service_date:
        return None, "SERVICE_DATE_CONFLICT"

    # The current approved detection engine rejects modifiers because
    # A02 does not retain comparable source modifiers.
    modifiers = identifier.get("modifiers") or ()

    if not isinstance(modifiers, (list, tuple)):
        return None, "SERVICE_MODIFIERS_INVALID"

    if any(not _non_empty_string(value) for value in modifiers):
        return None, "SERVICE_MODIFIERS_INVALID"

    if not source_line.modifiers and modifiers:
        return None, "SERVICE_MODIFIERS_NOT_SUPPORTED_BY_A02_SOURCE"

    norm_remit_modifiers = tuple(sorted({str(v).strip().upper() for v in modifiers}))
    if source_line.modifiers and norm_remit_modifiers and norm_remit_modifiers != source_line.modifiers:
        return None, "SERVICE_MODIFIERS_CONFLICT"

    adjudication_id = adjudication["adjudication_id"]

    evidence_id = f"X12_SERVICE_LINE:{service_line_id}"

    payment_evidence = VerifiedServiceLinePaymentEvidence(
        evidence_id=evidence_id,
        adjudication_id=adjudication_id,
        line_number=source_line.line_number,
        service_code=source_line.service_code,
        currency=allowed_currency,
        actual_allowed_amount=allowed_amount,
        actual_paid_amount=paid_amount,
        service_date=service_date,
        modifiers=source_line.modifiers,
        payer_identifier=payer_identifier,
        provider_identifier=None,
        acceptance_status="ACCEPTED",
        active_for_payment=True,
        correction_lineage_status="VALIDATED",
        is_service_line_level=True,
    )

    source_references = {
        "line_number": source_line.line_number,
        "adjudication_id": adjudication_id,
        "transaction_id": transaction.get("transaction_id"),
        "transaction_control_number": transaction_control_number,
        "service_line_adjudication_id": service_line_id,
        "allowed_amount_source_ref": allowed_ref,
        "paid_amount_source_ref": paid_ref,
        "service_line_source_refs": remittance_line.get(
            "source_refs", []
        ),
        "service_code": procedure_code,
        "service_date": service_date.isoformat(),
        "currency": allowed_currency,
    }

    return (
        _CandidateEvidence(
            evidence=payment_evidence,
            source_references=source_references,
        ),
        None,
    )


def adapt_service_line_evidence(
    analysis: Any,
    evidence_validation: EvidenceValidationResult,
) -> ServiceLineEvidenceAdapterResult:
    """
    Extract trusted service-line evidence for A03 detection.

    Args:
        analysis:
            Persisted A02 snapshot represented as a dictionary or
            Pydantic model.

        evidence_validation:
            Result from validate_a02_evidence().

    Returns:
        ServiceLineEvidenceAdapterResult:
            Verified payment evidence, original source references,
            limitations, and errors.
    """

    if not isinstance(evidence_validation, EvidenceValidationResult):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("Invalid A02 evidence validation result.",),
        )

    if (
        evidence_validation.status != "REMITTANCE_VERIFIED"
        or evidence_validation.is_reliable is not True
    ):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=evidence_validation.limitations,
            errors=(
                "A02 remittance evidence has not passed "
                "REMITTANCE_VERIFIED validation.",
            ),
        )

    try:
        analysis_dict = _as_dict(analysis)
    except (TypeError, ValueError) as exc:
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=(f"Invalid A02 analysis input: {exc}",),
        )

    # -------------------------------------------------------------
    # Bind evidence validation to the exact A02 analysis.
    # -------------------------------------------------------------

    analysis_id = analysis_dict.get("analysis_id")
    analysis_version = analysis_dict.get("analysis_version")
    source_snapshot_hash = analysis_dict.get("source_snapshot_hash")

    try:
        normalized_analysis_id = str(UUID(str(analysis_id)))
    except (ValueError, TypeError, AttributeError):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 analysis ID is invalid.",),
        )

    if (
        evidence_validation.analysis_id != normalized_analysis_id
        or evidence_validation.analysis_version != analysis_version
        or evidence_validation.source_snapshot_hash != source_snapshot_hash
    ):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=(
                "Evidence validation provenance does not match "
                "the supplied A02 analysis ID, version, and snapshot hash.",
            ),
        )

    if (
        isinstance(analysis_version, bool)
        or not isinstance(analysis_version, int)
        or analysis_version < 1
    ):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 analysis version is invalid.",),
        )

    if (
        not isinstance(source_snapshot_hash, str)
        or len(source_snapshot_hash) != 64
        or any(
            character not in "0123456789abcdefABCDEF"
            for character in source_snapshot_hash
        )
    ):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 source snapshot hash is invalid.",),
        )

    source_snapshot = analysis_dict.get("source_snapshot")

    if not isinstance(source_snapshot, dict):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 source_snapshot is missing or invalid.",),
        )

    try:
        source_lines = _source_lines(source_snapshot)
    except ValueError as exc:
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=(str(exc),),
        )

    claim = source_snapshot.get("claim")

    if not isinstance(claim, dict):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 source claim information is missing.",),
        )

    source_type = source_snapshot.get("source_type")

    if source_type in {"STAGED_INTAKE", "CANONICAL_CLAIM"}:
        payer_identifier = claim.get("payer_organization_id")
    elif source_type == "CANONICAL_DISPUTE":
        payer_identifier = claim.get("opposing_organization_id")
    else:
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("Unsupported A02 source type.",),
        )

    if not _non_empty_string(payer_identifier):
        return ServiceLineEvidenceAdapterResult(
            payment_evidence=(),
            source_references=(),
            limitations=(),
            errors=("A02 payer identifier is missing.",),
        )

    payer_identifier = payer_identifier.strip()

    candidates_by_line: dict[int, list[_CandidateEvidence]] = {}
    errors: list[str] = []
    limitations: list[str] = []

    for item in evidence_validation.accepted_adjudications:
        if not isinstance(item, dict):
            errors.append(
                "Validated adjudication entry is not a dictionary."
            )
            continue

        valid, reason = _validate_adjudication(item)

        if not valid:
            errors.append(
                f"Validated adjudication failed adapter checks: {reason}."
            )
            continue

        adjudication = item["adjudication"]
        evidence = adjudication.get("evidence")

        if not isinstance(evidence, dict):
            errors.append(
                f"Adjudication {adjudication.get('adjudication_id')} "
                "has no evidence payload."
            )
            continue

        remittance_lines = evidence.get("service_lines")

        if not isinstance(remittance_lines, (list, tuple)):
            limitations.append(
                f"Adjudication {adjudication.get('adjudication_id')} "
                "has no usable service-line collection."
            )
            continue

        for remittance_line in remittance_lines:
            if not isinstance(remittance_line, dict):
                errors.append(
                    "Remittance service-line entry is malformed."
                )
                continue

            source_line, match_error = _match_source_line(
                remittance_line,
                source_lines,
            )

            if match_error:
                limitations.append(
                    f"Service line "
                    f"{remittance_line.get('service_line_adjudication_id')} "
                    f"was not used: {match_error}."
                )
                continue

            candidate, extraction_error = _extract_candidate(
                item=item,
                remittance_line=remittance_line,
                source_line=source_line,
                payer_identifier=payer_identifier,
            )

            if extraction_error:
                limitations.append(
                    f"Service line "
                    f"{remittance_line.get('service_line_adjudication_id')} "
                    f"was not used: {extraction_error}."
                )
                continue

            candidates_by_line.setdefault(
                source_line.line_number,
                [],
            ).append(candidate)

    # Never choose between multiple accepted adjudications for the
    # same A02 line. The caller must treat that line as insufficient
    # evidence until the evidence conflict is resolved.

    payment_evidence: list[VerifiedServiceLinePaymentEvidence] = []
    source_references: list[dict[str, Any]] = []

    for line_number, candidates in sorted(candidates_by_line.items()):
        if len(candidates) > 1:
            limitations.append(
                f"A02 line {line_number} has multiple accepted "
                "service-line payment records. No amount was selected."
            )
            continue

        candidate = candidates[0]
        payment_evidence.append(candidate.evidence)
        source_references.append(candidate.source_references)

    limitations.extend(evidence_validation.limitations)

    return ServiceLineEvidenceAdapterResult(
        payment_evidence=tuple(payment_evidence),
        source_references=tuple(source_references),
        limitations=tuple(dict.fromkeys(limitations)),
        errors=tuple(errors),
    )
