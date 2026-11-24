"""Deterministic statutory calendar engine for Agent A06: Deadline Intelligence.

Implements business day calculation, official US Federal statutory holidays (5 U.S.C. § 6103),
weekend exclusion, and statutory dispute deadlines under 45 CFR § 149.510.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    BatchingTimingWindow,
    CalculationBasis,
    CoolingOffAssessment,
    CoolingOffStatus,
    DeadlineMilestone,
    DeadlineStage,
    DeadlineUrgency,
    DisputeType,
    GatewayRegulatoryContext,
    RegulatoryAnnouncement,
    ReviewedDeadlineFact,
    PriorDisputeReference,
    RegulatoryRule,
    RegulatoryRuleVersion,
)


# CMS August 3, 2026 implementation notice. Provisions not dependent on Gateway functionality.
OPERATIONS_RULE_EFFECTIVE_DATE = date(2026, 8, 3)
BATCHED_COOLING_OFF_APPLICABILITY_DATE = date(2026, 11, 1)

# CMS Federal IDR Gateway Implementation Timeline:
# - November 13, 2026: Dispute forms (IDR initiation, response, entity selection, offers)
#   became available inside the Gateway. Revised open negotiation was NOT included.
# - Revised open-negotiation functionality through the Gateway is slated for planned future rollout.
# - Under 45 CFR § 149.510, revised open-negotiation procedures dependent on Gateway functionality
#   become applicable strictly 90 calendar days following an official CMS public notice of availability.
# - The applicability date CANNOT be hardcoded (e.g. not April 1, 2027); it is derived dynamically
#   from the actual CMS announcement date + 90 calendar days.
GATEWAY_DISPUTE_FORMS_OPERATIONAL_DATE = date(2026, 11, 13)
GATEWAY_TRANSITION_PERIOD_DAYS = 90


REGULATORY_RULE_REGISTRY: Dict[str, RegulatoryRule] = {
    "RULE-ON-INIT-45CFR149.510(b)(1)": RegulatoryRule(
        rule_id="RULE-ON-INIT-45CFR149.510(b)(1)",
        rule_name="Open Negotiation Initiation Window",
        statutory_citation="45 CFR § 149.510(b)(1)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.OPEN_NEGOTIATION_INITIATION,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=True,
        description="30-business-day window starting on the date of receipt of initial payment or notice of denial to initiate open negotiation.",
    ),
    "RULE-ON-PERIOD-LEGACY": RegulatoryRule(
        rule_id="RULE-ON-PERIOD-LEGACY",
        rule_name="Open Negotiation Period (Baseline/Interim)",
        statutory_citation="45 CFR § 149.510(b)(1)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.OPEN_NEGOTIATION_PERIOD,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=True,
        description="30-business-day open negotiation period beginning on the date the open negotiation notice was first sent.",
    ),
    "RULE-ON-PERIOD-GATEWAY-2026": RegulatoryRule(
        rule_id="RULE-ON-PERIOD-GATEWAY-2026",
        rule_name="Open Negotiation Period (Federal IDR Gateway - 90 Days Post-CMS Notice)",
        statutory_citation="CMS Federal IDR Operations Final Rule, 45 CFR § 149.510(b)(1)(ii)",
        source_title="Federal Independent Dispute Resolution Operations Final Rule (91 FR 33900)",
        source_url="https://www.govinfo.gov/content/pkg/FR-2026-06-04/html/2026-11140.htm",
        publication_date=date(2026, 6, 4),
        effective_date=date(2026, 8, 3),
        applicability_date=None,  # Derived dynamically: announcement_date + 90 calendar days
        stage=DeadlineStage.OPEN_NEGOTIATION_PERIOD,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=True,
        is_gateway_dependent=True,
        correction_url="https://www.govinfo.gov/content/pkg/FR-2026-08-28/html/2026-17622.htm",
        verification_status="PENDING_VERIFICATION",
        description="30-business-day open negotiation period beginning on the date the open negotiation notice and payment/denial information are submitted through the Federal IDR Portal. Requires separate CMS public announcement plus a mandatory 90-calendar-day transition period before applicability.",
    ),
    "RULE-IDR-INIT-45CFR149.510(b)(2)": RegulatoryRule(
        rule_id="RULE-IDR-INIT-45CFR149.510(b)(2)",
        rule_name="Federal IDR Initiation Notice Window",
        statutory_citation="45 CFR § 149.510(b)(2)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.IDR_INITIATION,
        duration=4,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="Mandatory 4-business-day window following the expiration of the open negotiation period to initiate the Federal IDR process.",
    ),
    "RULE-ENTITY-SEL-45CFR149.510(c)(1)(i)": RegulatoryRule(
        rule_id="RULE-ENTITY-SEL-45CFR149.510(c)(1)(i)",
        rule_name="Certified IDR Entity Joint Selection",
        statutory_citation="45 CFR § 149.510(c)(1)(i)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.ENTITY_SELECTION,
        duration=3,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="3 business days following the initiation of the Federal IDR process for parties to jointly select a certified IDR entity.",
    ),
    "RULE-ENTITY-NOTICE-45CFR149.510(c)(1)": RegulatoryRule(
        rule_id="RULE-ENTITY-NOTICE-45CFR149.510(c)(1)",
        rule_name="Notify CMS of Entity Selection or Failure to Agree",
        statutory_citation="45 CFR § 149.510(c)(1)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.ENTITY_SELECTION_NOTICE,
        duration=1,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="1 business day following joint selection period to notify CMS if parties fail to agree.",
    ),
    "RULE-OFFER-45CFR149.510(c)(1)(iv)": RegulatoryRule(
        rule_id="RULE-OFFER-45CFR149.510(c)(1)(iv)",
        rule_name="Final Offer and Fee Submission",
        statutory_citation="45 CFR § 149.510(c)(1)(iv)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.OFFER_SUBMISSION,
        duration=10,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="10 business days from finalized entity selection to submit final payment offer, administrative fee, and certified IDR entity fee.",
    ),
    "RULE-DET-45CFR149.510(c)(4)(ii)": RegulatoryRule(
        rule_id="RULE-DET-45CFR149.510(c)(4)(ii)",
        rule_name="Certified Entity Payment Determination",
        statutory_citation="45 CFR § 149.510(c)(4)(ii)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.PAYMENT_DETERMINATION,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="30 business days following finalized selection of the certified IDR entity to issue payment determination.",
    ),
    "RULE-PMT-DUE-45CFR149.510(c)(4)(ix)": RegulatoryRule(
        rule_id="RULE-PMT-DUE-45CFR149.510(c)(4)(ix)",
        rule_name="Determination Payment Due",
        statutory_citation="45 CFR § 149.510(c)(4)(ix)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.PAYMENT_DUE,
        duration=30,
        basis=CalculationBasis.CALENDAR_DAYS,
        include_start_date=False,
        description="30 calendar days from the date of certified IDR entity's determination for non-prevailing party to pay remaining balance.",
    ),
    "RULE-FEE-REFUND-45CFR149.510(d)(2)": RegulatoryRule(
        rule_id="RULE-FEE-REFUND-45CFR149.510(d)(2)",
        rule_name="Applicable Certified Entity Fee Refund",
        statutory_citation="45 CFR § 149.510(d)(2)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.ENTITY_FEE_REFUND,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="30 business days from determination for certified IDR entity to refund prevailing party fee.",
    ),
    "RULE-AGREEMENT-NOTICE-45CFR149.510(c)(2)": RegulatoryRule(
        rule_id="RULE-AGREEMENT-NOTICE-45CFR149.510(c)(2)",
        rule_name="Notify CMS of Negotiated Agreement",
        statutory_citation="45 CFR § 149.510(c)(2)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.AGREEMENT_NOTICE,
        duration=3,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="3 business days following settlement agreement reached after IDR initiation to notify CMS and entity.",
    ),
    "RULE-AGREEMENT-PMT-45CFR149.510(c)(2)": RegulatoryRule(
        rule_id="RULE-AGREEMENT-PMT-45CFR149.510(c)(2)",
        rule_name="Negotiated Agreement Payment Due",
        statutory_citation="45 CFR § 149.510(c)(2)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.AGREEMENT_PAYMENT,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=False,
        description="30 business days following negotiated agreement date to complete agreed payment.",
    ),
    "RULE-COOLING-OFF-SINGLE-BUNDLED": RegulatoryRule(
        rule_id="RULE-COOLING-OFF-SINGLE-BUNDLED",
        rule_name="Cooling-Off Prohibition (Single & Bundled Disputes)",
        statutory_citation="45 CFR § 149.510(c)(4)(vi)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        stage=DeadlineStage.COOLING_OFF_PROHIBITION,
        duration=90,
        basis=CalculationBasis.CALENDAR_DAYS,
        include_start_date=True,
        description="90 calendar days statutory cooling-off prohibition following determination date for single and bundled disputes.",
    ),
    "RULE-COOLING-OFF-BATCHED-LEGACY": RegulatoryRule(
        rule_id="RULE-COOLING-OFF-BATCHED-LEGACY",
        rule_name="Cooling-Off Prohibition (Legacy Batched Disputes)",
        statutory_citation="45 CFR § 149.510(c)(4)(vi)",
        source_title="Requirements for the Federal Independent Dispute Resolution Process (86 FR 55980)",
        source_url="https://www.federalregister.gov/documents/2021/10/07/2021-21441",
        publication_date=date(2021, 10, 7),
        effective_date=date(2022, 1, 1),
        applicability_date=date(2022, 1, 1),
        expiration_date=date(2026, 10, 31),
        dispute_type=DisputeType.BATCHED,
        stage=DeadlineStage.COOLING_OFF_PROHIBITION,
        duration=90,
        basis=CalculationBasis.CALENDAR_DAYS,
        include_start_date=True,
        description="90 calendar days statutory cooling-off prohibition for batched disputes with open negotiation starting prior to November 1, 2026.",
    ),
    "RULE-COOLING-OFF-BATCHED-2026": RegulatoryRule(
        rule_id="RULE-COOLING-OFF-BATCHED-2026",
        rule_name="Cooling-Off Prohibition (Batched Disputes - 2026 Operations Final Rule)",
        statutory_citation="CMS Federal IDR Operations Final Rule, 45 CFR § 149.510(c)(4)(vi)",
        source_title="Federal Independent Dispute Resolution Operations Final Rule (91 FR 33900)",
        source_url="https://www.govinfo.gov/content/pkg/FR-2026-06-04/html/2026-11140.htm",
        publication_date=date(2026, 6, 4),
        correction_url="https://www.govinfo.gov/content/pkg/FR-2026-08-28/html/2026-17622.htm",
        effective_date=date(2026, 8, 3),
        applicability_date=date(2026, 11, 1),
        dispute_type=DisputeType.BATCHED,
        stage=DeadlineStage.COOLING_OFF_PROHIBITION,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        include_start_date=True,
        description="30 business days statutory cooling-off prohibition for batched disputes with open negotiation starting on or after November 1, 2026.",
    ),
    "RULE-BATCHING-SERVICE-WINDOW-45CFR149.510(c)(3)": RegulatoryRule(
        rule_id="RULE-BATCHING-SERVICE-WINDOW-45CFR149.510(c)(3)",
        rule_name="Batching Service Window Constraint",
        statutory_citation="45 CFR § 149.510(c)(3)",
        source_title="Federal Independent Dispute Resolution Operations Final Rule (91 FR 33900)",
        source_url="https://www.govinfo.gov/content/pkg/FR-2026-06-04/html/2026-11140.htm",
        publication_date=date(2026, 6, 4),
        effective_date=date(2026, 8, 3),
        applicability_date=date(2026, 11, 1),
        stage=DeadlineStage.IDR_INITIATION,
        duration=30,
        basis=CalculationBasis.BUSINESS_DAYS,
        description="Batched items and services must have been furnished within the same 30-business-day period.",
    ),
}


def resolve_statutory_rule(
    stage: DeadlineStage,
    event_date: date,
    dispute_type: DisputeType = DisputeType.SINGLE,
    gateway_context: Optional[GatewayRegulatoryContext] = None,
    *,
    announcement: Optional[RegulatoryAnnouncement] = None,
) -> RegulatoryRule:
    """Select a supported rule from its legal event date and reviewed source."""
    if event_date is None or event_date < date(2022, 1, 1):
        raise ValueError("event_date is required and must be within supported Federal IDR history.")

    if stage in (DeadlineStage.OPEN_NEGOTIATION_PERIOD, DeadlineStage.OPEN_NEGOTIATION_RESPONSE):
        applicability = announcement.applicability_date if announcement and announcement.verification_status == "VERIFIED" else None
        if applicability and event_date >= applicability:
            rule = REGULATORY_RULE_REGISTRY["RULE-ON-PERIOD-GATEWAY-2026"].model_copy(update={
                "applicability_date": applicability, "verification_status": "VERIFIED",
            })
            if stage == DeadlineStage.OPEN_NEGOTIATION_RESPONSE:
                return rule.model_copy(update={
                    "stage": stage, "duration": 15, "rule_id": "RULE-ON-RESPONSE-GATEWAY-2026",
                    "rule_name": "Open Negotiation Response Notice",
                    "statutory_citation": "45 CFR ? 149.510(b)(1)(i)",
                })
            return rule
        if stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD:
            return REGULATORY_RULE_REGISTRY["RULE-ON-PERIOD-LEGACY"]
        raise ValueError("The revised response notice rule is not applicable.")

    if stage == DeadlineStage.COOLING_OFF_PROHIBITION:
        if dispute_type == DisputeType.BATCHED:
            key = "RULE-COOLING-OFF-BATCHED-2026" if event_date >= BATCHED_COOLING_OFF_APPLICABILITY_DATE else "RULE-COOLING-OFF-BATCHED-LEGACY"
            return REGULATORY_RULE_REGISTRY[key]
        return REGULATORY_RULE_REGISTRY["RULE-COOLING-OFF-SINGLE-BUNDLED"]

    stage_map = {
        DeadlineStage.OPEN_NEGOTIATION_INITIATION: "RULE-ON-INIT-45CFR149.510(b)(1)",
        DeadlineStage.IDR_INITIATION: "RULE-IDR-INIT-45CFR149.510(b)(2)",
        DeadlineStage.ENTITY_SELECTION: "RULE-ENTITY-SEL-45CFR149.510(c)(1)(i)",
        DeadlineStage.ENTITY_SELECTION_NOTICE: "RULE-ENTITY-NOTICE-45CFR149.510(c)(1)",
        DeadlineStage.OFFER_SUBMISSION: "RULE-OFFER-45CFR149.510(c)(1)(iv)",
        DeadlineStage.PAYMENT_DETERMINATION: "RULE-DET-45CFR149.510(c)(4)(ii)",
        DeadlineStage.PAYMENT_DUE: "RULE-PMT-DUE-45CFR149.510(c)(4)(ix)",
        DeadlineStage.ENTITY_FEE_REFUND: "RULE-FEE-REFUND-45CFR149.510(d)(2)",
        DeadlineStage.AGREEMENT_NOTICE: "RULE-AGREEMENT-NOTICE-45CFR149.510(c)(2)",
        DeadlineStage.AGREEMENT_PAYMENT: "RULE-AGREEMENT-PMT-45CFR149.510(c)(2)",
    }
    rule_id = stage_map.get(stage)
    if rule_id is None:
        raise ValueError(f"No supported statutory rule for {stage.value}.")
    rule = REGULATORY_RULE_REGISTRY[rule_id]
    if rule.verification_status != "VERIFIED" or (
        rule.applicability_date and event_date < rule.applicability_date
    ) or (rule.expiration_date and event_date > rule.expiration_date):
        raise ValueError(f"No verified statutory rule applies to {stage.value} on this date.")
    return rule


def get_batching_timing_window(
    dispute_type: DisputeType,
    as_of_date: date,
    service_start_date: Optional[date] = None,
    engine: Optional[StatutoryDeadlineEngine] = None,
    *,
    negotiation_start_date: Optional[date] = None,
) -> BatchingTimingWindow:
    if negotiation_start_date is None or service_start_date is None or not (
        date(2022, 1, 1) <= service_start_date <= negotiation_start_date <= as_of_date
    ):
        return BatchingTimingWindow(
            dispute_type=dispute_type, status="UNRESOLVED", max_line_items=None,
            service_window_business_days=None, description="Verify the first furnished service and negotiation start dates.",
        )
    if negotiation_start_date < BATCHED_COOLING_OFF_APPLICABILITY_DATE:
        return BatchingTimingWindow(
            dispute_type=dispute_type, status="HISTORICAL", max_line_items=None,
            service_window_business_days=None, rule_id="RULE-BATCHING-LEGACY",
            description="The amended service window and line limit do not apply.",
        )
    rule = REGULATORY_RULE_REGISTRY["RULE-BATCHING-SERVICE-WINDOW-45CFR149.510(c)(3)"]
    calc_engine = engine or StatutoryDeadlineEngine()
    holidays = calc_engine.get_holidays_for_years(service_start_date.year, service_start_date.year + 1)
    window_end, _ = calc_engine.add_business_days(service_start_date, rule.duration, holidays)
    return BatchingTimingWindow(
        dispute_type=dispute_type, service_window_business_days=rule.duration,
        service_window_start=service_start_date, service_window_end=window_end,
        max_line_items=50, statutory_citation="45 CFR ? 149.510(c)(4)(i)",
        rule_id=rule.rule_id, applied_rule=rule, description=rule.description,
    )


def get_nth_weekday_of_month(year: int, month: int, target_weekday: int, n: int) -> date:
    """
    Find the nth occurrence of a weekday in a given month.
    target_weekday: 0=Monday, 1=Tuesday, ..., 6=Sunday
    n: 1 for 1st, 2 for 2nd, 3 for 3rd, 4 for 4th
    """
    first_of_month = date(year, month, 1)
    day_diff = (target_weekday - first_of_month.weekday()) % 7
    first_target = first_of_month + timedelta(days=day_diff)
    return first_target + timedelta(weeks=n - 1)


def get_last_weekday_of_month(year: int, month: int, target_weekday: int) -> date:
    """Find the last occurrence of a weekday in a given month (e.g. Memorial Day)."""
    # Start at end of month (e.g. May 31) and work backwards
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    day_diff = (last_day.weekday() - target_weekday) % 7
    return last_day - timedelta(days=day_diff)


def get_us_federal_holidays(year: int) -> Dict[date, str]:
    """
    Generate official US Federal Holidays for a given calendar year with statutory observance rules.
    5 U.S.C. § 6103:
    If a holiday falls on Saturday, it is observed on Friday.
    If a holiday falls on Sunday, it is observed on Monday.
    """
    holidays: Dict[date, str] = {}

    def _add_holiday(d: date, name: str) -> None:
        observed_date = d
        if d.weekday() == 5:  # Saturday -> Friday
            observed_date = d - timedelta(days=1)
            name = f"{name} (Observed)"
        elif d.weekday() == 6:  # Sunday -> Monday
            observed_date = d + timedelta(days=1)
            name = f"{name} (Observed)"
        holidays[observed_date] = name

    # 1. New Year's Day (Jan 1)
    _add_holiday(date(year, 1, 1), "New Year's Day")

    # 2. Martin Luther King, Jr. Day (3rd Monday in January)
    _add_holiday(get_nth_weekday_of_month(year, 1, 0, 3), "Martin Luther King, Jr. Day")

    # 3. Washington's Birthday / Presidents' Day (3rd Monday in February)
    _add_holiday(get_nth_weekday_of_month(year, 2, 0, 3), "Washington's Birthday")

    # 4. Memorial Day (Last Monday in May)
    _add_holiday(get_last_weekday_of_month(year, 5, 0), "Memorial Day")

    # 5. Juneteenth National Independence Day (June 19)
    _add_holiday(date(year, 6, 19), "Juneteenth National Independence Day")

    # 6. Independence Day (July 4)
    _add_holiday(date(year, 7, 4), "Independence Day")

    # 7. Labor Day (1st Monday in September)
    _add_holiday(get_nth_weekday_of_month(year, 9, 0, 1), "Labor Day")

    # 8. Columbus Day (2nd Monday in October)
    _add_holiday(get_nth_weekday_of_month(year, 10, 0, 2), "Columbus Day")

    # 9. Veterans Day (November 11)
    _add_holiday(date(year, 11, 11), "Veterans Day")

    # 10. Thanksgiving Day (4th Thursday in November)
    _add_holiday(get_nth_weekday_of_month(year, 11, 3, 4), "Thanksgiving Day")

    # 11. Christmas Day (December 25)
    _add_holiday(date(year, 12, 25), "Christmas Day")

    return holidays


class StatutoryDeadlineEngine:
    """Deterministic statutory dispute deadline calculator."""

    def __init__(self) -> None:
        self._holiday_cache: Dict[int, Dict[date, str]] = {}

    def get_holidays_for_years(self, start_year: int, end_year: int) -> Dict[date, str]:
        """Fetch cached statutory holidays covering the span of years."""
        result: Dict[date, str] = {}
        for y in range(start_year, end_year + 1):
            if y not in self._holiday_cache:
                self._holiday_cache[y] = get_us_federal_holidays(y)
            result.update(self._holiday_cache[y])
        return result

    def is_business_day(self, d: date, holidays: Dict[date, str]) -> bool:
        """A business day is Monday through Friday, excluding official federal holidays."""
        if d.weekday() >= 5:  # Saturday or Sunday
            return False
        return d not in holidays

    def add_business_days(
        self,
        start_date: date,
        n_days: int,
        holidays: Dict[date, str],
        *,
        include_start: bool = False,
    ) -> Tuple[date, List[str]]:
        """
        Add n business days to start_date.
        Per statutory rules (e.g. 45 CFR § 149), counting begins on the day following start_date.
        Returns (due_date, list_of_holidays_observed_in_window).
        """
        current = start_date - timedelta(days=1) if include_start and n_days else start_date
        added = 0
        observed_holidays: List[str] = []

        while added < n_days:
            current += timedelta(days=1)
            if current in holidays:
                observed_holidays.append(f"{current.isoformat()}: {holidays[current]}")
            if self.is_business_day(current, holidays):
                added += 1

        return current, observed_holidays

    def count_business_days_between(
        self,
        from_date: date,
        to_date: date,
        holidays: Dict[date, str],
    ) -> int:
        """
        Count business days remaining from from_date to to_date.
        Positive if to_date > from_date, negative if to_date < from_date.
        """
        if from_date == to_date:
            return 0

        step = 1 if to_date > from_date else -1
        current = from_date
        count = 0

        while current != to_date:
            current += timedelta(days=step)
            if self.is_business_day(current, holidays):
                count += 1

        return count if step == 1 else -count

    def calculate_urgency(self, business_days_remaining: int) -> DeadlineUrgency:
        """Assign statutory urgency classification."""
        if business_days_remaining < 0:
            return DeadlineUrgency.EXPIRED
        if business_days_remaining <= 3:
            return DeadlineUrgency.CRITICAL
        if business_days_remaining <= 10:
            return DeadlineUrgency.WARNING
        return DeadlineUrgency.HEALTHY

    def evaluate_cooling_off_period(
        self,
        prior_dispute: Optional[PriorDisputeReference],
        as_of_date: date,
        holidays: Dict[date, str],
        open_neg_end: Optional[date] = None,
    ) -> CoolingOffAssessment:
        """
        Evaluate statutory cooling-off prohibition and subsequent IDR initiation window
        under 45 CFR § 149.510(c)(4)(vi) and CMS Federal IDR Operations Rules (2026).

        Statutory rules:
        - Single and legacy batched disputes: 90 calendar days, followed by 30 business days
          subsequent IDR initiation window.
        - Qualifying batches starting November 1, 2026 or later: 30 business days, followed by 4 business days
          subsequent IDR initiation window.
        - Requires same disputing payer party AND overlapping item/service code.
        - In the absence of a prior determination, cooling-off is NOT_APPLICABLE.
        """
        if (
            prior_dispute is None
            or prior_dispute.prior_determination_date > as_of_date
            or prior_dispute.same_payer_party is False
            or prior_dispute.overlapping_service_code is False
        ):
            return CoolingOffAssessment(
                status=CoolingOffStatus.NOT_APPLICABLE,
                prior_dispute_type=None,
                determination_date=None,
                prohibition_duration=0,
                prohibition_basis=CalculationBasis.CALENDAR_DAYS,
                prohibition_end_date=None,
                is_prohibited=False,
                subsequent_window_duration=0,
                subsequent_window_basis=CalculationBasis.BUSINESS_DAYS,
                subsequent_window_end_date=None,
                business_days_remaining_in_window=None,
                statutory_citation="45 CFR § 149.510(c)(4)(vi)",
                explanation=(
                    "No prior certified IDR entity payment determination exists for this payer and "
                    "service code combination. Cooling-off statutory prohibition is not applicable."
                ),
            )

        det_date = prior_dispute.prior_determination_date
        d_type = prior_dispute.prior_dispute_type

        prior_start = prior_dispute.prior_open_negotiation_start_date
        cutoff = BATCHED_COOLING_OFF_APPLICABILITY_DATE
        if (
            prior_dispute.same_payer_party is None
            or prior_dispute.overlapping_service_code is None
            or d_type is None
            or det_date < date(2022, 1, 1)
            or (prior_start is not None and not date(2022, 1, 1) <= prior_start <= det_date)
            or (d_type == DisputeType.BATCHED and det_date >= cutoff and prior_start is None)
        ):
            return CoolingOffAssessment(
                status=CoolingOffStatus.UNRESOLVED,
                prior_dispute_type=d_type,
                determination_date=det_date,
                explanation="Verify prior open negotiation, disputing parties and item or service scope.",
            )

        rule = resolve_statutory_rule(
            DeadlineStage.COOLING_OFF_PROHIBITION, prior_start or det_date, dispute_type=d_type,
        )
        proh_duration = rule.duration
        proh_basis = rule.basis
        if proh_basis == CalculationBasis.BUSINESS_DAYS:
            prohibition_end, _ = self.add_business_days(
                det_date, proh_duration, holidays, include_start=rule.include_start_date,
            )
            sub_duration = 4
        else:
            prohibition_end = det_date + timedelta(days=proh_duration - int(rule.include_start_date))
            sub_duration = 30

        sub_basis = CalculationBasis.BUSINESS_DAYS
        subsequent_window_end = None
        lookback_start = det_date
        if proh_basis == CalculationBasis.BUSINESS_DAYS:
            remaining = 30
            while remaining:
                lookback_start -= timedelta(days=1)
                if self.is_business_day(lookback_start, holidays):
                    remaining -= 1
        if open_neg_end is not None and lookback_start <= open_neg_end <= prohibition_end:
            subsequent_window_end, _ = self.add_business_days(prohibition_end, sub_duration, holidays)

        if as_of_date <= prohibition_end:
            status = CoolingOffStatus.ACTIVE_PROHIBITION
            is_prohibited = True
            c_remaining = (prohibition_end - as_of_date).days
            b_remaining = self.count_business_days_between(as_of_date, prohibition_end, holidays)
            explanation = (
                f"Statutory cooling-off period is ACTIVE through {prohibition_end.isoformat()} "
                f"({c_remaining} calendar days / {b_remaining} business days remaining) following {d_type.value} "
                f"dispute determination on {det_date.isoformat()}. Provider is legally prohibited from initiating "
                f"a subsequent Federal IDR dispute for the same payer and service code."
            )
            b_days_in_window = None
        elif subsequent_window_end is None:
            return CoolingOffAssessment(
                status=CoolingOffStatus.NOT_APPLICABLE,
                prior_dispute_type=d_type,
                determination_date=det_date,
                prohibition_end_date=prohibition_end,
                explanation="No verified current negotiation close fell within the cooling-off period.",
            )
        elif as_of_date <= subsequent_window_end:
            status = CoolingOffStatus.ELIGIBLE_FOR_SUBSEQUENT_IDR
            is_prohibited = False
            b_remaining = self.count_business_days_between(as_of_date, subsequent_window_end, holidays)
            b_days_in_window = b_remaining
            explanation = (
                f"Statutory cooling-off prohibition expired on {prohibition_end.isoformat()}. Permitted subsequent "
                f"IDR initiation window is OPEN through {subsequent_window_end.isoformat()} "
                f"({b_remaining} business days remaining under {d_type.value} rules)."
            )
        else:
            status = CoolingOffStatus.SUBSEQUENT_WINDOW_EXPIRED
            is_prohibited = False
            b_remaining = self.count_business_days_between(as_of_date, subsequent_window_end, holidays)
            b_days_in_window = b_remaining
            explanation = (
                f"Permitted subsequent IDR initiation window expired on {subsequent_window_end.isoformat()} "
                f"({abs(b_remaining)} business days past deadline). Claim is no longer eligible for subsequent "
                f"Federal IDR submission under 45 CFR § 149.510(c)(4)(vi)."
            )

        return CoolingOffAssessment(
            status=status,
            prior_dispute_type=d_type,
            determination_date=det_date,
            prior_open_negotiation_start_date=prior_start,
            prior_dispute_id=prior_dispute.prior_dispute_id,
            prohibition_duration=proh_duration,
            prohibition_basis=proh_basis,
            prohibition_end_date=prohibition_end,
            rule_effective_date=OPERATIONS_RULE_EFFECTIVE_DATE if proh_basis == CalculationBasis.BUSINESS_DAYS else None,
            rule_applicability_date=cutoff if proh_basis == CalculationBasis.BUSINESS_DAYS else None,
            is_prohibited=is_prohibited,
            subsequent_window_duration=sub_duration,
            subsequent_window_basis=sub_basis,
            subsequent_window_end_date=subsequent_window_end,
            business_days_remaining_in_window=b_days_in_window,
            statutory_citation="45 CFR § 149.510(c)(4)(vi)",
            explanation=explanation,
        )

    def compute_federal_milestones(
        self,
        remittance_date: date,
        as_of_date: date,
        open_neg_notice_date: Optional[date] = None,
        open_neg_end: Optional[date] = None,
        idr_init_date: Optional[date] = None,
        idr_entity_select_date: Optional[date] = None,
        prior_dispute: Optional[PriorDisputeReference] = None,
        rule_version: RegulatoryRuleVersion = RegulatoryRuleVersion.NSA_2026_OPERATIONS,
        additional_prior_disputes: tuple[PriorDisputeReference, ...] = (),
        payment_determination_date: Optional[date] = None,
        agreement_reached_date: Optional[date] = None,
        negotiation_rule: Optional[RegulatoryRule] = None,
        announcement: Optional[RegulatoryAnnouncement] = None,
        evidence: Optional[dict[str, ReviewedDeadlineFact]] = None,
        verified_negotiation: bool = False,
    ) -> Tuple[List[DeadlineMilestone], CoolingOffAssessment, List[str]]:
        """
        Compute full statutory dispute milestone chain under 45 CFR § 149.510 and 2026 Operations Rules.
        """
        # Collect holidays for 2-year window around remittance date
        start_year = min(remittance_date.year, as_of_date.year)
        prior_disputes = [*additional_prior_disputes]
        if prior_dispute:
            prior_disputes.append(prior_dispute)
        for dispute in prior_disputes:
            if dispute.prior_determination_date <= as_of_date:
                start_year = min(start_year, dispute.prior_determination_date.year - 1)
        end_year = max(remittance_date.year, as_of_date.year) + 2
        holidays = self.get_holidays_for_years(start_year, end_year)

        milestones: List[DeadlineMilestone] = []
        all_observed_holidays: List[str] = []

        facts = evidence or {}

        def add_milestone(stage, title, trigger, event, *, projected=False, fact=None, rule=None, filing=False):
            rule = rule or resolve_statutory_rule(stage, trigger, announcement=announcement)
            projected = projected or fact is None
            if rule.basis == CalculationBasis.BUSINESS_DAYS:
                due, observed = self.add_business_days(
                    trigger, rule.duration, holidays, include_start=rule.include_start_date,
                )
                all_observed_holidays.extend(observed)
            else:
                due = trigger + timedelta(days=rule.duration - int(rule.include_start_date))
            remaining = self.count_business_days_between(as_of_date, due, holidays)
            expired = as_of_date > due
            milestones.append(DeadlineMilestone(
                stage=stage, milestone_name=title, statutory_duration=rule.duration,
                calculation_basis=rule.basis, trigger_event=event, trigger_date=trigger,
                due_date=due, business_days_remaining=remaining,
                calendar_days_remaining=(due - as_of_date).days,
                urgency=DeadlineUrgency.EXPIRED if expired else self.calculate_urgency(remaining),
                statutory_citation=rule.statutory_citation, is_expired=expired,
                description=rule.description, is_projected=projected,
                window_start_date=self.add_business_days(trigger, 1, holidays)[0] if filing else None,
                applied_rule=None if projected else rule, trigger_evidence=fact if not projected else None,
                regulatory_announcement=announcement if rule.is_gateway_dependent and not projected else None,
                calculation_trace={
                    "include_trigger_day": rule.include_start_date,
                    "applicability": "PROJECTED" if projected else "APPLICABLE",
                    "method": rule.basis.value,
                },
            ))
            return due

        neg_init_due = add_milestone(
            DeadlineStage.OPEN_NEGOTIATION_INITIATION, "Open Negotiation Initiation Deadline",
            remittance_date, "Initial payment or denial received", fact=facts.get("remittance_date"),
        )
        neg_period_trigger = open_neg_notice_date or neg_init_due
        period_rule = negotiation_rule or resolve_statutory_rule(DeadlineStage.OPEN_NEGOTIATION_PERIOD, neg_period_trigger)
        gateway = period_rule.is_gateway_dependent
        notice_fact = facts.get("open_negotiation_gateway_submission_date" if gateway else "open_negotiation_notice_date")
        neg_period_due = add_milestone(
            DeadlineStage.OPEN_NEGOTIATION_PERIOD, "Open Negotiation Period", neg_period_trigger,
            "Required notice and remittance submitted through Gateway" if gateway else "Open Negotiation Notice First Sent",
            projected=notice_fact is None, fact=notice_fact, rule=period_rule,
        )
        actual_neg_end = open_neg_end or neg_period_due
        filing_rule = resolve_statutory_rule(DeadlineStage.IDR_INITIATION, actual_neg_end)
        if gateway:
            filing_rule = period_rule.model_copy(update={
                "stage": DeadlineStage.IDR_INITIATION, "rule_id": "RULE-IDR-INIT-GATEWAY-2026",
                "rule_name": "Federal IDR initiation notice", "duration": 4,
                "include_start_date": False, "statutory_citation": "45 CFR ? 149.510(b)(2)(i)",
                "description": "Four business days after the open negotiation period ends.",
            })
        idr_due = add_milestone(
            DeadlineStage.IDR_INITIATION, "Federal IDR Initiation Notice", actual_neg_end,
            "Expiration of Open Negotiation Period", projected=not verified_negotiation, filing=True, rule=filing_rule,
            fact=facts.get("open_negotiation_end_date") or notice_fact,
        )
        entity_due = add_milestone(
            DeadlineStage.ENTITY_SELECTION, "Certified IDR Entity Selection", idr_init_date or idr_due,
            "Notice of IDR Initiation Filed", projected=idr_init_date is None, fact=facts.get("idr_initiation_date"),
        )
        add_milestone(
            DeadlineStage.OFFER_SUBMISSION, "Final Offer & Administrative Fee Submission",
            idr_entity_select_date or entity_due, "Certified IDR Entity Finalized",
            projected=idr_entity_select_date is None, fact=facts.get("idr_entity_selection_date"),
        )
        if gateway and notice_fact:
            add_milestone(
                DeadlineStage.OPEN_NEGOTIATION_RESPONSE, "Open Negotiation Response Notice", neg_period_trigger,
                "Required notice and remittance submitted through Gateway", fact=notice_fact,
            )
        if idr_init_date:
            add_milestone(
                DeadlineStage.ENTITY_SELECTION_NOTICE, "Notify CMS of Entity Selection or Failure to Agree",
                entity_due, "Joint entity selection period ends", fact=facts.get("idr_initiation_date"),
            )
        if idr_entity_select_date:
            add_milestone(
                DeadlineStage.PAYMENT_DETERMINATION, "Certified Entity Payment Determination",
                idr_entity_select_date, "Entity selection finalized", fact=facts.get("idr_entity_selection_date"),
            )
        if payment_determination_date:
            for stage, title in (
                (DeadlineStage.PAYMENT_DUE, "Determination Payment Due"),
                (DeadlineStage.ENTITY_FEE_REFUND, "Applicable Certified Entity Fee Refund"),
            ):
                add_milestone(stage, title, payment_determination_date, "Payment determination issued",
                              fact=facts.get("payment_determination_date"))
        if agreement_reached_date and idr_init_date:
            for stage, title in (
                (DeadlineStage.AGREEMENT_NOTICE, "Notify CMS of Negotiated Agreement"),
                (DeadlineStage.AGREEMENT_PAYMENT, "Negotiated Agreement Payment Due"),
            ):
                add_milestone(stage, title, agreement_reached_date, "Agreement reached after Federal IDR initiation",
                              fact=facts.get("agreement_reached_date"))

        negotiation_close = actual_neg_end if verified_negotiation else None
        assessments = [
            (dispute, self.evaluate_cooling_off_period(dispute, as_of_date, holidays, negotiation_close))
            for dispute in prior_disputes
        ]
        unresolved = next((a for _, a in assessments if a.status == CoolingOffStatus.UNRESOLVED), None)
        relevant = [(d, a) for d, a in assessments if a.prohibition_end_date]
        relevant.sort(key=lambda item: item[0].prior_determination_date)
        cooling_assessment = self.evaluate_cooling_off_period(None, as_of_date, holidays)
        for dispute, assessment in relevant:
            previous_end = cooling_assessment.prohibition_end_date
            carried_window = cooling_assessment.subsequent_window_end_date
            if previous_end and carried_window and dispute.prior_determination_date <= previous_end:
                if assessment.prohibition_end_date > previous_end:
                    cooling_assessment = self.evaluate_cooling_off_period(
                        dispute, as_of_date, holidays, dispute.prior_determination_date
                    )
            elif (assessment.is_prohibited or assessment.subsequent_window_end_date) and (
                not previous_end or assessment.prohibition_end_date > previous_end
            ):
                cooling_assessment = assessment
        cooling_assessment = unresolved or cooling_assessment
        cooling_assessment = cooling_assessment.model_copy(update={"evaluated_prior_dispute_count": len(prior_disputes)})

        cooling_rule = None
        if cooling_assessment.prohibition_duration:
            cooling_rule = resolve_statutory_rule(
                DeadlineStage.COOLING_OFF_PROHIBITION,
                cooling_assessment.prior_open_negotiation_start_date or cooling_assessment.determination_date,
                dispute_type=cooling_assessment.prior_dispute_type,
            )
        prior_key = cooling_assessment.prior_dispute_id
        prior_determination_fact = facts.get(f"prior_determination_date:{prior_key}")
        prior_start_fact = facts.get(f"prior_open_negotiation_start_date:{prior_key}")
        cooling_trace = {
            "prior_dispute_id": prior_key,
            "applicability": "APPLICABLE" if prior_determination_fact else "PROJECTED",
            "prior_start_evidence": prior_start_fact.model_dump(mode="json") if prior_start_fact else None,
        }

        # If cooling-off prohibition is active or in subsequent window, add milestone to chain
        if cooling_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION and cooling_assessment.prohibition_end_date and cooling_assessment.determination_date:
            b_cool = self.count_business_days_between(as_of_date, cooling_assessment.prohibition_end_date, holidays)
            c_cool = (cooling_assessment.prohibition_end_date - as_of_date).days
            m_cool = DeadlineMilestone(
                stage=DeadlineStage.COOLING_OFF_PROHIBITION,
                milestone_name=f"Cooling-Off Prohibition ({cooling_assessment.prior_dispute_type.value if cooling_assessment.prior_dispute_type else 'IDR'})",
                statutory_duration=cooling_assessment.prohibition_duration,
                calculation_basis=cooling_assessment.prohibition_basis,
                trigger_event="Prior Certified IDR Determination Issued",
                trigger_date=cooling_assessment.determination_date,
                due_date=cooling_assessment.prohibition_end_date,
                business_days_remaining=b_cool,
                calendar_days_remaining=c_cool,
                urgency=DeadlineUrgency.CRITICAL if b_cool <= 3 else DeadlineUrgency.WARNING,
                statutory_citation=cooling_assessment.statutory_citation,
                is_expired=False,
                description=cooling_assessment.explanation,
                is_projected=prior_determination_fact is None,
                applied_rule=cooling_rule if prior_determination_fact else None,
                trigger_evidence=prior_determination_fact,
                calculation_trace={"method": cooling_assessment.prohibition_basis.value, "include_trigger_day": True, **cooling_trace},
            )
            milestones.append(m_cool)
        elif cooling_assessment.subsequent_window_end_date and cooling_assessment.prohibition_end_date:
            b_sub = self.count_business_days_between(as_of_date, cooling_assessment.subsequent_window_end_date, holidays)
            c_sub = (cooling_assessment.subsequent_window_end_date - as_of_date).days
            m_sub = DeadlineMilestone(
                stage=DeadlineStage.COOLING_OFF_SUBSEQUENT_WINDOW,
                milestone_name=f"Subsequent IDR Initiation Window ({cooling_assessment.prior_dispute_type.value if cooling_assessment.prior_dispute_type else 'IDR'})",
                statutory_duration=cooling_assessment.subsequent_window_duration,
                calculation_basis=cooling_assessment.subsequent_window_basis,
                trigger_event="Expiration of Statutory Cooling-Off Prohibition",
                trigger_date=cooling_assessment.prohibition_end_date,
                due_date=cooling_assessment.subsequent_window_end_date,
                business_days_remaining=b_sub,
                calendar_days_remaining=c_sub,
                urgency=DeadlineUrgency.EXPIRED if c_sub < 0 else self.calculate_urgency(b_sub),
                window_start_date=self.add_business_days(cooling_assessment.prohibition_end_date, 1, holidays)[0],
                statutory_citation=cooling_assessment.statutory_citation,
                is_expired=c_sub < 0,
                description=cooling_assessment.explanation,
                is_projected=prior_determination_fact is None,
                applied_rule=cooling_rule.model_copy(update={
                    "stage": DeadlineStage.COOLING_OFF_SUBSEQUENT_WINDOW,
                    "rule_id": f"{cooling_rule.rule_id}-SUBSEQUENT",
                    "duration": cooling_assessment.subsequent_window_duration,
                    "basis": CalculationBasis.BUSINESS_DAYS, "include_start_date": False,
                }) if cooling_rule and prior_determination_fact else None,
                trigger_evidence=prior_determination_fact,
                calculation_trace={"method": CalculationBasis.BUSINESS_DAYS.value, "include_trigger_day": False, **cooling_trace},
            )
            milestones.append(m_sub)

        # Deduplicate observed holidays list
        seen = set()
        deduped_holidays = []
        for h in all_observed_holidays:
            if h not in seen:
                seen.add(h)
                deduped_holidays.append(h)

        return milestones, cooling_assessment, deduped_holidays
