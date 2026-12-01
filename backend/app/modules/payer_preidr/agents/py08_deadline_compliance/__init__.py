"""PY-08 deadline calculation and compliance monitoring interface."""

from .agent import run_py08
from .schemas import (
    AssessmentStatus,
    DateEvent,
    DeadlineAssessmentRequest,
    DeadlineAssessmentResponse,
    DeadlineRule,
    DeadlineRuleConfig,
    DeadlineStatus,
    EventAvailability,
    EventType,
    ExtensionPauseRecord,
    RuleApprovalStatus,
)
from .lifecycle_schemas import (
    DeadlineEventPreparationResult,
    DeadlineEventScope,
    DeadlineLifecycleAssessment,
    DeadlineLifecycleResult,
    DeadlineLifecycleStatus,
    DeadlineMilestone,
    EventSourceCoverage,
    EventSourceStatus,
    NegotiationEventRecord,
    PaymentEventRecord,
    PreparedDeadlineCycle,
    PreparedDeadlineEvent,
    ScopedDeadlineAdjustment,
)

def run_governed_py08(payload, *, context, registry=None, calendars=None):
    """Opt-in governance; legacy imports do not initialize the policy layer."""
    from .governance_service import (
        PRODUCTION_CALENDAR_REGISTRY, PRODUCTION_DEADLINE_REGISTRY,
        run_governed_py08 as evaluate,
    )
    return evaluate(payload, context=context,
        registry=PRODUCTION_DEADLINE_REGISTRY if registry is None else registry,
        calendars=PRODUCTION_CALENDAR_REGISTRY if calendars is None else calendars)


def prepare_deadline_events(*args, **kwargs):
    """Prepare explicitly scoped canonical and caller-supplied event snapshots."""
    from .event_ingestion import prepare_deadline_events as prepare

    return prepare(*args, **kwargs)


def evaluate_deadline_lifecycle(*args, **kwargs):
    """Compare explicit completion evidence with an existing deadline result."""
    from .event_ingestion import evaluate_deadline_lifecycle as evaluate

    return evaluate(*args, **kwargs)


__all__ = [
    "run_py08",
    "run_governed_py08",
    "prepare_deadline_events",
    "evaluate_deadline_lifecycle",
    "DeadlineEventPreparationResult",
    "DeadlineEventScope",
    "DeadlineLifecycleAssessment",
    "DeadlineLifecycleResult",
    "DeadlineLifecycleStatus",
    "DeadlineMilestone",
    "EventSourceCoverage",
    "EventSourceStatus",
    "NegotiationEventRecord",
    "PaymentEventRecord",
    "PreparedDeadlineCycle",
    "PreparedDeadlineEvent",
    "ScopedDeadlineAdjustment",
    "AssessmentStatus",
    "DateEvent",
    "DeadlineAssessmentRequest",
    "DeadlineAssessmentResponse",
    "DeadlineRule",
    "DeadlineRuleConfig",
    "DeadlineStatus",
    "EventAvailability",
    "EventType",
    "ExtensionPauseRecord",
    "RuleApprovalStatus",
]
