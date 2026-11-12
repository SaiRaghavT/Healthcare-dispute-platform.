"""Governed PY-16 policy selection; production rules require explicit approval."""
from .schemas import PY16Config, ReadinessRule


def default_config() -> PY16Config:
    return PY16Config()


def active_rules(config: PY16Config) -> list[ReadinessRule]:
    return [rule for rule in config.rules
            if rule.enabled and rule.approval_status == "approved"
            and (not rule.fixture_only or config.allow_test_fixtures)]
