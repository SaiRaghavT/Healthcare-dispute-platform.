"""PY-11 deterministic batching compatibility and proposal agent."""

from .agent import run_py11


def run_scoped_py11(*args, **kwargs):
    """Opt-in canonical/upstream integration; legacy imports remain independent."""
    from .scoped_integration import run_scoped_py11 as evaluate
    return evaluate(*args, **kwargs)


def run_governed_py11(*args, **kwargs):
    """Trusted opt-in rule governance; production registry remains empty."""
    from .governance_service import run_governed_py11 as evaluate
    return evaluate(*args, **kwargs)
from .schemas import (
    AssessmentStatus,
    BatchAssessmentRequest,
    BatchAssessmentResponse,
    BatchingRule,
    FactAvailability,
    FactValue,
    LineItem,
    RuleApprovalStatus,
)

__all__ = [
    "run_py11",
    "run_scoped_py11",
    "run_governed_py11",
    "AssessmentStatus",
    "BatchAssessmentRequest",
    "BatchAssessmentResponse",
    "BatchingRule",
    "FactAvailability",
    "FactValue",
    "LineItem",
    "RuleApprovalStatus",
]
