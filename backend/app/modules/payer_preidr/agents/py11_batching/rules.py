"""PY-11 production rule registry and safe executable-rule selection."""

from .schemas import BatchAssessmentRequest, BatchingConfig, BatchingRule, RuleApprovalStatus


DEFAULT_RULESET_VERSION = "py11-empty-production-v1"
PRODUCTION_BATCHING_RULES: tuple[BatchingRule, ...] = ()


def default_config() -> BatchingConfig:
    """Return the empty production registry; no legal batching rules are enabled."""
    return BatchingConfig(ruleset_version=DEFAULT_RULESET_VERSION, rules=[])


def is_executable(rule: BatchingRule, allow_test_fixtures: bool = False) -> bool:
    return (
        rule.enabled
        and rule.approval_status == RuleApprovalStatus.APPROVED
        and (allow_test_fixtures or not rule.fixture_only)
    )


def select_approved_rules(
    request: BatchAssessmentRequest, config: BatchingConfig
) -> tuple[list[BatchingRule], list[BatchingRule]]:
    executable = [rule for rule in config.rules if is_executable(rule, config.allow_test_fixtures)]
    ignored = [rule for rule in config.rules if rule not in executable]
    if request.requested_rule_id:
        selected = [rule for rule in executable if rule.rule_id == request.requested_rule_id]
        return selected, ignored
    return executable, ignored
