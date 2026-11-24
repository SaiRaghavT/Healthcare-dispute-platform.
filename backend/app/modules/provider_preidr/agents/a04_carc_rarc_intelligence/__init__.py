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
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.assessment_repository import (
    CarcRarcAssessmentRepository,
    a04_repository,
    compute_carc_rarc_input_hash,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.router import (
    router,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04CodeInterpretation,
    A04Output,
    CarcRarcInterpretationRequest,
    DenialCategory,
    SavedCarcRarcAssessment,
)

__all__ = [
    "CarcRarcIntelligenceAgent",
    "CarcRarcAssessmentRepository",
    "a04_repository",
    "compute_carc_rarc_input_hash",
    "CodeDefinition",
    "detect_downcoding",
    "lookup_carc",
    "lookup_rarc",
    "router",
    "A04CodeInterpretation",
    "A04Output",
    "SavedCarcRarcAssessment",
    "CarcRarcInterpretationRequest",
    "DenialCategory",
]
