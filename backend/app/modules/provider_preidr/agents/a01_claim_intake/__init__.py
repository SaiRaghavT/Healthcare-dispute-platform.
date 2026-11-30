"""Agent A01 (Claim Intake & Validation) package."""

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_intake_service import (
    DisputeClaimIntakeResult,
    process_existing_dispute_claim,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_reference_directory,
)


def __getattr__(name):
    if name in __all__:
        from . import workflow_service

        return getattr(workflow_service, name)
    raise AttributeError(name)

__all__ = [
    "DisputeClaimIntakeResult",
    "build_reference_directory",
    "detect_duplicates",
    "normalize_claim",
    "normalize_fhir_claim",
    "process_existing_dispute_claim",
    "receive_and_process_claim",
    "receive_claim",
    "resolve_exception_duplicate",
    "resolve_references",
    "revalidate_claim",
    "revalidate_exception_claim",
    "validate_claim",
]

