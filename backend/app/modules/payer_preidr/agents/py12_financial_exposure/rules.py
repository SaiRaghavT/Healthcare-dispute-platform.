"""Financial rule registry. Production is intentionally empty until governance approves rules."""
from .schemas import PY12Config


def default_config() -> PY12Config:
    return PY12Config()


def select_rules(config: PY12Config):
    active, ignored = [], []
    for rule in config.rules:
        fixture_ok = not rule.fixture_only or config.allow_test_fixtures
        if rule.enabled and rule.approval_status == "approved" and fixture_ok:
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored
