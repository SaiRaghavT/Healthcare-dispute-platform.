"""Governed PY-16 policy selection; production rules require explicit approval."""
from datetime import date
from .schemas import PY16Config, ReadinessRule


def default_config() -> PY16Config:
    return PY16Config()


def active_rules(config: PY16Config, as_of: date | None = None) -> list[ReadinessRule]:
    result: list[ReadinessRule] = []
    for rule in config.rules:
        if not (
            rule.enabled
            and str(rule.approval_status).lower() == "approved"
            and (not rule.fixture_only or config.allow_test_fixtures)
        ):
            continue
        if as_of is not None:
            if rule.effective_from and as_of < rule.effective_from:
                continue
            if rule.effective_to and as_of > rule.effective_to:
                continue
        result.append(rule)
    return result
