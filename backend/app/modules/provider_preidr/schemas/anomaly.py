from decimal import Decimal
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

PaymentMLEvaluationStatus = Literal[
    "EVALUATED",
    "MODEL_UNAVAILABLE",
    "INSUFFICIENT_EVIDENCE",
    "NOT_EVALUATED",
    "EVALUATION_GATE_FAILED",
]

DetectionMethod = Literal[
    "ROBUST_MAD_PAYER",
    "ROBUST_MAD_SERVICE_CODE",
    "CMS_PUF_BENCHMARK",
    "ISOLATION_FOREST",
    "INSUFFICIENT_DATA",
]

AnomalySeverity = Literal["NORMAL", "LOW", "MEDIUM", "HIGH", "INSUFFICIENT_DATA"]
AnomalyEvaluationStatus = Literal["EVALUATED", "NOT_EVALUATED"]
AnomalyDecision = Literal["ANOMALY_DETECTED", "NO_ANOMALY_DETECTED", "NOT_EVALUATED"]
EvaluationScope = Literal[
    "SINGLE_LINE",
    "LINE_LEVEL_AGGREGATION",
    "CLAIM_LEVEL_HOMOGENEOUS",
    "UNATTRIBUTABLE_CLAIM_LEVEL",
    "NOT_EVALUATED",
]
LineAttributionStatus = Literal[
    "SINGLE_LINE_ATTRIBUTED",
    "LINE_LEVEL_PAID",
    "CLAIM_LEVEL_ONLY_HOMOGENEOUS",
    "UNATTRIBUTABLE_MIXED_CLAIM_PAYMENT",
    "NO_PAYMENT_DATA",
]
LinePaidDataSource = Literal[
    "LINE_PAID",
    "CLAIM_SINGLE_LINE",
    "MISSING",
    "CLAIM_HEADER_UNATTRIBUTABLE",
]
BenchmarkSourceType = Literal[
    "INTERNAL_PAYER_COHORT",
    "INTERNAL_SERVICE_CODE_COHORT",
    "EXTERNAL_CMS_PUF",
    "NONE",
]


class AnomalyLineInput(BaseModel):
    """Per-service-line input preserving clinical coding and line-level financials."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    service_code: str | None = None
    place_of_service: str | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    units: Decimal | None = None
    currency: str | None = None
    payment_evidence_provenance: dict[str, Any] = Field(default_factory=dict)
    ml_evidence_status: Literal[
        "ELIGIBLE",
        "INCOMPLETE",
        "AMBIGUOUS",
        "CONFLICTING",
        "CURRENCY_CONFLICT",
        "UNVERIFIED",
    ] = "UNVERIFIED"
    ml_correction_lineage_validated: bool = False
    ml_attribution_status: Literal[
        "EXACT",
        "CLAIM_LEVEL_COMPLETE",
        "UNVERIFIED",
    ] = "UNVERIFIED"


class AnomalyInput(BaseModel):
    """Input payload for payment anomaly evaluation."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1)
    service_code: str | None = None
    payer_id: str | None = None
    place_of_service: str | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    paid_amount_source: Literal["HEADER", "DERIVED_FROM_LINES", "UNAVAILABLE"] | None = None
    payment_evidence_provenance: dict[str, Any] = Field(default_factory=dict)
    currency: str | None = None
    input_snapshot_hash: str | None = None
    ml_evidence_status: Literal[
        "ELIGIBLE",
        "INCOMPLETE",
        "AMBIGUOUS",
        "CONFLICTING",
        "CURRENCY_CONFLICT",
        "UNVERIFIED",
    ] = "UNVERIFIED"
    ml_correction_lineage_validated: bool = False
    ml_attribution_status: Literal[
        "EXACT",
        "CLAIM_LEVEL_COMPLETE",
        "UNVERIFIED",
    ] = "UNVERIFIED"
    lines: list[AnomalyLineInput] = Field(default_factory=list)


class PaymentAnomalyMLResult(BaseModel):
    """Model result and provenance, separate from the statistical baseline."""

    model_config = ConfigDict(extra="forbid")

    result_status: PaymentMLEvaluationStatus
    interpretation: Literal[
        "REVIEW_SIGNAL_NOT_FRAUD_OR_DEFINITIVE_UNDERPAYMENT"
    ] = "REVIEW_SIGNAL_NOT_FRAUD_OR_DEFINITIVE_UNDERPAYMENT"
    scope: Literal["CLAIM", "SERVICE_LINE", "UNATTRIBUTABLE"]
    line_number: int | None = Field(default=None, ge=1)
    is_anomaly: bool | None = None
    anomaly_score: float | None = Field(default=None, ge=0.0, le=1.0)
    raw_model_score: float | None = None
    model_name: str | None = None
    model_version: str | None = None
    artifact_id: str | None = None
    artifact_sha256: str | None = None
    feature_schema_version: str | None = None
    training_dataset_fingerprint: str | None = None
    training_dataset_provenance: str | None = None
    training_timestamp: str | None = None
    evaluation_report_version: str | None = None
    inference_timestamp: str | None = None
    input_snapshot_hash: str | None = None
    input_analysis_version: int | None = Field(default=None, ge=1)
    scope_currency: str | None = None
    cohort_key: str | None = None
    decision_threshold: float | None = None
    anomaly_score_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    decision_configuration: dict[str, Any] = Field(default_factory=dict)
    features_evaluated: dict[str, float | None] = Field(default_factory=dict)
    reason: str | None = None


