"""Approved negotiation and offer policy selection; production registries are empty."""
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from .schemas import ConcessionRule, NegotiationRule, OfferRangeRule, PY15Config


def default_config() -> PY15Config:
    return PY15Config()


def _has_independent_governance(rule, evaluation_timestamp: datetime | None) -> bool:
    if rule.owner and rule.approver and rule.owner.strip().casefold() == rule.approver.strip().casefold():
        return False
    if not rule.fixture_only:
        if (
            not rule.owner
            or not rule.approver
            or rule.effective_from is None
            or getattr(rule, "approved_at", None) is None
            or not getattr(rule, "approval_reference", None)
            or not getattr(rule, "source_pinpoint", None)
        ):
            return False
    if (
        evaluation_timestamp is not None
        and getattr(rule, "approved_at", None) is not None
        and rule.approved_at.astimezone(timezone.utc) > evaluation_timestamp.astimezone(timezone.utc)
    ):
        return False
    return True


def evaluate_effective_window(
    effective_from: date | None,
    effective_to: date | None,
    as_of: date | datetime,
    governing_timezone: str | None = None,
) -> Literal["ACTIVE", "INACTIVE", "TIMEZONE_UNAVAILABLE"]:
    """Determine date-window applicability deterministically across equivalent instants."""
    if effective_from and effective_to and effective_to < effective_from:
        return "INACTIVE"
    if isinstance(as_of, date) and not isinstance(as_of, datetime):
        in_window = (
            (effective_from is None or effective_from <= as_of)
            and (effective_to is None or as_of <= effective_to)
        )
        return "ACTIVE" if in_window else "INACTIVE"
    if effective_from is None and effective_to is None:
        return "ACTIVE"
    if governing_timezone is not None:
        local_date = as_of.astimezone(ZoneInfo(governing_timezone)).date()
        in_window = (
            (effective_from is None or effective_from <= local_date)
            and (effective_to is None or local_date <= effective_to)
        )
        return "ACTIVE" if in_window else "INACTIVE"
    utc_ts = as_of.astimezone(timezone.utc)
    min_date = (utc_ts - timedelta(hours=12)).date()
    max_date = (utc_ts + timedelta(hours=14)).date()
    if (effective_from is not None and max_date < effective_from) or (
        effective_to is not None and effective_to < min_date
    ):
        return "INACTIVE"
    if (effective_from is None or effective_from <= min_date) and (
        effective_to is None or max_date <= effective_to
    ):
        return "ACTIVE"
    return "TIMEZONE_UNAVAILABLE"


def _rule_status(rule, as_of: date | datetime, allow_test_fixtures: bool, governing_timezone: str | None) -> str:
    evaluation_timestamp = as_of if isinstance(as_of, datetime) else None
    if not (
        rule.enabled
        and rule.approval_status == "approved"
        and (not rule.fixture_only or allow_test_fixtures)
        and _has_independent_governance(rule, evaluation_timestamp)
    ):
        return "INACTIVE"
    return evaluate_effective_window(rule.effective_from, rule.effective_to, as_of, governing_timezone)


def _select_rules_checked(rules, config: PY15Config, as_of: date | datetime):
    active = []
    ignored: list[str] = []
    tz_unavailable: list[str] = []
    for rule in rules:
        status = _rule_status(rule, as_of, config.allow_test_fixtures, config.governing_timezone)
        if status == "ACTIVE":
            active.append(rule)
        elif status == "TIMEZONE_UNAVAILABLE":
            ignored.append(rule.rule_id)
            tz_unavailable.append(rule.rule_id)
        else:
            ignored.append(rule.rule_id)
    return active, ignored, tz_unavailable


def select_negotiation_rules_checked(
    config: PY15Config, as_of: date | datetime
) -> tuple[list[NegotiationRule], list[str], list[str]]:
    return _select_rules_checked(config.negotiation_rules, config, as_of)


def select_offer_range_rules_checked(
    config: PY15Config, as_of: date | datetime
) -> tuple[list[OfferRangeRule], list[str], list[str]]:
    return _select_rules_checked(config.offer_range_rules, config, as_of)


def select_concession_rules_checked(
    config: PY15Config, as_of: date | datetime
) -> tuple[list[ConcessionRule], list[str], list[str]]:
    return _select_rules_checked(config.concession_rules, config, as_of)


def select_negotiation_rules(config: PY15Config, as_of):
    active, ignored, _ = select_negotiation_rules_checked(config, as_of)
    return active, ignored


def select_offer_range_rules(config: PY15Config, as_of):
    active, ignored, _ = select_offer_range_rules_checked(config, as_of)
    return active, ignored


def select_concession_rules(config: PY15Config, as_of):
    active, ignored, _ = select_concession_rules_checked(config, as_of)
    return active, ignored
