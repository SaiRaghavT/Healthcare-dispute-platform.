export type SourceType = "STAGED" | "CANONICAL";
export interface AnalysisWarning {
  code: string;
  category:
    | "FINANCIAL_DATA_COMPLETENESS"
    | "CLAIM_RECORD_ADJUSTMENT_COMPARISON"
    | "REMITTANCE_RECONCILIATION"
    | "SEGMENTATION_LIMITATIONS"
    | "ANOMALY_DETECTION_LIMITATIONS";
  severity: "INFO" | "WARNING" | "ERROR";
  affected_metric?: string | null;
  evidence_source: string;
  explanation: string;
  financial_impact?: string | null;
  recommended_action: string;
  scope?: "CLAIM" | "SERVICE_LINE" | "CLAIM_AND_LINE" | "UNKNOWN";
  line_number?: number | null;
  evidence_identity?: string | null;
  legacy_identity_keys?: string[];
}
export type PipelineAnalysisStatus = "COMPLETED" | "FAILED";
export type DataCompletenessStatus =
  | "COMPLETE"
  | "PARTIAL_DATA"
  | "MISSING_PAYMENT_DATA"
  | "UNBILLED"
  | "NO_LINES";
export type AggregateStatus = "COMPLETE" | "PARTIAL" | "UNAVAILABLE";
export type AmountSource = "HEADER" | "DERIVED_FROM_LINES" | "UNAVAILABLE";
export type ConsistencyStatus =
  | "PERFECT_MATCH"
  | "ROUNDING_VARIANCE"
  | "MATERIAL_DISCREPANCY"
  | "CURRENCY_MISMATCH"
  | "DATA_INCOMPLETE";
export type RemittanceStatus =
  | "BALANCED"
  | "ROUNDING_VARIANCE"
  | "UNRECONCILED_GAP"
  | "MISSING_REMITTANCE"
  | "MISSING_CLAIM_TOTALS";
export type ClaimSegment =
  | "HIGH_DOLLAR_SURGICAL"
  | "MULTI_LINE_DIAGNOSTIC"
  | "EMERGENCY_E_AND_M"
  | "ROUTINE_OUTPATIENT"
  | "OTHER";
export type AnomalySeverity =
  | "NORMAL"
  | "LOW"
  | "MEDIUM"
  | "HIGH"
  | "INSUFFICIENT_DATA";
export type DetectionMethod =
  | "ROBUST_MAD_PAYER"
  | "ROBUST_MAD_SERVICE_CODE"
  | "CMS_PUF_BENCHMARK"
  | "ISOLATION_FOREST"
  | "INSUFFICIENT_DATA";

export type DecimalValue = string | number;

export interface HealthResponse {
  status: string;
  service: string;
}

export interface ClaimIntakeRequest {
  source_system: string;
  claim: Record<string, unknown>;
}

export type POSStatus = "VALID" | "MISSING" | "UNSUPPORTED" | "CONFLICT";
export type AnomalyEvaluationStatus = "EVALUATED" | "NOT_EVALUATED";
export type AnomalyDecision =
  | "ANOMALY_DETECTED"
  | "NO_ANOMALY_DETECTED"
  | "NOT_EVALUATED";

export interface NormalizedClaimLine {
  line_number: number;
  service_code_system: string | null;
  service_code: string | null;
  service_description: string | null;
  service_date: string | null;
  units: DecimalValue | null;
  source_net_amount: DecimalValue | null;
  place_of_service?: string | null;
  place_of_service_raw?: string | null;
  place_of_service_status?: POSStatus;
  currency: string | null;
}

export interface NormalizedClaimResponse {
  source_system: string;
  source_claim_id: string;
  claim_type: string | null;
  claim_status: string | null;
  claim_created_date: string | null;
  patient_reference: string | null;
  provider_reference: string | null;
  payer_reference: string | null;
  claim_received_date: string | null;
  date_of_service: string | null;
  billed_amount: DecimalValue | null;
  allowed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  currency: string | null;
  lines: NormalizedClaimLine[];
}

