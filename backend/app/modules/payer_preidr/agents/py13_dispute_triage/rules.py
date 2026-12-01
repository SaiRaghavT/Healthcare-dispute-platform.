"""Governed triage rule selection; production starts with no configured policy."""
from .schemas import PY13Config, TriageRule


def default_config() -> PY13Config:
    return PY13Config()


class AmbiguousTriageRules(ValueError):
    """No precedence is authorized for multiple applicable triage rules."""

    def __init__(self, candidates, ignored):
        self.references = sorted(f'{rule.rule_id}@{rule.rule_version}' for rule in candidates)
        self.ignored = sorted(ignored)
        super().__init__('ambiguous_active_triage_rules')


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
    if len(candidates) > 1:
        raise AmbiguousTriageRules(candidates, ignored)
    return (candidates[0] if candidates else None), sorted(ignored)
