"""Agent A04: CARC/RARC Intelligence."""

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.agent import (
    CarcRarcIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.code_catalog import (
    CodeDefinition,
    detect_downcoding,
    lookup_carc,
    lookup_rarc,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.router import (
    router,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04CodeInterpretation,
    A04Output,
    CarcRarcInterpretationRequest,
    DenialCategory,
)

__all__ = [
    "CarcRarcIntelligenceAgent",
    "CodeDefinition",
    "detect_downcoding",
    "lookup_carc",
    "lookup_rarc",
    "router",
    "A04CodeInterpretation",
    "A04Output",
    "CarcRarcInterpretationRequest",
    "DenialCategory",
]
