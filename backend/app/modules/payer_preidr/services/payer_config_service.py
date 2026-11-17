"""Configurable, version-aware payer policy rules and profile management.

Handles payer-specific policies for:
1. Payment validation rules (tolerances, relationships).
2. Evidence requirements by claim type.
3. Claim-type and place of service validation.
4. Applicable code references (CARC/RARC).
5. Effective dates, expiration dates, and policy versions.

Safety & Auditability:
- Rule provenance is explicitly tagged: CONFIGURED | SYNTHETIC_DEMO | NOT_CONFIGURED.
- Missing configuration explicitly requires human review.
- Synthetic demonstration configurations are explicitly marked and not treated as real policies.
"""

from decimal import Decimal
import json
import logging
import os
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

RuleProvenance = Literal["CONFIGURED", "SYNTHETIC_DEMO", "NOT_CONFIGURED"]


class PaymentPolicyRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_tolerance: Decimal = Decimal("0.01")
    paid_must_not_exceed_allowed: bool | None = None
    allow_zero_paid: bool = True
    require_exact_adjustment_match: bool = False
    allowed_carc_codes: list[str] | None = None
    allowed_rarc_codes: list[str] | None = None


class EvidencePolicyRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_type_requirements: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "professional": ["EOB"],
            "institutional": ["EOB", "CLAIM_FORM"],
            "*": ["EOB"],
        }
    )
    mandatory_fields: list[str] = Field(
        default_factory=lambda: ["billed_amount", "service_date", "claim_id"]
    )
    min_evidence_score: float = 0.50


class ClaimTypePolicyRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supported_claim_types: list[str] = Field(
        default_factory=lambda: ["Professional", "Institutional", "Dental"]
    )
    allowed_pos_by_claim_type: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "professional": ["11", "12", "20", "21", "22", "23"],
            "institutional": ["21", "22", "23"],
        }
    )


class CodeReferencePolicyRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authoritative_source: str = "X12 Washington Publishing Company (WPC)"
    reference_version: str = "2026-06"
    effective_date: str = "2026-01-01"
    custom_carc_meanings: dict[str, str] = Field(default_factory=dict)
    custom_rarc_meanings: dict[str, str] = Field(default_factory=dict)


class PayerPolicyConfig(BaseModel):
    """Complete versioned payer policy configuration."""

    model_config = ConfigDict(extra="forbid")

    payer_id: str
    payer_name: str
    policy_version: str
    effective_date: str
    expiration_date: str | None = None
    rule_provenance: RuleProvenance = "NOT_CONFIGURED"
    is_synthetic_demo: bool = False
    payment_rules: PaymentPolicyRules = Field(default_factory=PaymentPolicyRules)
    evidence_rules: EvidencePolicyRules = Field(default_factory=EvidencePolicyRules)
    claim_type_rules: ClaimTypePolicyRules = Field(default_factory=ClaimTypePolicyRules)
    code_references: CodeReferencePolicyRules = Field(default_factory=CodeReferencePolicyRules)


# Safe synthetic demonstration profile
SYNTHETIC_DEMO_PAYER_CONFIG = PayerPolicyConfig(
    payer_id="PAYER-DEMO-SYNTHETIC",
    payer_name="Synthetic Payer Pre-IDR Demonstration Profile",
    policy_version="2026.1-DEMO",
    effective_date="2026-01-01",
    expiration_date="2026-12-31",
    rule_provenance="SYNTHETIC_DEMO",
    is_synthetic_demo=True,
    payment_rules=PaymentPolicyRules(
        comparison_tolerance=Decimal("0.01"),
        paid_must_not_exceed_allowed=True,
        allow_zero_paid=True,
        require_exact_adjustment_match=False,
    ),
    evidence_rules=EvidencePolicyRules(
        claim_type_requirements={
            "professional": ["EOB"],
            "institutional": ["EOB", "CLAIM_FORM"],
            "*": ["EOB"],
        },
        mandatory_fields=["billed_amount", "service_date", "claim_id"],
        min_evidence_score=0.50,
    ),
    claim_type_rules=ClaimTypePolicyRules(
        supported_claim_types=["Professional", "Institutional", "Dental"],
        allowed_pos_by_claim_type={
            "professional": ["11", "12", "20", "21", "22", "23"],
            "institutional": ["21", "22", "23"],
        },
    ),
    code_references=CodeReferencePolicyRules(
        authoritative_source="X12 Washington Publishing Company (WPC)",
        reference_version="2026-06",
        effective_date="2026-01-01",
    ),
)

