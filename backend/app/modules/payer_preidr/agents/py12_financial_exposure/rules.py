"""Financial rule registry. Production is intentionally empty until governance approves rules."""
from datetime import date
from .schemas import PY12Config


def default_config() -> PY12Config:
    return PY12Config()


def select_rules(config: PY12Config, as_of: date | None = None):
    active, ignored = [], []
    for rule in config.rules:
        fixture_ok = not rule.fixture_only or config.allow_test_fixtures
        eff_ok = True
        if as_of is not None:
            eff_ok = (rule.effective_from is None or rule.effective_from <= as_of) and (
                rule.effective_to is None or as_of <= rule.effective_to
            )
        if rule.enabled and str(rule.approval_status).lower() == "approved" and fixture_ok and eff_ok:
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored
