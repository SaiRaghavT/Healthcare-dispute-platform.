
# Register referenced canonical tables before loading staging and analysis models.
from . import referenced_tables

from .auth import (
    AppAuthAuditEvent,
    AppPermission,
    AppRole,
    AppRolePermission,
    AppUser,
    AppUserRole,
    AppUserSession,
)

from . import organization_membership

from .claim_intake import (
    ClaimIntake,
    ClaimIntakeLine,
)

from .canonical_claim import CanonicalClaim, CanonicalClaimAnalysis
from .deadline_assessment import DeadlineAssessment
from .batch_assessment import BatchAssessmentRecord
from .carc_rarc_assessment import CarcRarcAssessmentRecord
from .idr_eligibility_determination import IdrEligibilityDeterminationRecord
from .evidence_readiness import EvidenceReadinessReview
from .contract_pricing import ContractPricingCandidateRecord
from .financial_analysis import FinancialConsolidationRecord
from .negotiation_strategy import NegotiationStrategyRecord
from .payer_intelligence import PayerIntelligenceProfileRecord
from .idr_preparation import IdrPackageHandoffRecord, IdrPackageRecord, IdrPackageSignOffRecord

from .analysis import (
    ClaimAnalysis,
    ClaimLineAnalysis,
)

from .remittance import (
    RemittanceArtifactRecord,
    RemittanceAdjudicationRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReviewerResolutionRecord,
    RemittanceReconciliationRecord,
    RemittanceTransactionRecord,
    RemittanceBatchReviewRecord,
)

from .underpayment import (
    ContractualBenchmarkRecord,
    UnderpaymentAssessment,
    UnderpaymentFindingRecord,
)


__all__ = [
    # Claim intake
    "ClaimIntake",
    "ClaimIntakeLine",
    "CanonicalClaim",
    "CanonicalClaimAnalysis",
    "EvidenceReadinessReview",

    # A02 claim analysis
    "ClaimAnalysis",
    "ClaimLineAnalysis",

    # Remittance
    "RemittanceArtifactRecord",
    "RemittanceBatchRecord",
    "RemittanceTransactionRecord",
    "RemittanceAdjudicationRecord",
    "RemittanceMatchDecisionRecord",
    "RemittanceReviewerResolutionRecord",
    "RemittanceReconciliationRecord",
    "RemittanceBatchReviewRecord",

    # Authentication and authorization
    "AppUser",
    "AppRole",
    "AppPermission",
    "AppRolePermission",
    "AppUserRole",
    "AppUserSession",
    "AppAuthAuditEvent",

    # A03 contractual benchmark and persistence
    "ContractualBenchmarkRecord",
    "UnderpaymentAssessment",
    "UnderpaymentFindingRecord",

    # A07 Batching Intelligence
    "BatchAssessmentRecord",

    # A04 CARC/RARC Intelligence
    "CarcRarcAssessmentRecord",

    # A05 Federal IDR Eligibility
    "IdrEligibilityDeterminationRecord",

    # A11 pricing candidates, A12 consolidations, and A13 strategies
    "ContractPricingCandidateRecord",
    "FinancialConsolidationRecord",
    "NegotiationStrategyRecord",
    "PayerIntelligenceProfileRecord",
    "IdrPackageRecord",
    "IdrPackageSignOffRecord",
    "IdrPackageHandoffRecord",
]
