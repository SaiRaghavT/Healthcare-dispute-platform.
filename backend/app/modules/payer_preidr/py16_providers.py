"""Typed server dependencies for PY-16. Client payloads cannot supply callbacks, policies, or pins."""
from pydantic import BaseModel, ConfigDict

from .agents.py16_idr_readiness.governance_schemas import (
    ReadinessPolicyRegistry,
    TrustedReadinessGovernanceContext,
)
from .agents.py16_idr_readiness.integration_schemas import (
    PY05ReadinessContext,
    PY07ReadinessContext,
    PY08ReadinessContext,
    PY11ReadinessContext,
    PY12ReadinessContext,
    PY13ReadinessContext,
    PY15OutcomeHistoryContext,
    PY15ReadinessContext,
    ReadinessApplicabilityInputs,
    TrustedReadinessContext,
)
from .agents.py16_idr_readiness.schemas import PY16Request


class ReadinessRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request: PY16Request
    context: TrustedReadinessContext
    governance: TrustedReadinessGovernanceContext
    registry: ReadinessPolicyRegistry
    py05: PY05ReadinessContext
    py07: PY07ReadinessContext
    py08: PY08ReadinessContext
    py11: PY11ReadinessContext
    py12: PY12ReadinessContext
    py13: PY13ReadinessContext
    py15: PY15ReadinessContext
    py15_history: PY15OutcomeHistoryContext
    applicability_inputs: ReadinessApplicabilityInputs | None = None
