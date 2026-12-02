"""Typed server dependencies. API payloads cannot supply callbacks, policy or upstream pins."""
from pydantic import BaseModel,ConfigDict
from .agents.py15_negotiation_strategy.schemas import NegotiationAssessmentRequest
from .agents.py15_negotiation_strategy.integration_schemas import TrustedNegotiationContext,PY13NegotiationContext
from .agents.py15_negotiation_strategy.governance_schemas import TrustedNegotiationGovernanceContext,NegotiationPolicyRegistry
from .agents.py13_dispute_triage.integration_schemas import (
    PY05TriageContext,PY07TriageContext,PY08TriageContext,PY11TriageContext,PY12TriageContext,
)


class NegotiationRuntime(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    request:NegotiationAssessmentRequest
    context:TrustedNegotiationContext
    governance:TrustedNegotiationGovernanceContext
    registry:NegotiationPolicyRegistry
    py05:PY05TriageContext
    py07:PY07TriageContext
    py08:PY08TriageContext
    py11:PY11TriageContext
    py12:PY12TriageContext
    py13:PY13NegotiationContext
