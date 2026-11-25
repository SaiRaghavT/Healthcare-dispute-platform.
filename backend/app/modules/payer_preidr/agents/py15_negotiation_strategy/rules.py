"""Approved negotiation and offer policy selection; production registries are empty."""
from .schemas import ConcessionRule, OfferRangeRule, PY15Config, NegotiationRule


def default_config() -> PY15Config:
    return PY15Config()


def _is_active(rule, as_of, allow_test_fixtures: bool) -> bool:
    return (
        rule.enabled
        and rule.approval_status == "approved"
        and (not rule.fixture_only or allow_test_fixtures)
        and (rule.effective_from is None or rule.effective_from <= as_of)
        and (rule.effective_to is None or as_of <= rule.effective_to)
    )


def select_negotiation_rules(config: PY15Config, as_of):
    active: list[NegotiationRule] = []
    ignored: list[str] = []
    for rule in config.negotiation_rules:
        if _is_active(rule, as_of, config.allow_test_fixtures):
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored


def select_offer_range_rules(config: PY15Config, as_of):
    active: list[OfferRangeRule] = []
    ignored: list[str] = []
    for rule in config.offer_range_rules:
        if _is_active(rule, as_of, config.allow_test_fixtures):
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored


def select_concession_rules(config: PY15Config, as_of):
    active: list[ConcessionRule] = []
    ignored: list[str] = []
    for rule in config.concession_rules:
        if _is_active(rule, as_of, config.allow_test_fixtures):
            active.append(rule)
        else:
            ignored.append(rule.rule_id)
    return active, ignored
