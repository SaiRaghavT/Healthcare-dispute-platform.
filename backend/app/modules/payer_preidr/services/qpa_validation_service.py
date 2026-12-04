"""Deterministic PY-05 QPA Validation service.

Verifies QPA input validity, independent calculation against explicitly provided
approved methodologies, consistency with PY-03/PY-04/PY-06 outputs, and
supporting documentation completeness without fabricating benchmarks or formulas.
"""

from ..qpa_schemas import (
    QPAFinding,
    QPAValidationConfig,
    QPAValidationInput as LegacyQPAValidationInput,
    QPAValidationOutput,
)

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import re
from typing import Any

from ..schemas.agent_results import (
    QPAValidationInput,
    QPAValidationResult,
)
from .data_validation_service import (
    PROCEDURE_CODE_PATTERN,
)
from .financial_amount_service import (
    CENT,
    FinancialAmountError,
    decimal_safe_json_value,
    parse_financial_amount,
)


DEFAULT_QPA_TOLERANCE = Decimal("0.01")
_PROCEDURE_RE = re.compile(PROCEDURE_CODE_PATTERN)
_SUPPORTED_METHODOLOGY_TYPES = frozenset(
    {
        "CONTRACTED_MEDIAN_2019_INDEXED",
        "ELIGIBLE_DATABASE_RATE",
        "FEE_SCHEDULE_PERCENTAGE",
        "LINE_ITEM_SUM",
    }
)


def load_qpa_rules(raw_rules: str | None = None) -> dict[str, Any]:
    """Load optional deployment-configured QPA methodologies and tolerances."""
    raw = raw_rules if raw_rules is not None else os.getenv("PREIDR_QPA_RULES_JSON")
    if raw is None or not str(raw).strip():
        return {
            "tolerance": DEFAULT_QPA_TOLERANCE,
            "approved_methodologies": {},
            "source": "NOT_CONFIGURED",
        }
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PREIDR_QPA_RULES_JSON must be valid JSON.") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("PREIDR_QPA_RULES_JSON must be a JSON object.")

    unknown = set(parsed) - {"tolerance", "approved_methodologies"}
    if unknown:
        raise ValueError("PREIDR_QPA_RULES_JSON contains unsupported configuration keys.")

    tolerance_raw = parsed.get("tolerance", str(DEFAULT_QPA_TOLERANCE))
    try:
        tolerance = parse_financial_amount(tolerance_raw)
    except FinancialAmountError as exc:
        raise ValueError("QPA tolerance must be a finite non-negative amount.") from exc
    if tolerance is None or tolerance < 0:
        raise ValueError("QPA tolerance cannot be negative.")

    methodologies = parsed.get("approved_methodologies", {})
    if not isinstance(methodologies, Mapping):
        raise ValueError("approved_methodologies must be a mapping.")

    return {
        "tolerance": tolerance,
        "approved_methodologies": {
            str(k).strip().upper(): dict(v)
            for k, v in methodologies.items()
            if isinstance(v, Mapping)
        },
        "source": "CONFIGURED",
    }


def _normalize_rules(supplied_rules: Mapping[str, Any] | None) -> dict[str, Any]:
    if supplied_rules is None:
        return load_qpa_rules()
    return load_qpa_rules(json.dumps(dict(supplied_rules)))


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, tuple, set, Mapping)) and not value:
            continue
        return value
    return None


