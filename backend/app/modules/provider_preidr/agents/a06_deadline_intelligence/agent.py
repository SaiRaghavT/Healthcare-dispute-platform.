"""Agent A06: Deadline Intelligence Orchestrator.

Combines deterministic statutory date calculations (45 CFR § 149) with local Ollama
procedural risk analysis.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import logging
from typing import Optional

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import (
    StatutoryDeadlineEngine,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.llm_advisor import (
    DeadlineLLMAdvisorService,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineOutput,
    A06DeadlineRequest,
    DeadlineStage,
    DeadlineUrgency,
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

    def evaluate(self, request: A06DeadlineRequest) -> A06DeadlineOutput:
        """
        Evaluate statutory deadlines for a dispute claim.
        Pure deterministic date calculations with AI procedural enhancement. Zero DB side effects.
        """
        as_of = request.as_of_date or date.today()

        # 1. Deterministic statutory milestone and cooling-off calculation
        milestones, cooling_assessment, observed_holidays = self.deadline_engine.compute_federal_milestones(
            remittance_date=request.remittance_date,
            as_of_date=as_of,
            open_neg_notice_date=request.open_negotiation_notice_date,
            open_neg_end=request.open_negotiation_end_date,
            idr_init_date=request.idr_initiation_date,
            idr_entity_select_date=request.idr_entity_selection_date,
            prior_dispute=request.prior_dispute,
            rule_version=request.regulatory_rule_version,
        )

        # 2. Determine current dispute stage and next active deadline
        next_milestone = None
        current_stage = DeadlineStage.OPEN_NEGOTIATION_INITIATION

        # If cooling-off prohibition is active, it strictly overrides the stage
        if cooling_assessment.is_prohibited:
            current_stage = DeadlineStage.COOLING_OFF_PROHIBITION
        elif request.idr_entity_selection_date:
            current_stage = DeadlineStage.OFFER_SUBMISSION
        elif request.idr_initiation_date:
            current_stage = DeadlineStage.ENTITY_SELECTION
        elif request.open_negotiation_end_date:
            current_stage = DeadlineStage.IDR_INITIATION
        elif request.open_negotiation_notice_date:
            current_stage = DeadlineStage.OPEN_NEGOTIATION_PERIOD
        else:
            # Stage based on first unexpired milestone
            for m in milestones:
                if not m.is_expired:
                    current_stage = m.stage
                    break
            else:
                current_stage = milestones[-1].stage

        # Match next active milestone for current stage
        for m in milestones:
            if m.stage == current_stage:
                next_milestone = m
                break
        if not next_milestone:
            next_milestone = milestones[0]

        overall_urgency = next_milestone.urgency
        is_expired = next_milestone.is_expired
        next_deadline_name = next_milestone.milestone_name
        next_deadline_date = next_milestone.due_date
        business_days_remaining = next_milestone.business_days_remaining

        # 3. AI Procedural Advisory via local Ollama / Grok / Fallback
        narrative = ""
        actions = []
        is_llm = False

        if request.include_llm_narrative:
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
                is_cooling_off_prohibited=cooling_assessment.is_prohibited,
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
                is_cooling_off_prohibited=cooling_assessment.is_prohibited,
            )

        return A06DeadlineOutput(
            agent_id="A06_DEADLINE_INTELLIGENCE",
            claim_id=request.claim_id,
            organization_id=request.organization_id,
            trigger_date=request.remittance_date,
            statutory_regime=request.statutory_regime,
            state_of_service=request.state_of_service,
            dispute_type=request.dispute_type,
            regulatory_rule_version=request.regulatory_rule_version,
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
        )