export interface ValidationIssue {
  code: string;
  field: string;
  message: string;
}

export interface BusinessValidationResult {
  is_valid: boolean;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
}

export interface ResolvedClaimReferences {
  patient_id: string | null;
  provider_organization_id: string | null;
  payer_organization_id: string | null;
  reference_status?: string | null;
  patient_status?: string | null;
  provider_status?: string | null;
  payer_status?: string | null;
  is_valid: boolean;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
}

export interface DuplicateCandidate {
  existing_claim_id: string;
  match_type: "EXACT_SOURCE_ID" | "ATTRIBUTE_MATCH";
  confidence: "HIGH" | "MEDIUM";
  reasons: string[];
}

export interface DuplicateDetectionResult {
  is_duplicate: boolean;
  candidates: DuplicateCandidate[];
}

export interface ClaimIntakeLineResponse {
  intake_line_id: string;
  intake_id: string;
  line_number: number;
  service_code_system: string | null;
  service_code: string | null;
  description: string | null;
  service_date: string | null;
  units: DecimalValue | null;
  source_net_amount: DecimalValue | null;
  currency: string | null;
  linked_dispute_line_item_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ClaimIntakeSummaryResponse {
  intake_id: string;
  source_system: string;
  source_claim_id: string;
  claim_type: string | null;
  claim_status: string | null;
  claim_created_date: string | null;
  claim_received_date: string;
  patient_id: string | null;
  provider_organization_id: string | null;
  payer_organization_id: string | null;
  date_of_service: string | null;
  billed_amount: DecimalValue | null;
  allowed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  currency: string | null;
  intake_status: string;
  target_dispute_id?: string | null;
  a02_eligible?: boolean;
  a02_ineligible_reason?: string | null;
  reference_status?: string | null;
  reference_summary?: {
    reference_status?: string;
    patient_status?: string;
    provider_status?: string;
    payer_status?: string;
    error_codes?: string[];
    error_count?: number;
    description?: string;
  } | null;
  linked_dispute_claim_id: string | null;
  linked_dispute_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ClaimIntakeDetailResponse extends ClaimIntakeSummaryResponse {
  validation_result: Record<string, unknown> | null;
  duplicate_result: Record<string, unknown> | null;
  lines: ClaimIntakeLineResponse[];
}

export interface ClaimIntakeListResponse {
  items: ClaimIntakeSummaryResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface UnifiedClaimSummary {
  source_type: SourceType;
  source_id: string;
  dispute_id: string | null;
  dispute_reference?: string | null;
  claim_reference: string;
  patient_ref: string | null;
  provider_ref: string | null;
  payer_ref: string | null;
  payer_name?: string | null;
  date_of_service: string | null;
  billed_amount: DecimalValue | null;
  allowed_amount?: DecimalValue | null;
  paid_amount?: DecimalValue | null;
  currency: string | null;
  validation_status: string;
  reference_status: string | null;
  a02_eligible?: boolean;
  a02_ineligible_reason?: string | null;
  remittance_status?: string | null;
  last_updated: string | null;
}

export interface UnifiedClaimListResponse {
  items: UnifiedClaimSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ClaimIntakeProcessingResponse {
  intake: ClaimIntakeDetailResponse;
  normalized_claim: NormalizedClaimResponse;
  business_validation: BusinessValidationResult;
  reference_validation: ResolvedClaimReferences;
  duplicate_detection: DuplicateDetectionResult;
}

export interface DisputeClaimLineResponse {
  line_item_id: string;
  dispute_claim_id: string;
  dispute_id: string;
  line_number: number;
  service_code_system: string | null;
  service_code: string | null;
  service_description: string | null;
  modifiers: string[] | null;
  place_of_service: string | null;
  service_date: string | null;
  units: DecimalValue | null;
  billed_amount: DecimalValue | null;
  allowed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  disputed_amount: DecimalValue | null;
  currency: string | null;
  fhir_item_sequence: number | null;
  source_system: string | null;
  created_at: string | null;
}

export interface DisputeClaimResponse {
  dispute_claim_id: string;
  dispute_id: string;
  claim_number: string;
  claim_type: string | null;
  claim_status: string | null;
  patient_reference: string | null;
  payer_claim_identifier: string | null;
  claim_received_date: string | null;
  claim_created_date: string | null;
  billed_amount: DecimalValue | null;
  allowed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  currency: string | null;
  fhir_claim_id: string | null;
  source_system: string | null;
  patient_id: string | null;
  created_at: string | null;
  lines: DisputeClaimLineResponse[];
}

export interface DisputeClaimListResponse {
  items: DisputeClaimResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface DisputeClaimIntakeResponse {
  status: string;
  claim: NormalizedClaimResponse | null;
  business_validation: BusinessValidationResult | null;
  reference_validation: ResolvedClaimReferences | null;
  duplicate_result: DuplicateDetectionResult | null;
  dispute_claim_id: string | null;
  message: string | null;
}

export interface LineFinancialAnalysis {
  line_number: number;
  billed_amount: DecimalValue | null;
  allowed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  currency: string | null;
  disallowed_amount: DecimalValue | null;
  disputed_amount: DecimalValue | null;
  payment_ratio_billed: DecimalValue | null;
  payment_ratio_allowed: DecimalValue | null;
  warnings: string[];
}

export interface LineAggregateSummary {
  amount: DecimalValue | null;
  status: AggregateStatus;
  lines_with_values: number;
  total_lines: number;
}

export interface ClaimFinancialAnalysis {
  claim_id: string;
  currency: string | null;
  total_billed_header: DecimalValue | null;
  total_allowed_header: DecimalValue | null;
  total_paid_header: DecimalValue | null;
  total_billed_lines: DecimalValue | null;
  total_allowed_lines: DecimalValue | null;
  total_paid_lines: DecimalValue | null;
  line_billed_aggregate: LineAggregateSummary;
  line_allowed_aggregate: LineAggregateSummary;
  line_paid_aggregate: LineAggregateSummary;
  billed_amount_effective: DecimalValue | null;
  billed_amount_source: AmountSource;
  allowed_amount_effective: DecimalValue | null;
  allowed_amount_source: AmountSource;
  paid_amount_effective: DecimalValue | null;
  paid_amount_source: AmountSource;
  total_disallowed_calculated: DecimalValue | null;
  total_disputed_calculated: DecimalValue | null;
  billed_minus_allowed?: DecimalValue | null;
  allowed_minus_paid?: DecimalValue | null;
  billed_minus_paid?: DecimalValue | null;
  payment_ratio_billed: DecimalValue | null;
  payment_ratio_allowed: DecimalValue | null;
  data_completeness: DataCompletenessStatus;
  lines: LineFinancialAnalysis[];
  warnings: string[];
}

export interface ConsistencyDiscrepancy {
  field: string;
  header_value: DecimalValue | null;
  lines_sum: DecimalValue | null;
  delta: DecimalValue | null;
  status: ConsistencyStatus;
  description: string;
}

export interface ClaimConsistencyResult {
  is_consistent: boolean;
  status: ConsistencyStatus;
  currency_consistent: boolean;
  currencies_found: string[];
  billed_consistency: ConsistencyDiscrepancy | null;
  allowed_consistency: ConsistencyDiscrepancy | null;
  paid_consistency: ConsistencyDiscrepancy | null;
  issues: string[];
}

export interface CARCGroupSummary {
  group_code: string;
  group_name: string;
  total_amount: DecimalValue;
  adjustment_count: number;
  reason_codes: string[];
}

export interface RemittanceReconciliationResult {
  evidence_category?: "CLAIM_RECORD_ADJUSTMENTS";
  claim_id: string;
  billed_amount: DecimalValue | null;
  paid_amount: DecimalValue | null;
  net_reduction: DecimalValue | null;
  total_adjustments: DecimalValue | null;
  unreconciled_delta: DecimalValue | null;
  status: RemittanceStatus;
  is_reconciled: boolean;
  carc_group_breakdown: CARCGroupSummary[];
  top_reason_codes: string[];
  notes: string[];
  adjustment_entries?: Array<{
    group_code: string;
    reason_code: string;
    adjustment_amount: DecimalValue;
    source_system?: string | null;
    source_reference?: string | null;
  }>;
}

export interface ClaimSegmentationResult {
  claim_id: string;
  assigned_segment: ClaimSegment;
  confidence: number;
  matched_rules: string[];
  segment_rationale: string;
  line_count: number;
  primary_service_code: string | null;
  primary_place_of_service: string | null;
  pos_status?: POSStatus;
  pos_raw?: string | null;
  evidence_used?: string[];
  limitations?: string[];
  warnings?: string[];
  model_version: string;
  service_category?: string;
  service_category_status?: string;
  taxonomy_version?: string;
  mapping_provenance?: string[];
  care_setting?: string;
  pos_values?: string[];
  pos_raw_values?: string[];
  financial_value_category?: string;
  financial_value_threshold?: DecimalValue | null;
  confidence_interpretation?: string;
}

export interface AnomalyContributingFactor {
  feature_name: string;
  observed_value: number;
  baseline_median: number;
  baseline_dispersion: number;
  deviation_metric: string;
  deviation_value: number;
  direction: "ABOVE_EXPECTED" | "BELOW_EXPECTED" | "NORMAL";
  explanation: string;
  factor_group: string;
  is_primary_indicator: boolean;
  correlated_with: string | null;
}

export interface LineAnomalyResult {
  line_number: number;
  service_code: string | null;
  place_of_service: string | null;
  billed_amount: number | null;
  allowed_amount: number | null;
  paid_amount: number | null;
  paid_data_source?:
    | "LINE_PAID"
    | "CLAIM_SINGLE_LINE"
    | "MISSING"
    | "CLAIM_HEADER_UNATTRIBUTABLE";
  is_anomaly: boolean;
  anomaly_score: number | null;
  severity: AnomalySeverity;
  evaluation_status: AnomalyEvaluationStatus;
  anomaly_decision: AnomalyDecision;
  not_evaluated_reason: string | null;
  internal_cohort_available?: boolean;
  internal_cohort_size?: number;
  external_benchmark_available?: boolean;
  external_benchmark_sample_count?: number;
  detection_method: DetectionMethod;
  cohort_key: string;
  cohort_size: number;
  evaluated_metrics?: string[];
  unevaluated_metrics?: string[];
  contributing_factors: AnomalyContributingFactor[];
  puf_benchmark_comparison: Record<string, unknown> | null;
  warnings: string[];
  metric_baselines?: Record<string, Record<string, unknown>>;
  cohort_reproducibility?: CohortReproducibility;
  payment_evidence_provenance?: Record<string, unknown>;
}

export interface CohortReproducibility {
  selection_method?: string;
  cohort_type?: string;
  selection_criteria?: Record<string, unknown>;
  peer_financial_evidence_source?: string;
  currency?: string | null;
  observation_unit?: string;
  unique_peer_claim_count?: number | null;
  matching_service_line_count?: number | null;
  target_claim_excluded?: boolean | null;
  metric_valid_observation_counts?: Record<string, number>;
  cohort_selection_timestamp?: string;
  eligibility_rules_version?: string;
  eligibility_rules?: string[];
  cohort_fingerprint?: string | null;
  baseline_calculation_version?: string;
  attempted_cohorts?: Array<Record<string, unknown>>;
  unit_cohorts?: CohortReproducibility[];
  fallback_reason?: string | null;
  payment_evidence_provenance?: Record<string, unknown>;
}

export type BenchmarkSourceType =
  | "INTERNAL_PAYER_COHORT"
  | "INTERNAL_SERVICE_CODE_COHORT"
  | "EXTERNAL_CMS_PUF"
  | "NONE";

export interface AnomalyDetectionResult {
  claim_id: string;
  is_anomaly: boolean;
  anomaly_score: number | null;
  severity: AnomalySeverity;
  evaluation_status?: AnomalyEvaluationStatus;
  anomaly_decision?: AnomalyDecision;
  not_evaluated_reason?: string | null;
  evaluation_scope?:
    | "SINGLE_LINE"
    | "LINE_LEVEL_AGGREGATION"
    | "CLAIM_LEVEL_HOMOGENEOUS"
    | "UNATTRIBUTABLE_CLAIM_LEVEL"
    | "NOT_EVALUATED";
  line_attribution_status?:
    | "SINGLE_LINE_ATTRIBUTED"
    | "LINE_LEVEL_PAID"
    | "CLAIM_LEVEL_ONLY_HOMOGENEOUS"
    | "UNATTRIBUTABLE_MIXED_CLAIM_PAYMENT"
    | "NO_PAYMENT_DATA";
  methodology_summary?: string | null;
  evaluated_line_count?: number;
  total_line_count?: number;
  payment_data_available?: boolean;
  internal_cohort_available?: boolean;
  internal_cohort_size?: number;
  internal_payer_cohort_size?: number;
  internal_service_code_cohort_size?: number;
  internal_cohort_min_threshold?: number;
  internal_comparison_used?: boolean;
  external_benchmark_available?: boolean;
  external_benchmark_sample_count?: number;
  external_benchmark_selection?: string | null;
  actual_benchmark_source?: BenchmarkSourceType;
  fallback_reason?: string | null;
  evaluated_metrics?: string[];
  unevaluated_metrics?: string[];
  detection_method: DetectionMethod;
  cohort_key: string;
  cohort_size: number;
  model_version: string;
  features_evaluated: Record<string, number | null>;
  contributing_factors: AnomalyContributingFactor[];
  line_results?: LineAnomalyResult[];
  puf_benchmark_comparison: Record<string, unknown> | null;
  ml_results?: PaymentAnomalyMLResult[];
  limitations?: string[];
  warnings: string[];
  metric_baselines?: Record<string, Record<string, unknown>>;
  cohort_policy_notes?: string[];
  cohort_reproducibility?: CohortReproducibility;
  payment_evidence_provenance?: Record<string, unknown>;
}

export type PaymentMLEvaluationStatus =
  | "EVALUATED"
  | "MODEL_UNAVAILABLE"
  | "INSUFFICIENT_EVIDENCE"
  | "NOT_EVALUATED"
  | "EVALUATION_GATE_FAILED";

export interface PaymentAnomalyMLResult {
  result_status: PaymentMLEvaluationStatus;
  interpretation?: "REVIEW_SIGNAL_NOT_FRAUD_OR_DEFINITIVE_UNDERPAYMENT";
  scope: "CLAIM" | "SERVICE_LINE" | "UNATTRIBUTABLE";
  line_number: number | null;
  is_anomaly: boolean | null;
  anomaly_score: number | null;
  raw_model_score?: number | null;
  model_name?: string | null;
  model_version?: string | null;
  artifact_id?: string | null;
  artifact_sha256?: string | null;
  feature_schema_version?: string | null;
  training_dataset_fingerprint?: string | null;
  training_dataset_provenance?: string | null;
  training_timestamp?: string | null;
  evaluation_report_version?: string | null;
  inference_timestamp?: string | null;
  input_snapshot_hash?: string | null;
  input_analysis_version?: number | null;
  scope_currency?: string | null;
  cohort_key?: string | null;
  decision_threshold?: number | null;
  anomaly_score_threshold?: number | null;
  decision_configuration?: Record<string, unknown>;
  features_evaluated?: Record<string, number | null>;
  reason?: string | null;
}

export interface RemittanceEvidenceAmount {
  amount: DecimalValue | null;
  currency: string | null;
}

export interface RemittanceCasReconciliation {
  status: string;
  line_number?: number | null;
  currency?: string | null;
  signed_adjustment_total?: DecimalValue | null;
  unreconciled_delta?: DecimalValue | null;
  adjustment_count?: number;
}

export interface A02RemittanceEvidenceAnalysis {
  evidence_status?: string;
  accepted_adjudication_ids?: string[];
  claim_payment_status?: string;
  claim_allowed_status?: string;
  service_line_payment_status?: string;
  service_line_allowed_status?: string;
  currency_consistent?: boolean;
  source_claim_financials?: {
    claim_header?: {
      paid?: DecimalValue | null;
      allowed?: DecimalValue | null;
      currency?: string | null;
    };
  };
  selected_for_calculation?: {
    claim_header?: {
      paid?: DecimalValue | null;
      allowed?: DecimalValue | null;
      currency?: string | null;
    };
  };
  remittance_reported?: {
    claim?: Array<{
      payer_paid_amount?: RemittanceEvidenceAmount | null;
      payer_reported_allowed_amount?: RemittanceEvidenceAmount | null;
      payer_reported_submitted_charge?: RemittanceEvidenceAmount | null;
    }>;
    service_lines?: Array<{
      line_number?: number | null;
      dimension?: string | null;
      amount?: DecimalValue | null;
      currency?: string | null;
      matching_status?: string | null;
      calculation_status?: string | null;
    }>;
    patient_responsibility?: Array<{
      amount?: RemittanceEvidenceAmount | null;
    }>;
  };
  adjustments?: {
    claim?: Array<{
      group_code?: string | null;
      carc?: string | null;
      amount?: RemittanceEvidenceAmount | null;
      calculation_status?: string | null;
    }>;
    service_lines?: Array<{
      line_number?: number | null;
      group_code?: string | null;
      carc?: string | null;
      amount?: RemittanceEvidenceAmount | null;
      calculation_status?: string | null;
    }>;
    provider_level?: Array<{
      reason_code?: string | null;
      amount?: RemittanceEvidenceAmount | null;
      calculation_status?: string | null;
    }>;
  };
  cas_reconciliation?: {
    claim?: RemittanceCasReconciliation;
    service_lines?: RemittanceCasReconciliation[];
    paid_amount_changed?: boolean;
    allowed_amount_changed?: boolean;
  };
  source_remittance_conflicts?: unknown[];
  limitations?: string[];
  correction_history?: unknown[];
  excluded_remittance_evidence?: Array<{
    batch_id?: string;
    adjudication_id?: string;
    reason?: string;
  }>;
  remittance_evidence_statuses?: Array<{
    batch_id: string;
    adjudication_id: string;
    ingestion_disposition: string | null;
    validation_status: string | null;
    validation_issues: Array<{
      code?: string;
      severity?: "ERROR" | "WARNING" | "INFO";
      message?: string;
    }>;
    match_status: string;
    review_status: string;
    acceptance_status: "ACCEPTED" | "EXCLUDED";
    exclusion_reason?: string | null;
  }>;
}

export interface ClaimAnalysisRecord {
  analysis_id: string;
  source_type: SourceType;
  source_id: string;
  intake_id?: string | null;
  dispute_claim_id?: string | null;
  dispute_id: string | null;
  analysis_version: number;
  is_latest: boolean;
  analysis_status: PipelineAnalysisStatus;
  source_snapshot_hash: string;
  currency_consistent?: boolean;
  financial: ClaimFinancialAnalysis | null;
  consistency: ClaimConsistencyResult | null;
  remittance: RemittanceReconciliationResult | null;
  claim_record_adjustment_comparison?: RemittanceReconciliationResult | null;
  segmentation: ClaimSegmentationResult | null;
  anomaly: AnomalyDetectionResult | null;
  warnings: string[];
  structured_warnings?: AnalysisWarning[];
  stale_retries: number;
  deadlock_retries: number;
  details: Record<string, unknown> & {
    remittance_evidence_analysis?: A02RemittanceEvidenceAnalysis;
  };
  created_at: string;
}

export interface A02PipelineResult
  extends Omit<
    ClaimAnalysisRecord,
    | "intake_id"
    | "dispute_claim_id"
    | "currency_consistent"
    | "financial"
    | "consistency"
    | "remittance"
    | "segmentation"
    | "anomaly"
  > {
  financial: ClaimFinancialAnalysis;
  consistency: ClaimConsistencyResult;
  remittance: RemittanceReconciliationResult;
  claim_record_adjustment_comparison: RemittanceReconciliationResult;
  segmentation: ClaimSegmentationResult;
  anomaly: AnomalyDetectionResult;
}

export interface ClaimAnalysisHistoryResponse {
  source_type: SourceType;
  source_id: string;
  items: ClaimAnalysisRecord[];
  total: number;
  limit: number;
  offset: number;
}

// ============================================================================
// Agent A03 — Underpayment Detection Types & API Contracts
// ============================================================================

export type UnderpaymentAssessmentStatus =
  | "COMPLETED"
  | "PARTIAL"
  | "INSUFFICIENT_DATA"
  | "FAILED";

export type UnderpaymentFindingType =
  | "POTENTIAL_UNDERPAYMENT"
  | "PAYMENT_VARIANCE"
  | "INSUFFICIENT_EVIDENCE";

export type ContractualBenchmarkSourceType =
  | "PAYER_CONTRACT"
  | "PROVIDER_CONTRACT"
  | "CONTRACT_AMENDMENT"
  | "OTHER_VERIFIED_CONTRACT";

export type BenchmarkVerificationStatus =
  | "VERIFIED"
  | "PENDING_REVIEW"
  | "REJECTED"
  | "EXPIRED";

export type BenchmarkReferenceType =
  | "CMS_PUF"
  | "PEER_AVERAGE"
  | "HISTORICAL_PAYMENT"
  | "OTHER_REFERENCE";

export type EvidenceConfidence = "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT";

export interface UnderpaymentAssessmentRequest {
  analysis_id: string;
}

export interface UnderpaymentFindingDetailResponse {
  finding_id: string;
  assessment_id: string;
  line_number: number | null;
  finding_type: UnderpaymentFindingType | string;
  evidence_confidence: EvidenceConfidence | string;
  analysis_id: string;
  analysis_version: number;
  source_snapshot_hash: string;
  benchmark_id: string | null;
  benchmark_version: number | null;
  currency: string | null;
  expected_allowed_amount: DecimalValue | null;
  actual_allowed_amount: DecimalValue | null;
  actual_paid_amount: DecimalValue | null;
  potential_underpayment_amount: DecimalValue | null;
  explanation: string;
  evidence_references: Array<Record<string, unknown> | string>;
  requires_human_review: boolean;
  created_at: string | null;
}

export interface UnderpaymentAssessmentDetailResponse {
  assessment_id: string;
  analysis_id: string;
  provider_organization_id: string;
  assessment_version: number;
  is_latest: boolean;
  assessment_status: UnderpaymentAssessmentStatus | string;
  status?: string;
  analysis_version: number;
  source_snapshot_hash: string;
  currency: string | null;
  total_potential_underpayment: DecimalValue | null;
  finding_counts: Record<string, number>;
  summary: string;
  limitations: string[];
  reference_signals: Array<Record<string, unknown>>;
  assessment_details: Record<string, unknown>;
  federal_idr_eligibility_assessed: boolean;
  assessed_at: string;
  created_at: string;
  findings: UnderpaymentFindingDetailResponse[];
}

export interface UnderpaymentAssessmentHistoryResponse {
  analysis_id: string;
  items: UnderpaymentAssessmentDetailResponse[];
  total: number;
}

