"""Agent A06: Deadline Intelligence Orchestrator.

Combines deterministic statutory date calculations (45 CFR § 149) with local Ollama
procedural risk analysis.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import logging
from . import regulatory_sources
from typing import Optional

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import (
    GATEWAY_DISPUTE_FORMS_OPERATIONAL_DATE,
    StatutoryDeadlineEngine,
    get_batching_timing_window,
    resolve_statutory_rule,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.llm_advisor import (
    DeadlineLLMAdvisorService,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineOutput,
    A06DeadlineRequest,
    CoolingOffAssessment,
    CoolingOffStatus,
    DeadlineStage,
    DeadlineUrgency,
    DisputeType,
    ReviewedDeadlineFact,
    RegulatoryRuleVersion,
    GatewayRegulatoryContext,
)

logger = logging.getLogger(__name__)


class DeadlineIntelligenceAgent:
    """Agent A06: Calculates statutory dispute deadlines and provides AI procedural advisory."""

    def __init__(
        self,
        deadline_engine: Optional[StatutoryDeadlineEngine] = None,
        llm_advisor: Optional[DeadlineLLMAdvisorService] = None,
    ) -> None:
        self.deadline_engine = deadline_engine or StatutoryDeadlineEngine()
        self.llm_advisor = llm_advisor or DeadlineLLMAdvisorService()

    def evaluate(
        self, request: A06DeadlineRequest, *, evidence: Optional[dict[str, ReviewedDeadlineFact]] = None,
        unresolved_prior_evidence: bool = False,
    ) -> A06DeadlineOutput:
        """
        Evaluate statutory deadlines for a dispute claim.
        Pure deterministic date calculations with AI procedural enhancement. Zero DB side effects.
        """
        as_of = request.as_of_date or date.today()

        facts = evidence or {}
        announcement = regulatory_sources.OPEN_NEGOTIATION_ANNOUNCEMENT
        if announcement and (announcement.verification_status != "VERIFIED" or announcement.reviewed_date > as_of):
            announcement = None
        applicability = announcement.applicability_date if announcement else None

        def verified(field: str) -> bool:
            return field in facts and facts[field].event_date == getattr(request, field)

        notice = request.open_negotiation_notice_date
        gateway_date = request.open_negotiation_gateway_submission_date
        close_date = request.open_negotiation_end_date
        jurisdiction_known = request.remittance_date >= date(2022, 1, 1)
        negotiation_rule = None
        unresolved_reason = None
        if gateway_date and not (
            applicability and gateway_date >= applicability and verified("open_negotiation_gateway_submission_date")
        ):
            unresolved_reason = "The Gateway open-negotiation rule and submission evidence are not established."
        elif notice and applicability and notice >= applicability and gateway_date is None:
            unresolved_reason = "The applicable rule requires a reviewed Gateway submission event."
        elif gateway_date and notice and applicability and notice < applicability:
            unresolved_reason = "Conflicting legacy and Gateway commencement events require review."
        elif close_date and not verified("open_negotiation_end_date"):
            unresolved_reason = "An official reviewed close event is required to override or establish negotiation close."
        elif close_date and not (notice or gateway_date) and applicability and close_date >= applicability:
            unresolved_reason = "Verify which negotiation commencement procedure governed this close."
        elif not jurisdiction_known:
            unresolved_reason = "No verified Federal IDR rule is available for this historical date."
        elif notice or gateway_date:
            negotiation_rule = resolve_statutory_rule(
                DeadlineStage.OPEN_NEGOTIATION_PERIOD, gateway_date or notice, announcement=announcement,
            )
        notice = gateway_date or notice
        verified_negotiation = any(verified(field) for field in (
            "open_negotiation_notice_date", "open_negotiation_gateway_submission_date", "open_negotiation_end_date",
        ))

        event_dates = (
            request.remittance_date,
            notice,
            request.open_negotiation_end_date,
            request.idr_initiation_date,
            request.idr_entity_selection_date,
            request.offer_submitted_date,
            request.payment_determination_date,
            request.payment_date,
        )
        observed = [event_date for event_date in event_dates if event_date is not None]
        close_events = [d for d in (request.agreement_reached_date, request.agreement_notice_date, request.dispute_withdrawn_date) if d]
        if request.statutory_regime != "FEDERAL_NSA":
            unresolved_reason = "No deadline calculator is configured for this jurisdiction."
        elif as_of.year > 9996 or observed != sorted(observed) or observed[-1] > as_of:
            unresolved_reason = "Verify the chronology of the supplied deadline events."

        elif any(event > as_of for event in close_events):
            unresolved_reason = "Verify the chronology of the supplied closure events."
        elif request.agreement_reached_date and (
            request.agreement_reached_date < (request.idr_initiation_date or request.remittance_date)
            or (request.payment_date and request.payment_date < request.agreement_reached_date)
        ):
            unresolved_reason = "Verify the agreement and payment chronology."
        elif request.agreement_notice_date and (
            not request.agreement_reached_date or request.agreement_notice_date < request.agreement_reached_date
        ):
            unresolved_reason = "An agreement notice requires a verified earlier agreement."
        elif request.agreement_reached_date and request.payment_determination_date:
            unresolved_reason = "Verify whether the dispute closed by agreement or determination."

        if unresolved_reason:
            milestones, observed_holidays = [], []
            cooling_assessment = CoolingOffAssessment(
                status=CoolingOffStatus.UNRESOLVED, explanation=unresolved_reason
            )
        else:
            milestones, cooling_assessment, observed_holidays = self.deadline_engine.compute_federal_milestones(
                remittance_date=request.remittance_date,
                as_of_date=as_of,
                open_neg_notice_date=notice,
                open_neg_end=request.open_negotiation_end_date,
                idr_init_date=request.idr_initiation_date,
                idr_entity_select_date=request.idr_entity_selection_date,
                prior_dispute=None if unresolved_prior_evidence else request.prior_dispute,
                rule_version=request.regulatory_rule_version,
                additional_prior_disputes=() if unresolved_prior_evidence else tuple(request.additional_prior_disputes),
                payment_determination_date=request.payment_determination_date,
                agreement_reached_date=request.agreement_reached_date,
                negotiation_rule=negotiation_rule, announcement=announcement,
                evidence=facts, verified_negotiation=verified_negotiation,
            )

        override = request.approved_deadline_override
        if override and not unresolved_reason:
            allowed_stages = {
                DeadlineStage.OPEN_NEGOTIATION_INITIATION, DeadlineStage.IDR_INITIATION,
                DeadlineStage.ENTITY_SELECTION, DeadlineStage.ENTITY_SELECTION_NOTICE,
                DeadlineStage.OFFER_SUBMISSION, DeadlineStage.COOLING_OFF_SUBSEQUENT_WINDOW,
            }
            index = next((i for i, m in enumerate(milestones) if m.stage == override.stage and not m.is_projected), None)
            if override.stage not in allowed_stages or index is None:
                unresolved_reason = "Verify the stage and trigger for the approved deadline override."
            else:
                milestone = milestones[index]
                if override.due_date < milestone.due_date:
                    unresolved_reason = "The approved extension date precedes the standard due date."
                else:
                    holidays = self.deadline_engine.get_holidays_for_years(
                        min(as_of.year, override.due_date.year), max(as_of.year, override.due_date.year) + 1,
                    )
                    remaining = self.deadline_engine.count_business_days_between(as_of, override.due_date, holidays)
                    expired = as_of > override.due_date
                    milestones[index] = milestone.model_copy(update={
                        "due_date": override.due_date,
                        "business_days_remaining": remaining,
                        "calendar_days_remaining": (override.due_date - as_of).days,
                        "is_expired": expired,
                        "urgency": DeadlineUrgency.EXPIRED if expired else self.deadline_engine.calculate_urgency(remaining),
                        "override_evidence_ref": override.evidence_ref,
                        "calculation_trace": {
                            **milestone.calculation_trace,
                            "standard_due_date": milestone.due_date.isoformat(),
                            "override": override.model_dump(mode="json"),
                            "override_event": facts["official_relief"].model_dump(mode="json") if "official_relief" in facts else None,
                        },
                    })

        current_stage = DeadlineStage.OPEN_NEGOTIATION_INITIATION
        if request.agreement_reached_date and request.idr_initiation_date:
            current_stage = DeadlineStage.AGREEMENT_PAYMENT if request.agreement_notice_date else DeadlineStage.AGREEMENT_NOTICE
        elif request.payment_determination_date:
            current_stage = DeadlineStage.PAYMENT_DUE
        elif request.offer_submitted_date:
            current_stage = DeadlineStage.PAYMENT_DETERMINATION
        elif request.idr_entity_selection_date:
            current_stage = DeadlineStage.OFFER_SUBMISSION
        elif request.idr_initiation_date:
            current_stage = DeadlineStage.ENTITY_SELECTION
            selection = next((m for m in milestones if m.stage == current_stage), None)
            if selection and selection.is_expired:
                current_stage = DeadlineStage.ENTITY_SELECTION_NOTICE
        elif close_date or notice:
            period = next((m for m in milestones if m.stage == DeadlineStage.OPEN_NEGOTIATION_PERIOD), None)
            current_stage = DeadlineStage.OPEN_NEGOTIATION_PERIOD
            if close_date or (period and as_of > period.due_date):
                current_stage = DeadlineStage.IDR_INITIATION

        if current_stage == DeadlineStage.IDR_INITIATION:
            if unresolved_prior_evidence:
                unresolved_reason = "Verify the prior determination, negotiation start and matching facts."
            elif not verified_negotiation:
                unresolved_reason = unresolved_reason or "Reviewed negotiation commencement or close evidence is required."
            elif cooling_assessment.status == CoolingOffStatus.UNRESOLVED:
                unresolved_reason = cooling_assessment.explanation
            elif cooling_assessment.is_prohibited:
                current_stage = DeadlineStage.COOLING_OFF_PROHIBITION
            elif cooling_assessment.subsequent_window_end_date:
                current_stage = DeadlineStage.COOLING_OFF_SUBSEQUENT_WINDOW

        next_milestone = next(
            (m for m in milestones if m.stage == current_stage and not m.is_projected),
            None,
        ) if not unresolved_reason else None
        closed = bool(
            request.dispute_withdrawn_date
            or (request.agreement_reached_date and not request.idr_initiation_date)
            or (request.payment_date and current_stage in (DeadlineStage.PAYMENT_DUE, DeadlineStage.AGREEMENT_PAYMENT))
        )
        if closed:
            next_milestone = None
        if next_milestone is None and not closed and not unresolved_reason:
            unresolved_reason = "Reviewed evidence is required for the current milestone."
        overall_urgency = next_milestone.urgency if next_milestone else None
        is_expired = next_milestone.is_expired if next_milestone else False
        next_deadline_name = next_milestone.milestone_name if next_milestone else None
        next_deadline_date = next_milestone.due_date if next_milestone else None
        business_days_remaining = next_milestone.business_days_remaining if next_milestone else None

        # 3. AI Procedural Advisory via local Ollama / Grok / Fallback
        narrative = ""
        actions = []
        is_llm = False

        if closed and not unresolved_reason:
            narrative = "A closing event has been recorded for this dispute."
        elif not next_milestone:
            narrative = unresolved_reason or "Verify the required event before calculating a deadline."
        elif next_milestone.window_start_date and as_of < next_milestone.window_start_date:
            narrative = f"The filing window opens on {next_milestone.window_start_date.isoformat()}."
        elif current_stage in (
            DeadlineStage.PAYMENT_DUE, DeadlineStage.PAYMENT_DETERMINATION,
            DeadlineStage.AGREEMENT_NOTICE, DeadlineStage.AGREEMENT_PAYMENT,
        ):
            narrative = (
                f"{next_deadline_name} was due on {next_deadline_date.isoformat()}."
                if is_expired else f"{next_deadline_name} is due on {next_deadline_date.isoformat()}."
            )
        elif request.include_llm_narrative:
            narrative, actions, is_llm = self.llm_advisor.generate_narrative(
                claim_id=str(request.claim_id),
                current_stage=current_stage.value,
                next_deadline_name=next_deadline_name,
                next_deadline_date=next_deadline_date,
                business_days_remaining=business_days_remaining,
                overall_urgency=overall_urgency.value,
                statutory_regime=request.statutory_regime,
                dispute_type=request.dispute_type.value,
                cooling_off_explanation=cooling_assessment.explanation,
                is_cooling_off_prohibited=current_stage == DeadlineStage.COOLING_OFF_PROHIBITION,
            )
        else:
            narrative, actions, is_llm = self.llm_advisor._generate_deterministic_narrative(
                current_stage=current_stage.value,
                next_deadline_name=next_deadline_name,
                next_deadline_date=next_deadline_date,
                business_days_remaining=business_days_remaining,
                overall_urgency=overall_urgency.value,
                statutory_regime=request.statutory_regime,
                dispute_type=request.dispute_type.value,
                cooling_off_explanation=cooling_assessment.explanation,
                is_cooling_off_prohibited=current_stage == DeadlineStage.COOLING_OFF_PROHIBITION,
            )

        batching_window = None
        if request.dispute_type == DisputeType.BATCHED:
            batching_window = get_batching_timing_window(
                dispute_type=request.dispute_type,
                as_of_date=as_of,
                service_start_date=request.first_service_date if not unresolved_reason and verified("first_service_date") else None,
                negotiation_start_date=notice if (
                    verified("open_negotiation_notice_date") or verified("open_negotiation_gateway_submission_date")
                ) else None,
                engine=self.deadline_engine,
            )
            if batching_window.status == "CALCULATED":
                batching_window = batching_window.model_copy(update={
                    "first_service_evidence": facts.get("first_service_date"),
                    "negotiation_start_evidence": facts.get(
                        "open_negotiation_gateway_submission_date" if gateway_date else "open_negotiation_notice_date"
                    ),
                })

        deduped_rule_ids = list(dict.fromkeys(
            milestone.applied_rule.rule_id for milestone in milestones if milestone.applied_rule and not milestone.is_projected
        ))

        applied_rules = [m.applied_rule for m in milestones if m.applied_rule is not None]
        if batching_window and batching_window.applied_rule:
            applied_rules.append(batching_window.applied_rule)
        rule_family = None
        if applied_rules:
            rule_family = (
                RegulatoryRuleVersion.NSA_2026_OPERATIONS
                if any(rule.publication_date.year == 2026 for rule in applied_rules)
                else RegulatoryRuleVersion.NSA_2022_INTERIM
            )

        return A06DeadlineOutput(
            agent_id="A06_DEADLINE_INTELLIGENCE",
            claim_id=request.claim_id,
            organization_id=request.organization_id,
            trigger_date=request.remittance_date,
            receipt_evidence_ref=request.receipt_evidence_ref,
            as_of_date=as_of,
            statutory_regime=request.statutory_regime,
            state_of_service=request.state_of_service,
            dispute_type=request.dispute_type,
            regulatory_rule_version=rule_family,
            current_dispute_stage=current_stage,
            milestones=milestones,
            cooling_off_assessment=cooling_assessment,
            next_deadline_name=next_deadline_name,
            next_deadline_date=next_deadline_date,
            business_days_to_next_deadline=business_days_remaining,
            overall_urgency=overall_urgency,
            is_expired=is_expired,
            holidays_observed_in_window=observed_holidays,
            llm_enhanced=is_llm,
            procedural_narrative=narrative,
            recommended_actions=actions,
            evaluated_at=datetime.now(timezone.utc),
            unresolved_reason=unresolved_reason,
            assessment_status="UNRESOLVED" if unresolved_reason else "CLOSED" if closed else "CALCULATED",
            applicable_rule_ids=deduped_rule_ids,
            batching_timing_window=batching_window,
            gateway_regulatory_context=GatewayRegulatoryContext(
                dispute_forms_operational=as_of >= GATEWAY_DISPUTE_FORMS_OPERATIONAL_DATE,
                dispute_forms_operational_date=GATEWAY_DISPUTE_FORMS_OPERATIONAL_DATE,
                open_negotiation_portal_announced=applicability is not None,
                open_negotiation_announcement_date=announcement.publication_date if applicability else None,
            ),

        )