def _parse_strict_decimal(
    value: Any,
    *,
    allow_zero: bool = True,
    max_decimals: int = 4,
) -> tuple[Decimal | None, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "MISSING"
    if isinstance(value, bool):
        return None, "INVALID_TYPE"
    if isinstance(value, (Mapping, list, tuple, set)):
        return None, "INVALID_TYPE"
    if max_decimals == 2:
        try:
            parsed = parse_financial_amount(value, allow_negative=True)
        except FinancialAmountError as exc:
            return None, exc.code
        if parsed is None:
            return None, "MISSING"
        if parsed < 0 or (not allow_zero and parsed == 0):
            return parsed, "NON_POSITIVE" if not allow_zero else "NEGATIVE"
        return parsed, None
    try:
        if isinstance(value, float) and not value.is_integer() and not (value == value and abs(value) != float("inf")):
            return None, "NON_FINITE"
        dec = Decimal(str(value).strip()) if not isinstance(value, Decimal) else value
    except Exception:
        return None, "INVALID_NUMBER"
    if not dec.is_finite():
        return None, "NON_FINITE"
    if dec < 0 or (not allow_zero and dec == 0):
        return dec, "NON_POSITIVE" if not allow_zero else "NEGATIVE"
    return dec, None


def _parse_iso_date(value: Any) -> tuple[str | None, bool]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, False
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat(), True
    if not isinstance(value, str):
        return None, False
    raw = value.strip()
    try:
        parsed = date.fromisoformat(raw)
        if parsed.isoformat() != raw:
            return None, False
        return parsed.isoformat(), True
    except ValueError:
        return None, False


def _extract_codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [part.strip().upper() for part in value.split(",") if part.strip()]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        raw = [str(item).strip().upper() for item in value if isinstance(item, str) and item.strip()]
    else:
        return []
    return list(dict.fromkeys(raw))


def _collect_documents(
    document_result: Mapping[str, Any] | None,
    document_results: Sequence[Any] | None,
) -> list[Mapping[str, Any]]:
    docs: list[Mapping[str, Any]] = []
    if isinstance(document_results, Sequence) and not isinstance(document_results, (str, bytes)):
        docs.extend(item for item in document_results if isinstance(item, Mapping))
    if isinstance(document_result, Mapping) and document_result and not docs:
        docs.append(document_result)
    return docs


def _document_qpa_value(docs: Sequence[Mapping[str, Any]]) -> Any:
    for doc in docs:
        extracted = doc.get("extracted_fields")
        if isinstance(extracted, Mapping):
            val = _first_present(
                extracted.get("qpa_amount"),
                extracted.get("qpa"),
                extracted.get("qualifying_payment_amount"),
            )
            if val is not None:
                return val
    return None


def _verify_methodology_calculation(
    *,
    methodology_id: str | None,
    methodology_type: str | None,
    calc_inputs: Mapping[str, Any],
    configured_methodologies: Mapping[str, Mapping[str, Any]],
) -> tuple[Decimal | None, dict[str, Any], list[dict[str, Any]], list[str]]:
    """Verify QPA calculation using ONLY explicit approved methodology and source data."""
    checks: list[dict[str, Any]] = []
    limitations: list[str] = []

    resolved_type = methodology_type.strip().upper() if isinstance(methodology_type, str) and methodology_type.strip() else None
    resolved_id = methodology_id.strip() if isinstance(methodology_id, str) and methodology_id.strip() else None
    config_entry = configured_methodologies.get((resolved_id or "").upper()) if resolved_id else None

    if config_entry and not resolved_type:
        cfg_type = config_entry.get("methodology_type")
        if isinstance(cfg_type, str) and cfg_type.strip():
            resolved_type = cfg_type.strip().upper()

    if not resolved_type and resolved_id and resolved_id.upper() in _SUPPORTED_METHODOLOGY_TYPES:
        resolved_type = resolved_id.upper()

    if not resolved_type:
        reason = (
            f"Supplied QPA methodology '{resolved_id}' is not an approved methodology."
            if resolved_id
            else "No approved QPA calculation methodology was supplied or configured."
        )
        checks.append(
            {
                "check_id": "qpa.methodology.availability",
                "category": "METHODOLOGY",
                "status": "UNABLE_TO_VERIFY",
                "message": reason,
            }
        )
        limitations.append(reason)
        return (
            None,
            {
                "methodology_id": resolved_id,
                "methodology_type": None,
                "source": "CONFIGURED" if config_entry else "NONE",
                "version": config_entry.get("version") if config_entry else None,
                "verified": False,
            },
            checks,
            limitations,
        )

    if resolved_type not in _SUPPORTED_METHODOLOGY_TYPES:
        reason = f"Methodology type '{resolved_type}' is not supported for deterministic verification."
        checks.append(
            {
                "check_id": "qpa.methodology.availability",
                "category": "METHODOLOGY",
                "status": "UNABLE_TO_VERIFY",
                "message": reason,
            }
        )
        limitations.append(reason)
        return (
            None,
            {
                "methodology_id": resolved_id or resolved_type,
                "methodology_type": resolved_type,
                "source": "CONFIGURED" if config_entry else "SUPPLIED",
                "version": config_entry.get("version") if config_entry else None,
                "verified": False,
            },
            checks,
            limitations,
        )

    merged_inputs = {**(dict(config_entry) if config_entry else {}), **dict(calc_inputs)}
    ref = {
        "methodology_id": resolved_id or resolved_type,
        "methodology_type": resolved_type,
        "source": "CONFIGURED" if config_entry else "SUPPLIED",
        "version": merged_inputs.get("methodology_version") or merged_inputs.get("version"),
        "verified": False,
    }

    if resolved_type == "CONTRACTED_MEDIAN_2019_INDEXED":
        median_rate, median_err = _parse_strict_decimal(
            merged_inputs.get("median_contracted_rate_2019"), allow_zero=False, max_decimals=2
        )
        index_factor, factor_err = _parse_strict_decimal(
            merged_inputs.get("cpi_u_index_factor"), allow_zero=False
        )
        if median_err or factor_err or median_rate is None or index_factor is None:
            bad_type = median_err in ("INVALID_TYPE", "INVALID_NUMBER", "NON_FINITE", "NEGATIVE", "NON_POSITIVE", "UNSUPPORTED_PRECISION") or factor_err in ("INVALID_TYPE", "INVALID_NUMBER", "NON_FINITE", "NEGATIVE", "NON_POSITIVE")
            status = "FAILED" if bad_type else "UNABLE_TO_VERIFY"
            msg = "Contracted median 2019 rate and CPI-U index factor are invalid or missing."
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": status, "message": msg})
            limitations.append(msg)
            return None, ref, checks, limitations
        validated = (median_rate * index_factor).quantize(CENT, rounding=ROUND_HALF_UP)
        ref["verified"] = True
        checks.append(
            {
                "check_id": "qpa.calculation.arithmetic",
                "category": "CALCULATION",
                "status": "PASSED",
                "message": "Verified QPA using 2019 median contracted rate and explicit CPI-U index factor.",
                "details": {
                    "median_contracted_rate_2019": format(median_rate, "f"),
                    "cpi_u_index_factor": str(index_factor),
                    "validated_qpa": format(validated, "f"),
                },
            }
        )
        return validated, ref, checks, limitations

    if resolved_type == "ELIGIBLE_DATABASE_RATE":
        base_rate, rate_err = _parse_strict_decimal(
            merged_inputs.get("database_benchmark_rate"), allow_zero=False, max_decimals=2
        )
        geo_applied = merged_inputs.get("geographic_adjustment_applied", False)
        if not isinstance(geo_applied, bool):
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": "FAILED", "message": "geographic_adjustment_applied must be boolean."})
            return None, ref, checks, ["geographic_adjustment_applied must be boolean."]
        factor_raw = merged_inputs.get("geographic_adjustment_factor", "1" if not geo_applied else None)
        factor, factor_err = _parse_strict_decimal(factor_raw, allow_zero=False)
        units_raw = merged_inputs.get("units", "1")
        units, units_err = _parse_strict_decimal(units_raw, allow_zero=False)
        if rate_err or factor_err or units_err or base_rate is None or factor is None or units is None:
            bad_type = any(err in ("INVALID_TYPE", "INVALID_NUMBER", "NON_FINITE", "NEGATIVE", "NON_POSITIVE", "UNSUPPORTED_PRECISION") for err in (rate_err, factor_err, units_err))
            status = "FAILED" if bad_type else "UNABLE_TO_VERIFY"
            msg = "Eligible database rate inputs are invalid or incomplete."
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": status, "message": msg})
            limitations.append(msg)
            return None, ref, checks, limitations
        validated = (base_rate * factor * units).quantize(CENT, rounding=ROUND_HALF_UP)
        ref["verified"] = True
        checks.append(
            {
                "check_id": "qpa.calculation.arithmetic",
                "category": "CALCULATION",
                "status": "PASSED",
                "message": "Verified QPA from eligible database benchmark rate, factor, and units.",
                "details": {
                    "database_benchmark_rate": format(base_rate, "f"),
                    "geographic_adjustment_factor": str(factor),
                    "units": str(units),
                    "validated_qpa": format(validated, "f"),
                },
            }
        )
        return validated, ref, checks, limitations

    if resolved_type == "FEE_SCHEDULE_PERCENTAGE":
        schedule_rate, rate_err = _parse_strict_decimal(
            merged_inputs.get("base_schedule_rate"), allow_zero=False, max_decimals=2
        )
        pct, pct_err = _parse_strict_decimal(
            merged_inputs.get("percentage_factor"), allow_zero=False
        )
        units, units_err = _parse_strict_decimal(merged_inputs.get("units", "1"), allow_zero=False)
        if rate_err or pct_err or units_err or schedule_rate is None or pct is None or units is None:
            bad_type = any(err in ("INVALID_TYPE", "INVALID_NUMBER", "NON_FINITE", "NEGATIVE", "NON_POSITIVE", "UNSUPPORTED_PRECISION") for err in (rate_err, pct_err, units_err))
            status = "FAILED" if bad_type else "UNABLE_TO_VERIFY"
            msg = "Fee schedule rate or percentage factor inputs are invalid or incomplete."
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": status, "message": msg})
            limitations.append(msg)
            return None, ref, checks, limitations
        validated = (schedule_rate * pct * units).quantize(CENT, rounding=ROUND_HALF_UP)
        ref["verified"] = True
        checks.append(
            {
                "check_id": "qpa.calculation.arithmetic",
                "category": "CALCULATION",
                "status": "PASSED",
                "message": "Verified QPA from approved base fee schedule rate, factor, and units.",
                "details": {
                    "base_schedule_rate": format(schedule_rate, "f"),
                    "percentage_factor": str(pct),
                    "units": str(units),
                    "validated_qpa": format(validated, "f"),
                },
            }
        )
        return validated, ref, checks, limitations

    # LINE_ITEM_SUM
    line_items = merged_inputs.get("line_items")
    if not isinstance(line_items, list) or not line_items:
        msg = "LINE_ITEM_SUM methodology requires a non-empty list of QPA line items."
        checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": "UNABLE_TO_VERIFY", "message": msg})
        limitations.append(msg)
        return None, ref, checks, limitations

    total = Decimal("0.00")
    for idx, item in enumerate(line_items, start=1):
        if not isinstance(item, Mapping):
            msg = f"QPA line item {idx} must be an object."
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": "FAILED", "message": msg})
            return None, ref, checks, [msg]
        unit_qpa, uq_err = _parse_strict_decimal(item.get("unit_qpa"), allow_zero=True, max_decimals=2)
        units, u_err = _parse_strict_decimal(item.get("units", "1"), allow_zero=False)
        if uq_err or u_err or unit_qpa is None or units is None:
            msg = f"QPA line item {idx} has invalid or missing unit_qpa/units."
            checks.append({"check_id": "qpa.calculation.inputs", "category": "CALCULATION", "status": "FAILED", "message": msg})
            return None, ref, checks, [msg]
        total += (unit_qpa * units).quantize(CENT, rounding=ROUND_HALF_UP)

    ref["verified"] = True
    checks.append(
        {
            "check_id": "qpa.calculation.arithmetic",
            "category": "CALCULATION",
            "status": "PASSED",
            "message": f"Verified QPA sum across {len(line_items)} line item(s).",
            "details": {"line_count": len(line_items), "validated_qpa": format(total, "f")},
        }
    )
    return total, ref, checks, limitations


def _validate_crm_qpa(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Execute deterministic PY-05 QPA validation."""
    request = QPAValidationInput.model_validate(payload)
    rules = _normalize_rules(request.qpa_rules)
    tolerance: Decimal = rules["tolerance"]
    approved_methodologies = rules["approved_methodologies"]

    dispute = request.dispute
    claim_nested = dispute.get("claim") if isinstance(dispute.get("claim"), Mapping) else {}
    qpa_input = request.qpa_input if isinstance(request.qpa_input, Mapping) else {}
    docs = _collect_documents(request.document_result, request.document_results)

    checks: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    missing_evidence: list[str] = []
    limitations: list[str] = []
    recommended_actions: list[str] = []

    dispute_id = str(dispute.get("id")) if dispute.get("id") else None
    claim_id = str(
        _first_present(qpa_input.get("claim_id"), dispute.get("claimId"), dispute.get("claim_id")) or ""
    ) or None

    # A. QPA Input Verification
    raw_supplied_qpa = _first_present(
        qpa_input.get("supplied_qpa"),
        qpa_input.get("qpa_amount"),
        dispute.get("suppliedQpa"),
        dispute.get("qpaAmount"),
        dispute.get("qpa"),
        claim_nested.get("suppliedQpa"),
        claim_nested.get("qpaAmount"),
        claim_nested.get("qpa"),
        _document_qpa_value(docs),
    )

    supplied_qpa, qpa_err = _parse_strict_decimal(raw_supplied_qpa, allow_zero=True, max_decimals=2)
    invalid_input_type = False
    if qpa_err == "MISSING":
        checks.append(
            {
                "check_id": "qpa.input.supplied_qpa",
                "category": "INPUT",
                "status": "UNABLE_TO_VERIFY",
                "message": "No supplied QPA value was provided in dispute, QPA input, or extracted documents.",
            }
        )
        limitations.append("Supplied QPA value is missing.")
        missing_evidence.append("Supplied Qualifying Payment Amount (QPA) figure")
    elif qpa_err is not None:
        invalid_input_type = True
        supplied_qpa = None
        checks.append(
            {
                "check_id": "qpa.input.supplied_qpa",
                "category": "INPUT",
                "status": "FAILED",
                "message": f"Supplied QPA value is invalid ({qpa_err}).",
                "details": {"raw_value": str(raw_supplied_qpa)},
            }
        )
        discrepancies.append(
            {
                "code": "INVALID_QPA_INPUT",
                "field": "supplied_qpa",
                "severity": "HIGH",
                "supplied_value": str(raw_supplied_qpa),
                "expected_value": "Non-negative finite USD amount with <= 2 decimal places",
                "difference": None,
                "message": f"Supplied QPA value failed input validation ({qpa_err}).",
                "source_agent": "PY-05",
            }
        )
    else:
        checks.append(
            {
                "check_id": "qpa.input.supplied_qpa",
                "category": "INPUT",
                "status": "PASSED",
                "message": "Supplied QPA value parsed cleanly.",
                "details": {"supplied_qpa": format(supplied_qpa, "f")},
            }
        )

    # Plan / service / code / date checks
    plan_id = _first_present(
        qpa_input.get("plan_id"),
        qpa_input.get("plan_name"),
        qpa_input.get("plan_type"),
        claim_nested.get("planId"),
        claim_nested.get("planType"),
        claim_nested.get("planName"),
        dispute.get("planId"),
        dispute.get("planType"),
    )
    if plan_id is None:
        checks.append(
            {
                "check_id": "qpa.input.plan",
                "category": "INPUT",
                "status": "WARNING",
                "message": "Applicable plan identifier or plan type is missing.",
            }
        )
        missing_evidence.append("Applicable health plan identifier or plan type")
    else:
        checks.append(
            {
                "check_id": "qpa.input.plan",
                "category": "INPUT",
                "status": "PASSED",
                "message": "Plan context present.",
                "details": {"plan": str(plan_id)},
            }
        )

    raw_service_date = _first_present(
        qpa_input.get("service_date"),
        dispute.get("serviceDate"),
        claim_nested.get("serviceDate"),
    )
    parsed_service_date, valid_date = _parse_iso_date(raw_service_date)
    if raw_service_date is None:
        checks.append(
            {
                "check_id": "qpa.input.service_date",
                "category": "INPUT",
                "status": "WARNING",
                "message": "Service date is missing for QPA indexing/period verification.",
            }
        )
        limitations.append("Service date is missing.")
    elif not valid_date:
        invalid_input_type = True
        checks.append(
            {
                "check_id": "qpa.input.service_date",
                "category": "INPUT",
                "status": "FAILED",
                "message": "Service date must use valid ISO YYYY-MM-DD format.",
                "details": {"raw_value": str(raw_service_date)},
            }
        )
    else:
        checks.append(
            {
                "check_id": "qpa.input.service_date",
                "category": "INPUT",
                "status": "PASSED",
                "message": "Service date is valid.",
                "details": {"service_date": parsed_service_date},
            }
        )

    doc_proc_codes: list[str] = []
    for doc in docs:
        extracted = doc.get("extracted_fields") if isinstance(doc.get("extracted_fields"), Mapping) else {}
        doc_proc_codes.extend(_extract_codes(extracted.get("procedure_codes")))

    procedure_codes = list(
        dict.fromkeys(
            [
                *_extract_codes(qpa_input.get("procedure_codes")),
                *_extract_codes(qpa_input.get("procedure_code")),
                *_extract_codes(qpa_input.get("service_code")),
                *_extract_codes(claim_nested.get("procedureCodes")),
                *_extract_codes(dispute.get("procedureCodes")),
                *doc_proc_codes,
            ]
        )
    )
    if not procedure_codes:
        checks.append(
            {
                "check_id": "qpa.input.procedure_codes",
                "category": "INPUT",
                "status": "WARNING",
                "message": "No CPT/HCPCS procedure code was provided for QPA service verification.",
            }
        )
        missing_evidence.append("CPT/HCPCS procedure code(s) for QPA benchmark lookup")
    else:
        invalid_codes = [c for c in procedure_codes if not _PROCEDURE_RE.fullmatch(c)]
        if invalid_codes:
            invalid_input_type = True
            checks.append(
                {
                    "check_id": "qpa.input.procedure_codes",
                    "category": "INPUT",
                    "status": "FAILED",
                    "message": f"Invalid procedure code format: {', '.join(invalid_codes)}.",
                }
            )
        else:
            checks.append(
                {
                    "check_id": "qpa.input.procedure_codes",
                    "category": "INPUT",
                    "status": "PASSED",
                    "message": "Procedure codes validated.",
                    "details": {"procedure_codes": procedure_codes},
                }
            )

    place_of_service = _first_present(
        qpa_input.get("place_of_service"),
        dispute.get("pos"),
        dispute.get("placeOfService"),
        claim_nested.get("placeOfService"),
    )
    claim_type = _first_present(
        qpa_input.get("claim_type"),
        dispute.get("claimType"),
        claim_nested.get("claimType"),
    )
    if place_of_service is None and claim_type is None:
        checks.append(
            {
                "check_id": "qpa.input.service_setting",
                "category": "INPUT",
                "status": "WARNING",
                "message": "Claim type and place of service are missing.",
            }
        )
    else:
        checks.append(
            {
                "check_id": "qpa.input.service_setting",
                "category": "INPUT",
                "status": "PASSED",
                "message": "Service setting / claim type present.",
                "details": {
                    "claim_type": str(claim_type) if claim_type else None,
                    "place_of_service": str(place_of_service) if place_of_service else None,
                },
            }
        )

    # B. QPA Calculation Verification
    methodology_id = _first_present(
        qpa_input.get("methodology_id"),
        qpa_input.get("methodology_name"),
        qpa_input.get("methodology"),
        claim_nested.get("qpaMethodology"),
        dispute.get("qpaMethodology"),
    )
    methodology_type = _first_present(
        qpa_input.get("methodology_type"),
        claim_nested.get("qpaMethodologyType"),
    )
    raw_calc_inputs = _first_present(
        qpa_input.get("calculation_inputs"),
        claim_nested.get("qpaCalculation"),
        dispute.get("qpaCalculation"),
    )
    if raw_calc_inputs is not None and not isinstance(raw_calc_inputs, Mapping):
        invalid_input_type = True
        calc_inputs: dict[str, Any] = {}
        checks.append(
            {
                "check_id": "qpa.calculation.inputs",
                "category": "CALCULATION",
                "status": "FAILED",
                "message": "calculation_inputs must be a structured mapping.",
            }
        )
    else:
        calc_inputs = dict(raw_calc_inputs or {})

    validated_qpa, methodology_ref, calc_checks, calc_limits = _verify_methodology_calculation(
        methodology_id=str(methodology_id) if methodology_id is not None else None,
        methodology_type=str(methodology_type) if methodology_type is not None else None,
        calc_inputs=calc_inputs,
        configured_methodologies=approved_methodologies,
    )
    checks.extend(calc_checks)
    limitations.extend(calc_limits)

    if any(c.get("status") == "FAILED" for c in calc_checks):
        invalid_input_type = True

    if supplied_qpa is not None and validated_qpa is not None:
        diff = abs(supplied_qpa - validated_qpa)
        if diff > tolerance:
            checks.append(
                {
                    "check_id": "qpa.calculation.comparison",
                    "category": "CALCULATION",
                    "status": "FAILED",
                    "message": (
                        f"Supplied QPA (${supplied_qpa:.2f}) differs from independently verified QPA "
                        f"(${validated_qpa:.2f}) by ${diff:.2f}."
                    ),
                }
            )
            discrepancies.append(
                {
                    "code": "QPA_CALCULATION_MISMATCH",
                    "field": "supplied_qpa",
                    "severity": "HIGH",
                    "supplied_value": format(supplied_qpa, "f"),
                    "expected_value": format(validated_qpa, "f"),
                    "difference": format(diff, "f"),
                    "message": (
                        f"Supplied QPA (${supplied_qpa:.2f}) does not match verified methodology "
                        f"calculation (${validated_qpa:.2f})."
                    ),
                    "source_agent": "PY-05",
                }
            )
        else:
            checks.append(
                {
                    "check_id": "qpa.calculation.comparison",
                    "category": "CALCULATION",
                    "status": "PASSED",
                    "message": "Supplied QPA matches independently verified calculation within tolerance.",
                    "details": {"difference": format(diff, "f"), "tolerance": format(tolerance, "f")},
                }
            )

    # C. Consistency Analysis with PY-03, PY-04, and PY-06 (read-only; never overwrite)
    reconciliation = request.reconciliation_result if isinstance(request.reconciliation_result, Mapping) else {}
    validation = request.validation_result if isinstance(request.validation_result, Mapping) else {}
    payment_val = request.payment_validation_result if isinstance(request.payment_validation_result, Mapping) else {}

    upstream_review_needed = False
    if reconciliation:
        rec_status = reconciliation.get("status")
        comparisons = reconciliation.get("comparisons") if isinstance(reconciliation.get("comparisons"), Mapping) else {}
        if rec_status in ("DISCREPANCIES_FOUND", "DOCUMENT_REVIEW_REQUIRED", "INVALID_DATA"):
            upstream_review_needed = True
            checks.append(
                {
                    "check_id": "qpa.consistency.py03",
                    "category": "CONSISTENCY",
                    "status": "WARNING",
                    "message": f"PY-03 Claim Reconciliation reported status '{rec_status}'.",
                }
            )
        for field_name in ("allowed_amount", "service_date", "procedure_codes"):
            comp = comparisons.get(field_name)
            if isinstance(comp, Mapping) and comp.get("status") in ("MISMATCH", "CONFLICTING_DOCUMENT_VALUES"):
                upstream_review_needed = True
                discrepancies.append(
                    {
                        "code": f"UPSTREAM_PY03_{field_name.upper()}_MISMATCH",
                        "field": field_name,
                        "severity": "MEDIUM",
                        "supplied_value": str(comp.get("dispute_value")),
                        "expected_value": str(comp.get("document_value")),
                        "difference": None,
                        "message": f"PY-03 reported {comp.get('status')} for {field_name}, affecting QPA reliability.",
                        "source_agent": "PY-03",
                    }
                )

    if validation:
        if validation.get("is_valid") is False or validation.get("status") in ("INVALID", "CONFLICTS_DETECTED", "REVIEW_REQUIRED", "INCOMPLETE"):
            upstream_review_needed = True
            checks.append(
                {
                    "check_id": "qpa.consistency.py04",
                    "category": "CONSISTENCY",
                    "status": "WARNING",
                    "message": f"PY-04 Data Validation reported '{validation.get('status')}' (is_valid={validation.get('is_valid')}).",
                }
            )

    if payment_val:
        pay_status = payment_val.get("status")
        if pay_status in ("FAILED", "REVIEW_REQUIRED", "INCOMPLETE"):
            upstream_review_needed = True
            checks.append(
                {
                    "check_id": "qpa.consistency.py06",
                    "category": "CONSISTENCY",
                    "status": "WARNING",
                    "message": f"PY-06 Payment Validation reported status '{pay_status}'.",
                }
            )
        if supplied_qpa is not None:
            paid_amt, _ = _parse_strict_decimal(dispute.get("paidAmount"), allow_zero=True, max_decimals=2)
            allowed_amt, _ = _parse_strict_decimal(dispute.get("allowedAmount"), allow_zero=True, max_decimals=2)
            if paid_amt is not None and paid_amt > supplied_qpa + tolerance:
                discrepancies.append(
                    {
                        "code": "PAID_EXCEEDS_SUPPLIED_QPA",
                        "field": "paid_amount",
                        "severity": "MEDIUM",
                        "supplied_value": format(paid_amt, "f"),
                        "expected_value": format(supplied_qpa, "f"),
                        "difference": format(paid_amt - supplied_qpa, "f"),
                        "message": f"Paid amount (${paid_amt:.2f}) exceeds supplied QPA (${supplied_qpa:.2f}).",
                        "source_agent": "PY-06",
                    }
                )
            if allowed_amt is not None and validated_qpa is not None and abs(allowed_amt - validated_qpa) > tolerance:
                discrepancies.append(
                    {
                        "code": "ALLOWED_DIFFERS_FROM_VERIFIED_QPA",
                        "field": "allowed_amount",
                        "severity": "MEDIUM",
                        "supplied_value": format(allowed_amt, "f"),
                        "expected_value": format(validated_qpa, "f"),
                        "difference": format(abs(allowed_amt - validated_qpa), "f"),
                        "message": f"Claim allowed amount (${allowed_amt:.2f}) differs from verified QPA (${validated_qpa:.2f}).",
                        "source_agent": "PY-05",
                    }
                )

    # D. Evidence Verification (distinct from calculation discrepancy)
    doc_types = {str(doc.get("document_type", "")).upper() for doc in docs if doc.get("document_type")}
    if not docs:
        missing_evidence.append("Supporting EOB/ERA or QPA calculation documentation")
    elif not (doc_types & {"EOB", "ERA", "QPA_WORKSHEET"}):
        missing_evidence.append("EOB/ERA or QPA rate determination document")

    if not methodology_ref.get("verified"):
        missing_evidence.append("Approved QPA methodology reference and verifiable source rate inputs")

    missing_evidence = list(dict.fromkeys(missing_evidence))
    if missing_evidence:
        checks.append(
            {
                "check_id": "qpa.evidence.completeness",
                "category": "EVIDENCE",
                "status": "WARNING",
                "message": f"Missing supporting QPA evidence: {'; '.join(missing_evidence)}.",
            }
        )
    else:
        checks.append(
            {
                "check_id": "qpa.evidence.completeness",
                "category": "EVIDENCE",
                "status": "PASSED",
                "message": "Supporting QPA documentation and methodology evidence present.",
            }
        )

    # Determine explicit status
    has_material_discrepancy = bool(discrepancies) or invalid_input_type
    if has_material_discrepancy:
        status = "FLAGGED"
        recommended_actions.append("Human reviewer must inspect flagged QPA discrepancies or invalid inputs.")
    elif supplied_qpa is None or validated_qpa is None:
        status = "UNABLE_TO_VALIDATE"
        recommended_actions.append(
            "Provide an approved QPA calculation methodology and source rate inputs for independent verification."
        )
    elif missing_evidence or upstream_review_needed or any(c.get("status") == "WARNING" for c in checks):
        status = "NEEDS_REVIEW"
        recommended_actions.append("Complete missing QPA context/evidence and confirm upstream reconciliation findings.")
    else:
        status = "VALIDATED"

    passed_count = sum(1 for c in checks if c.get("status") == "PASSED")
    confidence = (
        round(passed_count / len(checks), 2)
        if status in ("VALIDATED", "NEEDS_REVIEW", "FLAGGED") and checks
        else None
    )

    if status == "VALIDATED":
        explanation = (
            f"Supplied QPA (${supplied_qpa:.2f}) independently verified against "
            f"{methodology_ref['methodology_type']} (${validated_qpa:.2f}) with supporting evidence."
        )
    elif status == "FLAGGED":
        explanation = (
            f"QPA validation flagged {len(discrepancies)} discrepancy/input issue(s): "
            + "; ".join(item["message"] for item in discrepancies[:3])
        )
    elif status == "NEEDS_REVIEW":
        explanation = (
            f"Verified QPA (${validated_qpa:.2f}) matches supplied QPA (${supplied_qpa:.2f}), "
            "but human review is required due to missing evidence or upstream findings."
        )
    else:
        explanation = (
            "Unable to independently validate QPA: "
            + ("; ".join(limitations) if limitations else "required QPA value or methodology is unavailable.")
        )

    result = QPAValidationResult(
        status=status,
        review_required=status != "VALIDATED",
        dispute_id=dispute_id,
        claim_id=claim_id,
        supplied_qpa=supplied_qpa,
        validated_qpa=validated_qpa,
        validation_checks=checks,
        discrepancies=discrepancies,
        missing_evidence=missing_evidence,
        methodology_reference=methodology_ref,
        explanation=explanation,
        confidence=confidence,
        limitations=list(dict.fromkeys(limitations)),
        recommended_actions=list(dict.fromkeys(recommended_actions)),
        upstream_references={
            "py03_status": reconciliation.get("status") if reconciliation else None,
            "py04_status": validation.get("status") if validation else None,
            "py06_status": payment_val.get("status") if payment_val else None,
        },
        executed_at=datetime.now(timezone.utc).isoformat(),
        metadata={
            "tolerance": format(tolerance, "f"),
            "methodology_config_source": rules["source"],
        },
    )
    return decimal_safe_json_value(result.model_dump(mode="python"))  # type: ignore[return-value]


def _validate_legacy_qpa(
    payload: LegacyQPAValidationInput,
    config: QPAValidationConfig | None = None,
) -> QPAValidationOutput:
    config = config or QPAValidationConfig()
    findings: list[QPAFinding] = []
    observations = payload.observations
    evidence_refs = list(dict.fromkeys(
        ref for observation in observations for ref in observation.evidence_refs
    ))

    if not observations:
        findings.append(QPAFinding(code="qpa_missing", status="unknown", message="No QPA observation was supplied."))

    for index, observation in enumerate(observations):
        prefix = f"observation_{index + 1}"
        evidence = observation.evidence_refs
        if observation.amount is None:
            findings.append(QPAFinding(code="qpa_value_missing", status="unknown", message=f"{prefix} has no QPA amount.", evidence_refs=evidence))
        elif not observation.amount.is_finite() or observation.amount < Decimal("0"):
            findings.append(QPAFinding(code="qpa_value_invalid", status="fail", message=f"{prefix} QPA amount must be finite and non-negative.", evidence_refs=evidence))

        _check_metadata(findings, observation.source, config.require_source, config.allowed_sources, "source", prefix, evidence)
        _check_metadata(findings, observation.methodology, config.require_methodology, config.allowed_methodologies, "methodology", prefix, evidence)
        _check_metadata(findings, observation.methodology_version, config.require_version, config.allowed_versions, "methodology_version", prefix, evidence)

        if config.require_currency and not observation.currency:
            findings.append(QPAFinding(code="currency_missing", status="unknown", message=f"{prefix} currency is missing.", evidence_refs=evidence))
        if (config.require_currency and observation.currency and not payload.claim.currency):
            findings.append(QPAFinding(code="claim_currency_missing", status="unknown", message="Claim currency is unavailable for comparison.", evidence_refs=evidence))
        elif observation.currency and payload.claim.currency and observation.currency != payload.claim.currency:
            findings.append(QPAFinding(code="currency_conflict", status="conflict", message=f"{prefix} currency differs from the claim currency.", evidence_refs=evidence))
        if config.require_evidence_reference and not evidence:
            findings.append(QPAFinding(code="evidence_reference_missing", status="unknown", message=f"{prefix} has no evidence reference."))

    amounts = {item.amount for item in observations if item.amount is not None and item.amount.is_finite() and item.amount >= 0}
    if len(amounts) > 1:
        findings.append(QPAFinding(
            code="qpa_values_conflict",
            status="conflict",
            message="Supplied QPA observations contain different valid amounts.",
            evidence_refs=sorted({ref for item in observations for ref in item.evidence_refs}),
        ))

    statuses = {finding.status for finding in findings}
    status = next((candidate for candidate in ("conflict", "fail", "unknown") if candidate in statuses), "pass")
    validated_qpa = next(iter(amounts)) if status == "pass" and len(amounts) == 1 else None
    return QPAValidationOutput(
        status=status,
        claim_number=payload.claim.claim_number,
        validated_qpa=validated_qpa,
        findings=findings,
        evidence_refs=evidence_refs,
        human_review_required=status != "pass" or bool(evidence_refs),
        rule_version=config.rule_version,
    )


def _check_metadata(findings, value, required, allowed, field, prefix, evidence):
    if not value:
        if required:
            findings.append(QPAFinding(code=f"{field}_missing", status="unknown", message=f"{prefix} {field.replace('_', ' ')} is missing.", evidence_refs=evidence))
        return
    if allowed and value not in allowed:
        findings.append(QPAFinding(code=f"{field}_unsupported", status="fail", message=f"{prefix} {field.replace('_', ' ')} is not configured as supported.", evidence_refs=evidence))



def validate_qpa(
    payload: LegacyQPAValidationInput | Mapping[str, Any],
    config: QPAValidationConfig | None = None,
) -> QPAValidationOutput | dict[str, Any]:
    """Preserve both explicitly typed legacy and CRM workflow entry points.

    Legacy validation remains data quality only. CRM methodology calculations
    stay in their own path and cannot substitute for a trusted assessment.
    """
    if isinstance(payload, LegacyQPAValidationInput) or config is not None:
        return _validate_legacy_qpa(LegacyQPAValidationInput.model_validate(payload), config)
    return _validate_crm_qpa(payload)
