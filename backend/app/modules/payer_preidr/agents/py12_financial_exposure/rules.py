"""Financial rule registry. Production is intentionally empty until governance approves rules."""
from __future__ import annotations

from datetime import date as Date

from .schemas import FinancialRule, PY12Config


def default_config() -> PY12Config:
    return PY12Config()


def _has_trusted_governance(rule: FinancialRule, as_of: Date | None) -> bool:
    if rule.effective_from and rule.effective_to and rule.effective_to < rule.effective_from:
        return False
    if as_of is not None:
        if rule.effective_from is not None and as_of < rule.effective_from:
            return False
        if rule.effective_to is not None and as_of > rule.effective_to:
            return False
        if rule.approved_at is not None and rule.approved_at.date() > as_of:
            return False
    if not rule.fixture_only:
        return bool(
            rule.owner
            and rule.approver
            and rule.approval_reference
            and rule.approved_at is not None
            and rule.source_pinpoint
            and rule.effective_from is not None
        )
    return True


def select_rules(config: PY12Config, as_of: Date | None = None) -> tuple[list[FinancialRule], list[str]]:
    active: list[FinancialRule] = []
    ignored: list[str] = []
    for rule in config.rules:
        fixture_ok = not rule.fixture_only or config.allow_test_fixtures
        if (
            rule.enabled
            and rule.approval_status == "approved"
            and fixture_ok
            and _has_trusted_governance(rule, as_of)
        ):
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored
