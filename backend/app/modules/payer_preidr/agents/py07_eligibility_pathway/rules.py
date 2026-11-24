"""Rule registry and safe selection helpers. Production registry is deliberately empty."""

from decimal import Decimal
from math import isfinite

from .schemas import EligibilityAssessmentRequest, PY07Config, RuleDefinition, RuleResultStatus


DEFAULT_RULESET_VERSION = "py07-empty-production-v1"
PRODUCTION_RULES: tuple[RuleDefinition, ...] = ()


def default_config() -> PY07Config:
    """Return an empty production registry; no legal criteria are activated."""
    return PY07Config(ruleset_version=DEFAULT_RULESET_VERSION, rules=[])


def rule_is_executable(rule: RuleDefinition, allow_test_fixtures: bool = False) -> bool:
    return (
        rule.enabled
        and rule.approval_status.value == "approved"
        and (allow_test_fixtures or not rule.fixture_only)
    )


def select_rules(
    request: EligibilityAssessmentRequest, config: PY07Config
) -> tuple[list[RuleDefinition], list[RuleDefinition]]:
    """Return approved rules and safely ignored rules for audit metadata.

    Context-specific date/jurisdiction decisions are made by the evaluator, where missing
    applicability facts can be reported as UNKNOWN instead of incorrectly skipping a rule.
    """
    eligible = [rule for rule in config.rules if rule_is_executable(rule, config.allow_test_fixtures)]
    if request.requested_ruleset_version and request.requested_ruleset_version != config.ruleset_version:
        return [], eligible
    return eligible, [rule for rule in config.rules if rule not in eligible]


def evaluate_condition(request: EligibilityAssessmentRequest, condition) -> tuple[RuleResultStatus, str | None, list[str]]:
    """Evaluate one declarative condition; no Python eval or user code is executed."""
    fact = request.context.fact(condition.fact_path)
    if fact is None or fact.availability.value == "missing":
        return RuleResultStatus.UNKNOWN, f"Missing required fact: {condition.fact_path}", []
    refs = list(fact.evidence_refs)
    if fact.availability.value == "conflict":
        return RuleResultStatus.CONFLICT, f"Conflicting fact: {condition.fact_path}", refs

    actual = fact.value
    expected = condition.expected_value
    operator = getattr(condition.operator, "value", condition.operator)
    try:
        # NaN/Infinity and boolean ordering cannot establish a satisfied comparison.
        for value in (actual, expected):
            if ((isinstance(value, Decimal) and not value.is_finite())
                    or (isinstance(value, float) and not isfinite(value))):
                return RuleResultStatus.UNKNOWN, f"Invalid nonfinite operand for {condition.fact_path}", refs
        if operator in {"gt", "gte", "lt", "lte"} and (
            isinstance(actual, bool) or isinstance(expected, bool)
        ):
            return RuleResultStatus.UNKNOWN, f"Invalid boolean ordering operand for {condition.fact_path}", refs
        if operator == "eq":
            matched = actual == expected
        elif operator == "ne":
            matched = actual != expected
        elif operator == "in":
            matched = actual in expected
        elif operator == "not_in":
            matched = actual not in expected
        elif operator == "exists":
            matched = actual is not None
        elif operator == "gt":
            matched = actual > expected
        elif operator == "gte":
            matched = actual >= expected
        elif operator == "lt":
            matched = actual < expected
        elif operator == "lte":
            matched = actual <= expected
        else:  # Enum validation makes this defensive only.
            return RuleResultStatus.UNKNOWN, f"Unsupported operator for {condition.fact_path}", refs
    except (TypeError, ValueError, ArithmeticError):
        return RuleResultStatus.UNKNOWN, f"Incomparable values or invalid operands for {condition.fact_path}", refs
    if not matched:
        return RuleResultStatus.FAIL, f"Configured condition not satisfied: {condition.fact_path} {operator}", refs
    return RuleResultStatus.PASS, None, refs
