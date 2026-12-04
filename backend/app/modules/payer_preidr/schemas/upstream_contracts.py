"""CRM compatibility names for the canonical payer-engine output contracts.

Workflow translation belongs in services.upstream_adapter_service. These aliases
preserve model identity and canonical validation for legacy and trusted consumers;
importing a CRM contract never supplies trusted assessment provenance.
"""
from ..qpa_schemas import (
    DEFAULT_PY05_RULE_VERSION,
    QPAEvidenceVerificationStatus,
    QPAFinding,
    QPAValidationOutput,
)
from ..agents.py07_eligibility_pathway.schemas import (
    AssessmentStatus as EligibilityStatus,
    EligibilityAssessmentResponse,
    EligibilityFinding,
    RuleEvaluationResult,
    RuleResultStatus as EligibilityRuleResultStatus,
)
from ..agents.py08_deadline_compliance.schemas import (
    AssessmentStatus as DeadlineAssessmentStatus,
    DeadlineAssessmentResponse,
    DeadlineResult,
    DeadlineStatus,
    EventType as DeadlineEventType,
)

__all__ = [
    "DEFAULT_PY05_RULE_VERSION", "QPAEvidenceVerificationStatus", "QPAFinding",
    "QPAValidationOutput", "EligibilityStatus", "EligibilityAssessmentResponse",
    "EligibilityFinding", "RuleEvaluationResult", "EligibilityRuleResultStatus",
    "DeadlineAssessmentStatus", "DeadlineAssessmentResponse", "DeadlineResult",
    "DeadlineStatus", "DeadlineEventType",
]
