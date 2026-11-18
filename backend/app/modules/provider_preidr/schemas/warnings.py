import re
from dataclasses import dataclass
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field

WarningCategory = Literal[
    "FINANCIAL_DATA_COMPLETENESS",
    "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
    "REMITTANCE_RECONCILIATION",
    "SEGMENTATION_LIMITATIONS",
    "ANOMALY_DETECTION_LIMITATIONS",
]
WarningSeverity = Literal["INFO", "WARNING", "ERROR"]
WarningScope = Literal["CLAIM", "SERVICE_LINE", "CLAIM_AND_LINE", "UNKNOWN"]


@dataclass(frozen=True)
class WarningEvidence:
    """A warning explanation paired with stable producer identity metadata."""

    explanation: str
    code: str
    scope: WarningScope = "CLAIM"
    line_number: int | None = None
    evidence_identity: str | None = None
    legacy_identity_keys: tuple[str, ...] = ()


def _warning_type(message: str) -> tuple[str, WarningScope, int | None]:
    text = message.strip()
    line_match = re.match(r"^(?:([A-Z][A-Z0-9_]+):\s*)?Line\s+(\d+)\s*:\s*", text, re.IGNORECASE)
    line_number = int(line_match.group(2)) if line_match else None
    scope: WarningScope = "SERVICE_LINE" if line_number is not None else "CLAIM"
    without_scope = text
    if line_match:
        without_scope = text[line_match.end():]
    elif re.match(r"^Claim-level:\s*", text, re.IGNORECASE):
        without_scope = re.sub(r"^Claim-level:\s*", "", text, flags=re.IGNORECASE)

    tag = re.match(r"^([A-Z][A-Z0-9_]+):", without_scope, re.IGNORECASE)
    explicit_line_tag = line_match.group(1) if line_match else None
    if explicit_line_tag or tag:
        code = (explicit_line_tag or tag.group(1)).upper()
    else:
        lower = without_scope.lower()
        known_types = (
            ("OVERPAYMENT", "paid amount", "exceeds", "net exposure is zero"),
            ("NEGATIVE_DISALLOWED", "allowed amount", "exceeds billed amount"),
            ("PAYMENT_RATIO_ZERO_BILLED", "cannot calculate payment ratio on zero billed amount"),
            ("PAYMENT_RATIO_ZERO_ALLOWED", "cannot calculate payment ratio on zero allowed amount"),
            ("CLAIM_RECORD_COMPARISON_RESIDUAL", "claim-record comparison residual"),
            ("CLAIM_RECORD_ADJUSTMENT_UNAVAILABLE", "claim-record adjustment comparison is unavailable"),
        )
        code = next((name for name, *phrases in known_types if all(p in lower for p in phrases)), "UNCLASSIFIED")
    return code, scope, line_number


def warning_code(category: WarningCategory, message: str) -> str:
    """Return a stable category/type code independent of explanation wording."""
    code, _, _ = _warning_type(message)
    return f"{category}:{code}"


def deduplicate_typed_warnings(
    warnings: Iterable["AnalysisWarning"],
) -> list["AnalysisWarning"]:
    """Deduplicate by stable category/code plus the source that supplied evidence."""
    output: list[AnalysisWarning] = []
    seen: set[tuple[str, str, str, str]] = set()
    for warning in warnings:
        identity = (
            warning.category,
            warning.code,
            warning.evidence_source,
            warning.evidence_identity or f"{warning.scope}:{warning.line_number or ''}",
        )
        if identity in seen:
            continue
        seen.add(identity)
        output.append(warning)
    return output


class AnalysisWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    category: WarningCategory
    severity: WarningSeverity
    affected_metric: str | None = None
    evidence_source: str
    explanation: str
    financial_impact: str | None = None
    recommended_action: str
    scope: WarningScope = "UNKNOWN"
    line_number: int | None = None
    evidence_identity: str | None = None
    legacy_identity_keys: list[str] = Field(default_factory=list)


def make_typed_warnings(
    messages: Iterable[str | WarningEvidence],
    *,
    category: WarningCategory,
    evidence_source: str,
    severity: WarningSeverity = "WARNING",
) -> list[AnalysisWarning]:
    """Assign category from the producing component, not message text."""
    output: list[AnalysisWarning] = []
    seen: set[tuple[str, str, str, str]] = set()
    for occurrence, message in enumerate(messages):
        if isinstance(message, WarningEvidence):
            explanation = message.explanation.strip()
            warning_type = message.code
            scope = message.scope
            line_number = message.line_number
            explicit_identity = message.evidence_identity
            legacy_keys = list(message.legacy_identity_keys)
        else:
            explanation = message.strip()
            warning_type, scope, line_number = _warning_type(explanation)
            explicit_identity = None
            legacy_keys = []
        if not explanation:
            continue
        code = f"{category}:{warning_type}"
        evidence_identity = explicit_identity or (
            f"{scope}:{line_number if line_number is not None else ''}"
            if warning_type != "UNCLASSIFIED"
            else f"{scope}:{line_number if line_number is not None else ''}:occurrence:{occurrence}"
        )
        identity = (category, code, evidence_source, evidence_identity)
        if identity in seen:
            continue
        seen.add(identity)
        action = {
            "FINANCIAL_DATA_COMPLETENESS": "Review the source financial fields and currency evidence.",
            "CLAIM_RECORD_ADJUSTMENT_COMPARISON": "Review claim-record adjustment entries and their provenance.",
            "REMITTANCE_RECONCILIATION": "Review accepted remittance evidence and correction lineage.",
            "SEGMENTATION_LIMITATIONS": "Verify service-code taxonomy and POS evidence before relying on classification.",
            "ANOMALY_DETECTION_LIMITATIONS": "Review cohort and payment evidence before relying on the score.",
        }[category]
        output.append(AnalysisWarning(
            code=code,
            category=category,
            severity=severity,
            evidence_source=evidence_source,
            explanation=explanation,
            financial_impact=None,
            recommended_action=action,
            scope=scope,
            line_number=line_number,
            evidence_identity=evidence_identity,
            legacy_identity_keys=legacy_keys or [f"{category}:{warning_type}:{scope}:{line_number or ''}"],
        ))
    return output


def build_a02_typed_warnings(
    *,
    financial_messages: Iterable[str | WarningEvidence] = (),
    claim_record_adjustment_messages: Iterable[str] = (),
    accepted_remittance_messages: Iterable[str] = (),
    segmentation_messages: Iterable[str] = (),
    anomaly_messages: Iterable[str] = (),
) -> list[AnalysisWarning]:
    """Build warnings with categories bound to their producing evidence source."""
    warnings: list[AnalysisWarning] = []
    sources = (
        (financial_messages, "FINANCIAL_DATA_COMPLETENESS", "A02 financial calculation and consistency check"),
        (claim_record_adjustment_messages, "CLAIM_RECORD_ADJUSTMENT_COMPARISON", "A01 claim_adjustment records"),
        (accepted_remittance_messages, "REMITTANCE_RECONCILIATION", "accepted remittance projection"),
        (segmentation_messages, "SEGMENTATION_LIMITATIONS", "service-code taxonomy and POS input"),
        (anomaly_messages, "ANOMALY_DETECTION_LIMITATIONS", "MAD cohorts and CMS PUF benchmark"),
    )
    for messages, category, source in sources:
        warnings.extend(make_typed_warnings(
            messages,
            category=category,  # type: ignore[arg-type]
            evidence_source=source,
        ))
    return deduplicate_typed_warnings(warnings)