# Unconfigured fallback profile
NOT_CONFIGURED_PAYER_CONFIG = PayerPolicyConfig(
    payer_id="UNCONFIGURED",
    payer_name="Unconfigured Payer Policy",
    policy_version="NONE",
    effective_date="1970-01-01",
    rule_provenance="NOT_CONFIGURED",
    is_synthetic_demo=False,
    payment_rules=PaymentPolicyRules(
        comparison_tolerance=Decimal("0.01"),
        paid_must_not_exceed_allowed=None,
    ),
    evidence_rules=EvidencePolicyRules(
        claim_type_requirements={},
        mandatory_fields=[],
        min_evidence_score=0.0,
    ),
    claim_type_rules=ClaimTypePolicyRules(
        supported_claim_types=[],
        allowed_pos_by_claim_type={},
    ),
    code_references=CodeReferencePolicyRules(
        authoritative_source="NONE",
        reference_version="NONE",
        effective_date="1970-01-01",
    ),
)


def load_payer_policy_config(
    raw_config: str | None = None,
    default_to_synthetic: bool = True,
) -> PayerPolicyConfig:
    """Load payer policy configuration from raw JSON or environment variables."""
    raw = raw_config
    if raw is None:
        raw = os.getenv("PREIDR_PAYER_CONFIG_JSON")

    if raw:
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("PREIDR_PAYER_CONFIG_JSON must be a JSON object.")
            parsed["rule_provenance"] = "CONFIGURED"
            parsed["is_synthetic_demo"] = False
            return PayerPolicyConfig.model_validate(parsed)
        except Exception as exc:
            logger.error("Failed to parse PREIDR_PAYER_CONFIG_JSON: %s", exc)
            raise ValueError(f"Invalid PREIDR_PAYER_CONFIG_JSON: {exc}") from exc

    # If backward compatibility variables exist, compose configuration
    has_legacy_env = any(
        k in os.environ
        for k in (
            "PREIDR_PAYMENT_RULES_JSON",
            "PREIDR_EVIDENCE_RULES_JSON",
            "PREIDR_CODE_REFERENCE_JSON",
        )
    )
    if has_legacy_env:
        return _compose_from_legacy_env()

    if default_to_synthetic:
        return SYNTHETIC_DEMO_PAYER_CONFIG

    return NOT_CONFIGURED_PAYER_CONFIG


def _compose_from_legacy_env() -> PayerPolicyConfig:
    """Compose PayerPolicyConfig from existing environment variables."""
    payment_rules = PaymentPolicyRules()
    evidence_rules = EvidencePolicyRules()
    code_references = CodeReferencePolicyRules()

    payment_raw = os.getenv("PREIDR_PAYMENT_RULES_JSON")
    if payment_raw:
        try:
            parsed_pay = json.loads(payment_raw)
            if "comparison_tolerance" in parsed_pay:
                payment_rules.comparison_tolerance = Decimal(str(parsed_pay["comparison_tolerance"]))
            if "paid_must_not_exceed_allowed" in parsed_pay:
                payment_rules.paid_must_not_exceed_allowed = parsed_pay["paid_must_not_exceed_allowed"]
        except Exception:
            pass

    evidence_raw = os.getenv("PREIDR_EVIDENCE_RULES_JSON")
    if evidence_raw:
        try:
            parsed_ev = json.loads(evidence_raw)
            if isinstance(parsed_ev, dict):
                evidence_rules.claim_type_requirements = {
                    k.casefold(): [str(item).upper() for item in v]
                    for k, v in parsed_ev.items()
                    if isinstance(v, list)
                }
        except Exception:
            pass

    code_raw = os.getenv("PREIDR_CODE_REFERENCE_JSON")
    if code_raw:
        try:
            parsed_codes = json.loads(code_raw)
            if isinstance(parsed_codes, dict):
                carc_list = parsed_codes.get("CARC", [])
                rarc_list = parsed_codes.get("RARC", [])
                if isinstance(carc_list, list):
                    payment_rules.allowed_carc_codes = [str(c) for c in carc_list]
                if isinstance(rarc_list, list):
                    payment_rules.allowed_rarc_codes = [str(c) for c in rarc_list]
        except Exception:
            pass

    return PayerPolicyConfig(
        payer_id="PAYER-CONFIGURED-LEGACY",
        payer_name="Configured Payer Policy (Environment)",
        policy_version="2026.LEGACY",
        effective_date="2026-01-01",
        rule_provenance="CONFIGURED",
        is_synthetic_demo=False,
        payment_rules=payment_rules,
        evidence_rules=evidence_rules,
        claim_type_rules=ClaimTypePolicyRules(),
        code_references=code_references,
    )
