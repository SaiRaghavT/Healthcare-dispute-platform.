from decimal import Decimal
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

DetectionMethod = Literal[
    "ROBUST_MAD_PAYER",
    "ROBUST_MAD_SERVICE_CODE",
    "CMS_PUF_BENCHMARK",
    "ISOLATION_FOREST",
    "INSUFFICIENT_DATA",
]

AnomalySeverity = Literal["NORMAL", "LOW", "MEDIUM", "HIGH", "INSUFFICIENT_DATA"]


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


class AnomalyDetectionResult(BaseModel):
    """Comprehensive anomaly detection result with explainability and model metadata."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    is_anomaly: bool
    anomaly_score: float = Field(ge=0.0, le=1.0)
    severity: AnomalySeverity
    detection_method: DetectionMethod
    cohort_key: str
    cohort_size: int = Field(ge=0)
    model_version: str
    features_evaluated: dict[str, float | None]
    contributing_factors: list[AnomalyContributingFactor] = Field(default_factory=list)
    puf_benchmark_comparison: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
