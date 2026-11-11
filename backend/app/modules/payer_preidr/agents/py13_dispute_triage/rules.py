"""Governed triage rule selection; production starts with no configured policy."""
from .schemas import PY13Config, TriageRule


def default_config() -> PY13Config:
    return PY13Config()


def select_rule(config: PY13Config, as_of):
    candidates: list[TriageRule] = []
    ignored: list[str] = []
    for rule in config.rules:
        fixture_ok = not rule.fixture_only or config.allow_test_fixtures
        effective = (rule.effective_from is None or rule.effective_from <= as_of) and (rule.effective_to is None or as_of <= rule.effective_to)
        if rule.enabled and rule.approval_status == "approved" and fixture_ok and effective:
            candidates.append(rule)
        else:
            ignored.append(rule.rule_id)
    return (candidates[-1] if candidates else None), ignored
