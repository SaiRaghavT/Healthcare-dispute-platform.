"""Deterministic QPA data quality and lineage checks; no eligibility decision."""

from decimal import Decimal

from ..qpa_schemas import (
    QPAFinding,
    QPAValidationConfig,
    QPAValidationInput,
    QPAValidationOutput,
)


def validate_qpa(
    payload: QPAValidationInput,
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