class AnomalyContributingFactor(BaseModel):
    """Detailed explanation of a single feature deviation with correlation grouping."""

    model_config = ConfigDict(extra="forbid")

    feature_name: str
    observed_value: float
    baseline_median: float
    baseline_dispersion: float
    deviation_metric: str  # e.g., "modified_z_score" or "ratio_to_puf_initial_paid"
    deviation_value: float
    direction: Literal["ABOVE_EXPECTED", "BELOW_EXPECTED", "NORMAL"]
    explanation: str
    factor_group: str = "GENERAL"  # e.g., "PAYMENT_LEVEL", "CONTRACTUAL_DISCOUNT", "CMS_PUF_REFERENCE"
    is_primary_indicator: bool = True
    correlated_with: str | None = None


class LineAnomalyResult(BaseModel):
    """Distinct per-service-line anomaly evaluation outcome."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    service_code: str | None = None
    place_of_service: str | None = None
    billed_amount: float | None = None
    allowed_amount: float | None = None
    paid_amount: float | None = None
    paid_data_source: LinePaidDataSource = "MISSING"
    is_anomaly: bool = False
    anomaly_score: float | None = Field(default=None, ge=0.0, le=1.0)
    severity: AnomalySeverity = "INSUFFICIENT_DATA"
    evaluation_status: AnomalyEvaluationStatus = "NOT_EVALUATED"
    anomaly_decision: AnomalyDecision = "NOT_EVALUATED"
    not_evaluated_reason: str | None = None
    internal_cohort_available: bool = False
    internal_cohort_size: int = Field(default=0, ge=0)
    external_benchmark_available: bool = False
    external_benchmark_sample_count: int = Field(default=0, ge=0)
    detection_method: DetectionMethod = "INSUFFICIENT_DATA"
    cohort_key: str = "UNKNOWN"
    cohort_size: int = Field(default=0, ge=0)
    evaluated_metrics: list[str] = Field(default_factory=list)
    unevaluated_metrics: list[str] = Field(default_factory=list)
    contributing_factors: list[AnomalyContributingFactor] = Field(default_factory=list)
    puf_benchmark_comparison: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
    metric_baselines: dict[str, dict[str, Any]] = Field(default_factory=dict)
    cohort_reproducibility: dict[str, Any] = Field(default_factory=dict)
    payment_evidence_provenance: dict[str, Any] = Field(default_factory=dict)


class AnomalyDetectionResult(BaseModel):
    """Comprehensive anomaly detection result separating claim-level, line-level, benchmark, and payment states."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    is_anomaly: bool
    anomaly_score: float | None = Field(default=None, ge=0.0, le=1.0)
    severity: AnomalySeverity
    evaluation_status: AnomalyEvaluationStatus = "EVALUATED"
    anomaly_decision: AnomalyDecision = "NO_ANOMALY_DETECTED"
    not_evaluated_reason: str | None = None
    evaluation_scope: EvaluationScope = "SINGLE_LINE"
    line_attribution_status: LineAttributionStatus = "SINGLE_LINE_ATTRIBUTED"
    methodology_summary: str | None = None
    evaluated_line_count: int = Field(default=0, ge=0)
    total_line_count: int = Field(default=0, ge=0)
    payment_data_available: bool = True
    internal_cohort_available: bool = False
    internal_cohort_size: int = Field(default=0, ge=0)
    internal_payer_cohort_size: int = Field(default=0, ge=0)
    internal_service_code_cohort_size: int = Field(default=0, ge=0)
    internal_cohort_min_threshold: int = Field(default=15, ge=1)
    internal_comparison_used: bool = False
    external_benchmark_available: bool = False
    external_benchmark_sample_count: int = Field(default=0, ge=0)
    external_benchmark_selection: str | None = None
    actual_benchmark_source: BenchmarkSourceType = "NONE"
    fallback_reason: str | None = None
    evaluated_metrics: list[str] = Field(default_factory=list)
    unevaluated_metrics: list[str] = Field(default_factory=list)
    detection_method: DetectionMethod
    cohort_key: str
    cohort_size: int = Field(ge=0)
    model_version: str
    features_evaluated: dict[str, float | None]
    contributing_factors: list[AnomalyContributingFactor] = Field(default_factory=list)
    line_results: list[LineAnomalyResult] = Field(default_factory=list)
    puf_benchmark_comparison: dict[str, Any] | None = None
    ml_results: list[PaymentAnomalyMLResult] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metric_baselines: dict[str, dict[str, Any]] = Field(default_factory=dict)
    cohort_policy_notes: list[str] = Field(default_factory=lambda: [
        "No approved peer-cohort time-window or claim-status eligibility policy is configured."
    ])
    cohort_reproducibility: dict[str, Any] = Field(default_factory=dict)
    payment_evidence_provenance: dict[str, Any] = Field(default_factory=dict)
