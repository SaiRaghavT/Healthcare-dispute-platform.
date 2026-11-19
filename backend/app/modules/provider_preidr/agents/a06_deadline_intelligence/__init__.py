"""Agent A06: Deadline Intelligence Package.

Calculates deterministic statutory dispute deadlines under the No Surprises Act (45 CFR § 149)
and applicable state specified laws, powered by system local Ollama LLM and deterministic date logic.
"""

from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import (
    DeadlineIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.calendar_rules import (
    StatutoryDeadlineEngine,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.llm_advisor import (
    DeadlineLLMAdvisorService,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.router import (
    router,
)
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineOutput,
    A06DeadlineRequest,
    CalculationBasis,
    DeadlineMilestone,
    DeadlineStage,
    DeadlineUrgency,
)

__all__ = [
    "DeadlineIntelligenceAgent",
    "StatutoryDeadlineEngine",
    "DeadlineLLMAdvisorService",
    "router",
    "A06DeadlineRequest",
    "A06DeadlineOutput",
    "DeadlineMilestone",
    "DeadlineStage",
    "DeadlineUrgency",
    "CalculationBasis",
]
