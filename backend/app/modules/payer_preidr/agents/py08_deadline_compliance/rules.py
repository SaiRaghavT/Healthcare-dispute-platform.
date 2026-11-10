"""PY-08 rule registry and execution eligibility helpers."""

from .schemas import DeadlineAssessmentRequest, DeadlineRule, DeadlineRuleConfig, RuleApprovalStatus


DEFAULT_RULESET_VERSION = "py08-empty-production-v1"
PRODUCTION_DEADLINE_RULES: tuple[DeadlineRule, ...] = ()


def default_config() -> DeadlineRuleConfig:
    """Return the intentionally empty production deadline registry."""
    return DeadlineRuleConfig(ruleset_version=DEFAULT_RULESET_VERSION, rules=[])


def is_executable(rule: DeadlineRule, allow_test_fixtures: bool = False) -> bool:
    return (
        rule.enabled
        and rule.approval_status == RuleApprovalStatus.APPROVED
        and (allow_test_fixtures or not rule.fixture_only)
    )


def executable_rules(request: DeadlineAssessmentRequest, config: DeadlineRuleConfig) -> list[DeadlineRule]:
    if request.requested_ruleset_version and request.requested_ruleset_version != config.ruleset_version:
        return []
    return [rule for rule in config.rules if is_executable(rule, config.allow_test_fixtures)]


def is_requested_ruleset_mismatch(request: DeadlineAssessmentRequest, config: DeadlineRuleConfig) -> bool:
    return bool(
        request.requested_ruleset_version
        and request.requested_ruleset_version != config.ruleset_version
    )
