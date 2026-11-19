"""Deterministic statutory calendar engine for Agent A06: Deadline Intelligence.

Implements business day calculation, official US Federal statutory holidays (5 U.S.C. § 6103),
weekend exclusion, and statutory dispute deadlines under 45 CFR § 149.510.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    CalculationBasis,
    CoolingOffAssessment,
    CoolingOffStatus,
    DeadlineMilestone,
    DeadlineStage,
    DeadlineUrgency,
    DisputeType,
    PriorDisputeReference,
    RegulatoryRuleVersion,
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
    ) -> Tuple[date, List[str]]:
        """
        Add n business days to start_date.
        Per statutory rules (e.g. 45 CFR § 149), counting begins on the day following start_date.
        Returns (due_date, list_of_holidays_observed_in_window).
        """
        current = start_date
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
    ) -> CoolingOffAssessment:
        """
        Evaluate statutory cooling-off prohibition and subsequent IDR initiation window
        under 45 CFR § 149.510(c)(4)(vi) and CMS Federal IDR Operations Rules (2026).

        Statutory rules:
        - Single dispute: 90 calendar days cooling-off prohibition, followed by 30 business days
          subsequent IDR initiation window.
        - Batched dispute: 30 business days cooling-off prohibition, followed by 4 business days
          subsequent IDR initiation window.
        - Requires same disputing payer party AND overlapping item/service code.
        - In the absence of a prior determination, cooling-off is NOT_APPLICABLE.
        """
        if (
            prior_dispute is None
            or prior_dispute.prior_determination_date is None
            or not prior_dispute.same_payer_party
            or not prior_dispute.overlapping_service_code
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

        if d_type == DisputeType.BATCHED:
            # Batched: 30 business days prohibition, then 4 business days window
            prohibition_end, _ = self.add_business_days(det_date, 30, holidays)
            subsequent_window_end, _ = self.add_business_days(prohibition_end, 4, holidays)
            proh_duration = 30
            proh_basis = CalculationBasis.BUSINESS_DAYS
            sub_duration = 4
            sub_basis = CalculationBasis.BUSINESS_DAYS
        else:
            # Single: 90 calendar days prohibition, then 30 business days window
            prohibition_end = det_date + timedelta(days=90)
            subsequent_window_end, _ = self.add_business_days(prohibition_end, 30, holidays)
            proh_duration = 90
            proh_basis = CalculationBasis.CALENDAR_DAYS
            sub_duration = 30
            sub_basis = CalculationBasis.BUSINESS_DAYS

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
            prohibition_duration=proh_duration,
            prohibition_basis=proh_basis,
            prohibition_end_date=prohibition_end,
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
    ) -> Tuple[List[DeadlineMilestone], CoolingOffAssessment, List[str]]:
        """
        Compute full statutory dispute milestone chain under 45 CFR § 149.510 and 2026 Operations Rules.
        """
        # Collect holidays for 2-year window around remittance date
        start_year = min(remittance_date.year, as_of_date.year)
        if prior_dispute and prior_dispute.prior_determination_date:
            start_year = min(start_year, prior_dispute.prior_determination_date.year)
        end_year = max(remittance_date.year, as_of_date.year) + 2
        holidays = self.get_holidays_for_years(start_year, end_year)

        milestones: List[DeadlineMilestone] = []
        all_observed_holidays: List[str] = []

        # 1. Open Negotiation Initiation Deadline (30 business days)
        # 45 CFR § 149.510(b)(1): Begins the business day following initial payment or notice of denial
        neg_init_trigger = remittance_date
        neg_init_due, h1 = self.add_business_days(neg_init_trigger, 30, holidays)
        all_observed_holidays.extend(h1)

        b_days_init = self.count_business_days_between(as_of_date, neg_init_due, holidays)
        c_days_init = (neg_init_due - as_of_date).days
        urgency_init = self.calculate_urgency(b_days_init)

        m1 = DeadlineMilestone(
            stage=DeadlineStage.OPEN_NEGOTIATION_INITIATION,
            milestone_name="Open Negotiation Initiation Deadline",
            statutory_duration=30,
            calculation_basis=CalculationBasis.BUSINESS_DAYS,
            trigger_event="Payer Initial Payment or Notice of Denial Received",
            trigger_date=neg_init_trigger,
            due_date=neg_init_due,
            business_days_remaining=b_days_init,
            calendar_days_remaining=c_days_init,
            urgency=urgency_init,
            statutory_citation="45 CFR § 149.510(b)(1)",
            is_expired=(b_days_init < 0),
            description="30-business-day statutory window to submit Notice of Open Negotiation and Remittance via Federal IDR Portal.",
        )
        milestones.append(m1)

        # 2. Active Open Negotiation Period (30 business days)
        # Under 2026 rules, begins when open negotiation notice is submitted via Federal IDR portal
        neg_period_trigger = open_neg_notice_date or neg_init_trigger
        neg_period_due, h2 = self.add_business_days(neg_period_trigger, 30, holidays)
        all_observed_holidays.extend(h2)

        b_days_period = self.count_business_days_between(as_of_date, neg_period_due, holidays)
        c_days_period = (neg_period_due - as_of_date).days
        urgency_period = self.calculate_urgency(b_days_period)

        m2 = DeadlineMilestone(
            stage=DeadlineStage.OPEN_NEGOTIATION_PERIOD,
            milestone_name="Open Negotiation Period",
            statutory_duration=30,
            calculation_basis=CalculationBasis.BUSINESS_DAYS,
            trigger_event="Open Negotiation Notice Submitted via Federal IDR Portal",
            trigger_date=neg_period_trigger,
            due_date=neg_period_due,
            business_days_remaining=b_days_period,
            calendar_days_remaining=c_days_period,
            urgency=urgency_period,
            statutory_citation="45 CFR § 149.510(b)(1)",
            is_expired=(b_days_period < 0),
            description="30-business-day statutory open negotiation period between provider and payer.",
        )
        milestones.append(m2)

        # 3. Federal IDR Initiation Deadline (4 business days)
        # 45 CFR § 149.510(b)(2): Within 4 business days after open negotiation period ends
        actual_neg_end = open_neg_end or neg_period_due
        idr_due, h3 = self.add_business_days(actual_neg_end, 4, holidays)
        all_observed_holidays.extend(h3)

        b_days_idr = self.count_business_days_between(as_of_date, idr_due, holidays)
        c_days_idr = (idr_due - as_of_date).days
        urgency_idr = self.calculate_urgency(b_days_idr)

        m3 = DeadlineMilestone(
            stage=DeadlineStage.IDR_INITIATION,
            milestone_name="Federal IDR Initiation Notice",
            statutory_duration=4,
            calculation_basis=CalculationBasis.BUSINESS_DAYS,
            trigger_event="Expiration of Open Negotiation Period",
            trigger_date=actual_neg_end,
            due_date=idr_due,
            business_days_remaining=b_days_idr,
            calendar_days_remaining=c_days_idr,
            urgency=urgency_idr,
            statutory_citation="45 CFR § 149.510(b)(2)",
            is_expired=(b_days_idr < 0),
            description="Mandatory 4-business-day window to file Notice of IDR Initiation with CMS and opposing party.",
        )
        milestones.append(m3)

        # 4. Certified IDR Entity Selection Deadline (3 business days)
        # 45 CFR § 149.510(c)(1)(i): Within 3 business days following IDR initiation
        actual_idr_init = idr_init_date or idr_due
        entity_due, h4 = self.add_business_days(actual_idr_init, 3, holidays)
        all_observed_holidays.extend(h4)

        b_days_entity = self.count_business_days_between(as_of_date, entity_due, holidays)
        c_days_entity = (entity_due - as_of_date).days
        urgency_entity = self.calculate_urgency(b_days_entity)

        m4 = DeadlineMilestone(
            stage=DeadlineStage.ENTITY_SELECTION,
            milestone_name="Certified IDR Entity Selection",
            statutory_duration=3,
            calculation_basis=CalculationBasis.BUSINESS_DAYS,
            trigger_event="Notice of IDR Initiation Filed",
            trigger_date=actual_idr_init,
            due_date=entity_due,
            business_days_remaining=b_days_entity,
            calendar_days_remaining=c_days_entity,
            urgency=urgency_entity,
            statutory_citation="45 CFR § 149.510(c)(1)(i)",
            is_expired=(b_days_entity < 0),
            description="Joint selection of certified IDR entity or default CMS random assignment.",
        )
        milestones.append(m4)

        # 5. Final Offer & Admin Fee Submission (10 business days)
        # 45 CFR § 149.510(c)(1)(iv): Within 10 business days of IDR entity selection
        actual_entity_select = idr_entity_select_date or entity_due
        offer_due, h5 = self.add_business_days(actual_entity_select, 10, holidays)
        all_observed_holidays.extend(h5)

        b_days_offer = self.count_business_days_between(as_of_date, offer_due, holidays)
        c_days_offer = (offer_due - as_of_date).days
        urgency_offer = self.calculate_urgency(b_days_offer)

        m5 = DeadlineMilestone(
            stage=DeadlineStage.OFFER_SUBMISSION,
            milestone_name="Final Offer & Administrative Fee Submission",
            statutory_duration=10,
            calculation_basis=CalculationBasis.BUSINESS_DAYS,
            trigger_event="Certified IDR Entity Finalized",
            trigger_date=actual_entity_select,
            due_date=offer_due,
            business_days_remaining=b_days_offer,
            calendar_days_remaining=c_days_offer,
            urgency=urgency_offer,
            statutory_citation="45 CFR § 149.510(c)(1)(iv)",
            is_expired=(b_days_offer < 0),
            description="Submission of final payment offer, $15.00 administrative fee, and supporting documentation.",
        )
        milestones.append(m5)

        # 6. Evaluate statutory cooling-off assessment
        cooling_assessment = self.evaluate_cooling_off_period(
            prior_dispute=prior_dispute,
            as_of_date=as_of_date,
            holidays=holidays,
        )

        # If cooling-off prohibition is active or in subsequent window, add milestone to chain
        if cooling_assessment.status == CoolingOffStatus.ACTIVE_PROHIBITION and cooling_assessment.prohibition_end_date:
            b_cool = self.count_business_days_between(as_of_date, cooling_assessment.prohibition_end_date, holidays)
            c_cool = (cooling_assessment.prohibition_end_date - as_of_date).days
            m_cool = DeadlineMilestone(
                stage=DeadlineStage.COOLING_OFF_PROHIBITION,
                milestone_name=f"Cooling-Off Prohibition ({cooling_assessment.prior_dispute_type.value if cooling_assessment.prior_dispute_type else 'IDR'})",
                statutory_duration=cooling_assessment.prohibition_duration,
                calculation_basis=cooling_assessment.prohibition_basis,
                trigger_event="Prior Certified IDR Determination Issued",
                trigger_date=cooling_assessment.determination_date or as_of_date,
                due_date=cooling_assessment.prohibition_end_date,
                business_days_remaining=b_cool,
                calendar_days_remaining=c_cool,
                urgency=DeadlineUrgency.CRITICAL if b_cool <= 3 else DeadlineUrgency.WARNING,
                statutory_citation=cooling_assessment.statutory_citation,
                is_expired=False,
                description=cooling_assessment.explanation,
            )
            milestones.append(m_cool)
        elif cooling_assessment.status == CoolingOffStatus.ELIGIBLE_FOR_SUBSEQUENT_IDR and cooling_assessment.subsequent_window_end_date:
            b_sub = self.count_business_days_between(as_of_date, cooling_assessment.subsequent_window_end_date, holidays)
            c_sub = (cooling_assessment.subsequent_window_end_date - as_of_date).days
            m_sub = DeadlineMilestone(
                stage=DeadlineStage.COOLING_OFF_SUBSEQUENT_WINDOW,
                milestone_name=f"Subsequent IDR Initiation Window ({cooling_assessment.prior_dispute_type.value if cooling_assessment.prior_dispute_type else 'IDR'})",
                statutory_duration=cooling_assessment.subsequent_window_duration,
                calculation_basis=cooling_assessment.subsequent_window_basis,
                trigger_event="Expiration of Statutory Cooling-Off Prohibition",
                trigger_date=cooling_assessment.prohibition_end_date or as_of_date,
                due_date=cooling_assessment.subsequent_window_end_date,
                business_days_remaining=b_sub,
                calendar_days_remaining=c_sub,
                urgency=self.calculate_urgency(b_sub),
                statutory_citation=cooling_assessment.statutory_citation,
                is_expired=False,
                description=cooling_assessment.explanation,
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
