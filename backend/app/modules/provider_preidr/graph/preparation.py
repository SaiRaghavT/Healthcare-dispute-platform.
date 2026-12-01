"""Explicit single-claim preparation stages for the shared workflow."""

from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, select

from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import ContractPricingAgent
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import ContractPricingRequest
from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import FinancialConsolidationRequest
from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import CreateNegotiationStrategy
from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import PayerCohortRequest
from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import PrepareIdrPackageRequest
from backend.app.modules.provider_preidr.models.deadline_assessment import DeadlineAssessment, DeadlineEvent
from backend.app.modules.provider_preidr.services.A12_financial_analysis.service import run_financial_consolidation
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.strategy import run_negotiation_strategy
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.service import run_payer_profile
from backend.app.modules.provider_preidr.services.A15_idr_preparation.service import save_idr_draft


class PreparationStage(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PricingStage(PreparationStage):
    stage: Literal["a11"]
    inputs: ContractPricingRequest


class FinancialStage(PreparationStage):
    stage: Literal["a12"]
    inputs: FinancialConsolidationRequest


class StrategyStage(PreparationStage):
    stage: Literal["a13"]
    inputs: CreateNegotiationStrategy


class PayerStage(PreparationStage):
    stage: Literal["a14"]
    inputs: PayerCohortRequest


class PackageStage(PreparationStage):
    stage: Literal["a15"]
    inputs: PrepareIdrPackageRequest


PreparationRequest = Annotated[
    PricingStage | FinancialStage | StrategyStage | PayerStage | PackageStage,
    Field(discriminator="stage"),
]


def node_a11_pricing(state: dict) -> dict:
    result = ContractPricingAgent().analyze_and_persist_candidates(
        request=state["preparation_request"].inputs,
        organization_id=state["organization_id"], db=state["db_session"],
    )
    return {"preparation_result": result.model_dump(mode="json")}


def node_a12_financial(state: dict) -> dict:
    request = state["preparation_request"].inputs
    if tuple(reference.claim_id for reference in request.claims) != (state["claim_id"],):
        raise ValueError("Select the exact saved A02/A03 results for this workflow claim.")
    saved = run_financial_consolidation(
        state["db_session"], request=request, organization_id=state["organization_id"],
        created_by=state["actor_user_id"], consolidation_id=uuid4(), version=1,
    )
    return {"preparation_result": saved.model_dump(mode="json")}


def node_a13_strategy(state: dict) -> dict:
    saved = run_negotiation_strategy(
        state["db_session"], request=state["preparation_request"].inputs,
        organization_id=state["organization_id"], created_by=state["actor_user_id"],
        strategy_id=uuid4(), expected_claim_id=state["claim_id"],
    )
    return {"preparation_result": saved.model_dump(mode="json")}


def node_a14_payer(state: dict) -> dict:
    request = state["preparation_request"].inputs
    if (
        state["claim_id"] not in request.claim_ids
        or str(request.payer_organization_id) != state["canonical_claim"].get("payer_organization_id")
    ):
        raise ValueError("The payer cohort must include this claim and match its payer.")
    saved = run_payer_profile(
        state["db_session"], request=request, organization_id=state["organization_id"],
        created_by=state["actor_user_id"], profile_id=uuid4(), version=1,
    )
    return {"preparation_result": saved.model_dump(mode="json")}


def node_a15_package(state: dict) -> dict:
    request = state["preparation_request"].inputs
    db = state["db_session"]
    close_event = db.scalar(
        select(DeadlineEvent.event_id)
        .join(DeadlineAssessment, DeadlineAssessment.canonical_claim_id == DeadlineEvent.canonical_claim_id)
        .where(
            DeadlineAssessment.assessment_id == request.deadline_assessment_id,
            DeadlineEvent.canonical_claim_id == state["claim_id"],
            DeadlineEvent.scope_key == str(request.dispute_id),
            DeadlineEvent.event_type == "OPEN_NEGOTIATION_CLOSED",
            DeadlineEvent.created_at <= DeadlineAssessment.created_at,
            DeadlineAssessment.inputs["open_negotiation_end_date"].astext == cast(DeadlineEvent.event_date, String),
        )
        .limit(1)
    )
    if close_event is None:
        raise ValueError("Record the reviewed negotiation close and save a current A06 assessment before preparing A15.")
    saved = save_idr_draft(
        db, request=request, organization_id=state["organization_id"],
        created_by=state["actor_user_id"], package_id=uuid4(), version=1,
        expected_claim_id=state["claim_id"],
    )
    return {"preparation_result": saved.model_dump(mode="json")}


PREPARATION_NODES = {
    "a11": node_a11_pricing,
    "a12": node_a12_financial,
    "a13": node_a13_strategy,
    "a14": node_a14_payer,
    "a15": node_a15_package,
}
