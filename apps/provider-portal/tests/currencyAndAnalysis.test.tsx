import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AnalysisResultsView } from "../src/features/claim-analysis/AnalysisResultsView";
import { ClaimLifecycleStepper } from "../src/features/claims/ClaimLifecycleStepper";
import {
  ClaimWorkspaceContent,
  WorkspaceSkeleton,
} from "../src/features/claims/ClaimWorkspaceContent";
import { IntakeValidationPanel } from "../src/features/claims/IntakeValidationPanel";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeDetailResponse,
  DisputeClaimResponse,
} from "../src/types/providerPreidr";
import {
  classifyIntakeCategory,
  deriveClaimLifecycle,
  formatBusinessValidationIssue,
  getReferenceEntityDisplayMeta,
  getRemittanceAdjustmentDisplay,
  resolveAnalysisCurrency,
} from "../src/utils/businessMapping";
import { formatMoney, normalizeIsoCurrency } from "../src/utils/format";

function buildBaseRecord(overrides?: {
  financialCurrency?: string | null;
  lineCurrency?: string | null;
  currencyConsistent?: boolean;
  currenciesFound?: string[];
  pufCurrency?: string | null;
  anomalyEvaluated?: boolean;
  anomalyScore?: number | null;
}): ClaimAnalysisRecord {
  const finCurr =
    overrides && "financialCurrency" in overrides
      ? overrides.financialCurrency ?? null
      : "USD";
  const lineCurr =
    overrides && "lineCurrency" in overrides ? overrides.lineCurrency ?? null : "USD";
  const consistent = overrides?.currencyConsistent ?? true;
  const found = overrides?.currenciesFound ?? (lineCurr ? [lineCurr] : []);
  const pufCurr =
    overrides && "pufCurrency" in overrides ? overrides.pufCurrency ?? null : "USD";
  const evaluated = overrides?.anomalyEvaluated ?? false;
  const score =
    overrides && "anomalyScore" in overrides
      ? overrides.anomalyScore ?? null
      : evaluated
        ? 0.0
        : null;

  return {
    analysis_id: "98178354-6095-4228-894c-3cc92a21c34b",
    source_type: "CANONICAL",
    source_id: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
    intake_id: null,
    dispute_claim_id: "138aef56-ce19-46e8-b79f-d2e490d7f680",
    dispute_id: "238aef56-ce19-46e8-b79f-d2e490d7f681",
    analysis_version: 11,
    is_latest: true,
    analysis_status: "COMPLETED",
    source_snapshot_hash: "abc123",
    currency_consistent: consistent,
    financial: {
      claim_id: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
      currency: finCurr,
      total_billed_header: "250.00",
      total_allowed_header: "100.00",
      total_paid_header: evaluated ? "100.00" : null,
      total_billed_lines: "250.00",
      total_allowed_lines: "100.00",
      total_paid_lines: evaluated ? "100.00" : null,
      line_billed_aggregate: {
        amount: "250.00",
        status: "COMPLETE",
        lines_with_values: 1,
        total_lines: 1,
      },
      line_allowed_aggregate: {
        amount: "100.00",
        status: "COMPLETE",
        lines_with_values: 1,
        total_lines: 1,
      },
      line_paid_aggregate: {
        amount: evaluated ? "100.00" : null,
        status: evaluated ? "COMPLETE" : "UNAVAILABLE",
        lines_with_values: evaluated ? 1 : 0,
        total_lines: 1,
      },
      billed_amount_effective: "250.00",
      billed_amount_source: "HEADER",
      allowed_amount_effective: "100.00",
      allowed_amount_source: "HEADER",
      paid_amount_effective: evaluated ? "100.00" : null,
      paid_amount_source: evaluated ? "HEADER" : "UNAVAILABLE",
      total_disallowed_calculated: "150.00",
      total_disputed_calculated: evaluated ? "150.00" : null,
      payment_ratio_billed: evaluated ? "0.4000" : null,
      payment_ratio_allowed: evaluated ? "1.0000" : null,
      data_completeness: evaluated ? "COMPLETE" : "MISSING_PAYMENT_DATA",
      lines: [
        {
          line_number: 1,
          billed_amount: "250.00",
          allowed_amount: "100.00",
          paid_amount: evaluated ? "100.00" : null,
          currency: lineCurr,
          disallowed_amount: "150.00",
          disputed_amount: evaluated ? "150.00" : null,
          payment_ratio_billed: evaluated ? "0.4000" : null,
          payment_ratio_allowed: evaluated ? "1.0000" : null,
          warnings: [],
        },
      ],
      warnings: [],
    },
    consistency: {
      is_consistent: consistent,
      status: consistent ? "PERFECT_MATCH" : "CURRENCY_MISMATCH",
      currency_consistent: consistent,
      currencies_found: found,
      billed_consistency: null,
      allowed_consistency: null,
      paid_consistency: null,
      issues: [],
    },
    remittance: {
      claim_id: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
      billed_amount: "250.00",
      paid_amount: evaluated ? "100.00" : null,
      net_reduction: evaluated ? "150.00" : null,
      total_adjustments: "0.00",
      unreconciled_delta: evaluated ? "150.00" : null,
      status: evaluated ? "UNRECONCILED_GAP" : "MISSING_CLAIM_TOTALS",
      is_reconciled: false,
      carc_group_breakdown: [],
      top_reason_codes: [],
      notes: [],
    },
    segmentation: {
      claim_id: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
      assigned_segment: "ROUTINE_OUTPATIENT",
      confidence: 0.8,
      matched_rules: ["ROUTINE_OUTPATIENT"],
      segment_rationale: "Routine outpatient classification.",
      line_count: 1,
      primary_service_code: "99213",
      primary_place_of_service: null,
      pos_status: "MISSING",
      pos_raw: null,
      evidence_used: ["Primary procedure code 99213"],
      limitations: ["Place of Service (POS) was not supplied."],
      warnings: [],
      model_version: "a02-segment-rule-v1.2",
    },
    anomaly: {
      claim_id: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
      is_anomaly: false,
      anomaly_score: score,
      severity: evaluated ? "NORMAL" : "INSUFFICIENT_DATA",
      evaluation_status: evaluated ? "EVALUATED" : "NOT_EVALUATED",
      anomaly_decision: evaluated ? "NO_ANOMALY_DETECTED" : "NOT_EVALUATED",
      not_evaluated_reason: evaluated ? null : "Missing paid amount",
      payment_data_available: evaluated,
      internal_cohort_available: false,
      internal_cohort_size: 0,
      internal_cohort_min_threshold: 15,
      external_benchmark_available: true,
      external_benchmark_sample_count: 107,
      evaluated_metrics: evaluated ? ["paid_amount"] : [],
      unevaluated_metrics: evaluated ? [] : ["paid_amount"],
      detection_method: "CMS_PUF_BENCHMARK",
      cohort_key: "CMS_PUF:99213",
      cohort_size: 107,
      model_version: "a02-mad-v1.2",
      features_evaluated: { paid_amount: evaluated ? 100.0 : null },
      contributing_factors: [],
      puf_benchmark_comparison: {
        dataset_type: "QPA_OFFERS",
        dataset_version: "CMS Federal IDR QPA_OFFERS (2024, 2025)",
        currency: pufCurr,
        valid_initial_paid_count: 107,
        total_puf_records_sampled: 107,
        initial_paid_median: 55.85,
        qpa_median: 73.96,
        prevailing_offer_median: 319.2,
      },
      warnings: [],
    },
    warnings: [],
    stale_retries: 0,
    deadlock_retries: 0,
    details: {},
    created_at: "2026-11-10T19:46:15Z",
  };
}

test("formatMoney never silently invents USD when currency is missing or invalid", () => {
  assert.equal(formatMoney("250.00", "USD"), "$250.00");
  assert.equal(formatMoney("250.00", "EUR"), "€250.00");
  assert.equal(formatMoney("250.00", null), "250.00 (Currency Unavailable)");
  assert.equal(formatMoney("250.00", undefined), "250.00 (Currency Unavailable)");
  assert.equal(formatMoney("250.00", "US"), "250.00 (Currency Unavailable)");
  assert.equal(formatMoney("250.00", ""), "250.00 (Currency Unavailable)");
  assert.equal(normalizeIsoCurrency(" usd "), "USD");
  assert.equal(normalizeIsoCurrency("12"), null);
});

test("Currency Case 1: financial.currency = USD resolves USD and formats claim displays", () => {
  const rec = buildBaseRecord({
    financialCurrency: "USD",
    lineCurrency: "USD",
    currencyConsistent: true,
    currenciesFound: ["USD"],
  });
  const res = resolveAnalysisCurrency(rec);
  assert.equal(res.currency, "USD");
  assert.equal(res.source, "FINANCIAL");

  const html = renderToStaticMarkup(<AnalysisResultsView record={rec} />);
  assert.ok(html.includes("Currency: USD"));
  assert.ok(html.includes("Claim Amount Comparison (USD)"));
  assert.ok(html.includes("$250.00"));
});

test("Currency Case 2: financial.currency = null with consistent single USD resolves USD", () => {
  const rec = buildBaseRecord({
    financialCurrency: null,
    lineCurrency: "USD",
    currencyConsistent: true,
    currenciesFound: ["USD"],
  });
  const res = resolveAnalysisCurrency(rec);
  assert.equal(res.currency, "USD");
  assert.equal(res.source, "CONSISTENCY");

  const html = renderToStaticMarkup(<AnalysisResultsView record={rec} />);
  assert.ok(html.includes("Currency: USD (Consistent Line Currency)"));
  assert.ok(html.includes("Claim Amount Comparison (USD)"));
  assert.ok(html.includes("$250.00"));
});

test("Currency Case 3: financial.currency = null with multiple currencies marks currency unavailable", () => {
  const rec = buildBaseRecord({
    financialCurrency: null,
    lineCurrency: null,
    currencyConsistent: true,
    currenciesFound: ["USD", "EUR"],
  });
  const res = resolveAnalysisCurrency(rec);
  assert.equal(res.currency, null);
  assert.equal(res.source, "UNAVAILABLE");
  assert.equal(res.label, "Unavailable (Multiple Currencies)");

  const html = renderToStaticMarkup(<AnalysisResultsView record={rec} />);
  assert.ok(html.includes("Currency: Unavailable (Multiple Currencies)"));
  assert.ok(html.includes("Claim Amount Comparison (Currency Unavailable)"));
  assert.ok(html.includes("250.00 (Currency Unavailable)"));
});

test("Currency Case 4: financial.currency = null with no currency evidence marks currency unavailable everywhere", () => {
  const rec = buildBaseRecord({
    financialCurrency: null,
    lineCurrency: null,
    currencyConsistent: true,
    currenciesFound: [],
    pufCurrency: null,
    anomalyEvaluated: true,
    anomalyScore: 0.0,
  });
  const res = resolveAnalysisCurrency(rec);
  assert.equal(res.currency, null);
  assert.equal(res.source, "UNAVAILABLE");

  const remAdj = getRemittanceAdjustmentDisplay(rec, res.currency);
  assert.equal(remAdj.displayText, "0.00 (Currency Unavailable)");

  const html = renderToStaticMarkup(<AnalysisResultsView record={rec} />);
  assert.ok(!html.includes("$"), "Must not emit any '$' currency symbol without evidence");
  assert.ok(html.includes("250.00 (Currency Unavailable)"));
  assert.ok(html.includes("55.85 (Currency Unavailable)"));
  assert.ok(html.includes("Claim Amount Comparison (Currency Unavailable)"));
});

test("Currency Case 5: inconsistent currency data (currency_consistent = false) refuses USD fallback", () => {
  const rec = buildBaseRecord({
    financialCurrency: null,
    lineCurrency: null,
    currencyConsistent: false,
    currenciesFound: ["USD"],
    pufCurrency: "USD",
  });
  const res = resolveAnalysisCurrency(rec);
  assert.equal(res.currency, null);
  assert.equal(res.source, "UNAVAILABLE");
  assert.equal(res.label, "Unavailable (Inconsistent)");

  const html = renderToStaticMarkup(<AnalysisResultsView record={rec} />);
  assert.ok(html.includes("Currency: Unavailable (Inconsistent)"));
  assert.ok(html.includes("250.00 (Currency Unavailable)"));
  // CMS PUF reference uses its own explicit dataset currency ("USD")
  assert.ok(html.includes("$55.85"));
});

test("Anomaly UI distinguishes NOT_EVALUATED null score from EVALUATED 0.0 score", () => {
  const notEvalHtml = renderToStaticMarkup(
    <AnalysisResultsView record={buildBaseRecord({ anomalyEvaluated: false, anomalyScore: null })} />
  );
  assert.ok(notEvalHtml.includes("Not Evaluated"));
  assert.ok(notEvalHtml.includes("Unavailable — Not Evaluated"));

  const evalZeroHtml = renderToStaticMarkup(
    <AnalysisResultsView record={buildBaseRecord({ anomalyEvaluated: true, anomalyScore: 0.0 })} />
  );
  assert.ok(evalZeroHtml.includes("No Anomaly Detected"));
  assert.ok(evalZeroHtml.includes("0.00"));
  assert.ok(!evalZeroHtml.includes("Unavailable — Not Evaluated"));
});



test("Phase 2/5 UI renders neutral PUF reliability, metric counts, multi-line table, and Business vs Developer mode", () => {
  const rec = buildBaseRecord({ anomalyEvaluated: true, anomalyScore: 0.0 });
  rec.anomaly = {
    ...rec.anomaly!,
    internal_cohort_available: false,
    internal_cohort_size: 2,
    internal_payer_cohort_size: 1,
    internal_service_code_cohort_size: 2,
    internal_cohort_min_threshold: 15,
    internal_comparison_used: false,
    external_benchmark_available: true,
    external_benchmark_sample_count: 3,
    external_benchmark_selection: "QPA_OFFERS (POS: 11)",
    actual_benchmark_source: "EXTERNAL_CMS_PUF",
    fallback_reason:
      "Payer cohort sample size (1) and procedure cohort sample size (2) are below internal threshold (15); evaluated CMS PUF external reference.",
    evaluation_scope: "LINE_LEVEL_AGGREGATION",
    line_attribution_status: "LINE_LEVEL_PAID",
    methodology_summary: "Independent per-line evaluation across 2 lines.",
    evaluated_line_count: 1,
    total_line_count: 2,
    limitations: ["Line #2 lacked benchmark data."],
    line_results: [
      {
        line_number: 1,
        service_code: "99213",
        place_of_service: "11",
        billed_amount: 250,
        allowed_amount: 100,
        paid_amount: 39.98,
        paid_data_source: "LINE_PAID",
        is_anomaly: false,
        anomaly_score: 0.0,
        severity: "NORMAL",
        evaluation_status: "EVALUATED",
        anomaly_decision: "NO_ANOMALY_DETECTED",
        not_evaluated_reason: null,
        detection_method: "CMS_PUF_BENCHMARK",
        cohort_key: "CMS_PUF:99213|POS:11",
        cohort_size: 3,
        contributing_factors: [],
        puf_benchmark_comparison: null,
        warnings: [],
      },
      {
        line_number: 2,
        service_code: "UNSEEN",
        place_of_service: "11",
        billed_amount: 100,
        allowed_amount: null,
        paid_amount: null,
        paid_data_source: "MISSING",
        is_anomaly: false,
        anomaly_score: null,
        severity: "INSUFFICIENT_DATA",
        evaluation_status: "NOT_EVALUATED",
        anomaly_decision: "NOT_EVALUATED",
        not_evaluated_reason: "Missing line paid amount",
        detection_method: "INSUFFICIENT_DATA",
        cohort_key: "UNKNOWN",
        cohort_size: 0,
        contributing_factors: [],
        puf_benchmark_comparison: null,
        warnings: [],
      },
    ],
    puf_benchmark_comparison: {
      dataset_type: "QPA_OFFERS",
      dataset_version: "CMS Federal IDR QPA_OFFERS · Release 2025 Q4",
      publication_release: "2025 Q4",
      source_file_names: ["federal-idr-puf-2025-q4-qpa-and-offers.csv"],
      service_years: ["2025"],
      sampling_methodology: "COMPLETE_POPULATION",
      matching_record_count: 5,
      total_population_count: 5,
      total_puf_records_sampled: 5,
      requested_place_of_service: "11",
      actual_pos_scope: "11",
      valid_initial_paid_count: 3,
      suppressed_initial_paid_count: 1,
      invalid_or_unavailable_initial_paid_count: 1,
      valid_qpa_count: 4,
      suppressed_qpa_count: 1,
      invalid_or_unavailable_qpa_count: 0,
      valid_prevailing_offer_count: 2,
      suppressed_prevailing_offer_count: 2,
      invalid_or_unavailable_prevailing_offer_count: 1,
      initial_paid_median: 39.98,
      qpa_median: 53.49,
      prevailing_offer_median: 375.0,
      is_low_sample: false,
      reliability_status: "UNCLASSIFIED",
      reliability_criteria_documented: false,
      min_recommended_sample_size: null,
      reliability_explanation:
        "3 valid initial-payment record(s) matched out of 5 records; CMS PUF statistical reliability threshold is not documented.",
      limitations: ["Quartiles withheld where valid metric observations < 4."],
      alternative_datasets_available: ["GENERAL_OON"],
      supports_dollar_payment_scoring: true,
      currency: "USD",
      broader_scope_reference: {
        note: "All-POS 99213 reference has 107 records.",
        initial_paid_median: 55.85,
      },
    },
  };

  // Default Business Operations Mode: neutral PUF coverage, metric counts, NO internal IDs/cohort keys/CSV filenames/Sufficient Sample
  const businessHtml = renderToStaticMarkup(
    <AnalysisResultsView record={rec} claimReferenceLabel="CLM-BIZ-001" />
  );
  assert.ok(businessHtml.includes("CLM-BIZ-001"));
  assert.ok(businessHtml.includes("2025 Q4"));
  assert.ok(businessHtml.includes("Service Years Covered:"));
  assert.ok(businessHtml.includes("1. Internal Payer Historical Cohort"));
  assert.ok(businessHtml.includes("1 claims (min 15)"));
  assert.ok(businessHtml.includes("2. Internal Procedure Historical Cohort"));
  assert.ok(businessHtml.includes("2 claims (min 15)"));
  assert.ok(businessHtml.includes("3 valid · 1 suppressed · 1 invalid"));
  assert.ok(businessHtml.includes("4 valid · 1 suppressed · 0 invalid"));
  assert.ok(businessHtml.includes("2 valid · 2 suppressed · 1 invalid"));
  assert.ok(businessHtml.includes("valid Initial Paid observation(s)"));
  assert.ok(businessHtml.includes("External Reference Sample Coverage &amp; Limitations"));
  assert.ok(businessHtml.includes("Broader All-POS Reference Context:"));
  assert.ok(businessHtml.includes("Per-Line Anomaly Assessment (1/2 lines evaluated)"));
  assert.ok(businessHtml.includes("Missing line paid amount"));
  assert.ok(!businessHtml.includes("Sufficient Sample"));
  assert.ok(!businessHtml.includes("Low Benchmark Sample Reliability"));
  assert.ok(!businessHtml.includes("federal-idr-puf-2025-q4-qpa-and-offers.csv"));
  assert.ok(!businessHtml.includes("CMS_PUF:99213|POS:11"));
  assert.ok(!businessHtml.includes(rec.analysis_id));

  // Developer Mode: exposes technical diagnostics including cohort key, UUIDs, and CSV filenames
  const devHtml = renderToStaticMarkup(
    <AnalysisResultsView
      record={rec}
      claimReferenceLabel="CLM-BIZ-001"
      maskSensitiveRefs={false}
      developerMode={true}
    />
  );
  assert.ok(devHtml.includes("Developer &amp; Technical Diagnostics"));
  assert.ok(devHtml.includes("federal-idr-puf-2025-q4-qpa-and-offers.csv"));
  assert.ok(devHtml.includes("CMS_PUF:99213|POS:11"));
  assert.ok(devHtml.includes(rec.analysis_id));
  assert.ok(devHtml.includes("GENERAL_OON"));
});

test("Phase 3 UI status mapping & validation panel render reference_validation errors cleanly", async () => {
  const { getIntakeValidationDisplayMeta } = await import("../src/utils/businessMapping");
  const { IntakeValidationPanel } = await import("../src/features/claims/IntakeValidationPanel");
  assert.equal(
    getIntakeValidationDisplayMeta("REFERENCE_FAILED", "MISSING_REQUIRED_REFERENCES").label,
    "Missing Entity References"
  );
  assert.equal(
    getIntakeValidationDisplayMeta("REFERENCE_FAILED", "REFERENCE_NOT_FOUND").label,
    "Reference Not Found"
  );
  assert.equal(
    getIntakeValidationDisplayMeta("REFERENCE_FAILED", "REFERENCE_INACTIVE").label,
    "Inactive Entity Reference"
  );
  assert.equal(
    getIntakeValidationDisplayMeta("REFERENCE_FAILED", "REFERENCE_AMBIGUOUS").label,
    "Ambiguous Entity Reference"
  );
  assert.equal(
    getIntakeValidationDisplayMeta("READY_FOR_REVIEW", "RESOLVED").label,
    "Ready for Review"
  );

  const refFailedStaged = {
    intake_status: "REFERENCE_FAILED",
    reference_status: "MISSING_REQUIRED_REFERENCES",
    reference_summary: {
      patient_status: "MISSING",
      provider_status: "MISSING",
      payer_status: "MISSING",
      description: "Required entity reference(s) not supplied: patient, provider, payer.",
    },
    linked_dispute_id: null,
    patient_id: null,
    provider_organization_id: null,
    payer_organization_id: null,
    validation_result: {
      business_validation: { is_valid: true, errors: [], warnings: [] },
      reference_validation: {
        is_valid: false,
        errors: [
          { code: "MISSING_REFERENCE", field: "patient_reference", message: "patient_reference reference is required" },
          { code: "MISSING_REFERENCE", field: "provider_reference", message: "provider_reference reference is required" },
          { code: "MISSING_REFERENCE", field: "payer_reference", message: "payer_reference reference is required" },
        ],
        warnings: [],
      },
    },
    duplicate_result: { is_duplicate: false },
  };
  const panelHtml = renderToStaticMarkup(
    <IntakeValidationPanel staged={refFailedStaged} />
  );
  assert.ok(panelHtml.includes("Missing Entity References"));
  assert.ok(panelHtml.includes("Not Supplied"));
  assert.ok(panelHtml.includes("patient_reference reference is required"));
  assert.ok(panelHtml.includes("Pre-Dispute Claim (Unlinked)"));
  assert.ok(!panelHtml.includes("MISSING_REFERENCE"));

  const devPanelHtml = renderToStaticMarkup(
    <IntakeValidationPanel staged={refFailedStaged} developerMode={true} />
  );
  assert.ok(devPanelHtml.includes("MISSING_REFERENCE"));
});

test("Option B reproduction: missing paid with retrieved PUF shows 3 metric counts & zero contradictory warnings", async () => {
  const { organizeAnalysisWarnings } = await import("../src/utils/businessMapping");
  const rec = buildBaseRecord({ anomalyEvaluated: false, anomalyScore: null });
  rec.warnings = [
    "Payer cohort sample size (0) is below statistical reliability threshold (15); falling back.",
    "Service code cohort sample size (0) is below threshold (15); attempting CMS PUF external reference.",
    "Payment deviation not evaluated: paid amount is missing, so an anomaly score cannot be calculated.",
  ];
  rec.segmentation = {
    claim_id: rec.source_id,
    assigned_segment: "ROUTINE_OUTPATIENT",
    confidence: 0.72,
    matched_rules: [
      "ROUTINE_OUTPATIENT (DIAGNOSTIC_OUTPATIENT): Diagnostic service (70551) mapped to Routine Outpatient.",
    ],
    segment_rationale:
      "Classified under Routine Outpatient (the closest non-surgical outpatient category in the supported 5-segment taxonomy for a single-line diagnostic procedure such as 70551). Care setting could not be independently verified because Place of Service not supplied.",
    line_count: 1,
    primary_service_code: "70551",
    primary_place_of_service: null,
    pos_status: "MISSING",
    pos_raw: null,
    evidence_used: ["Primary procedure code 70551", "1 service line"],
    limitations: [
      "Place of Service (POS) was not supplied; segmentation relies strictly on CPT/service-code taxonomy and charge evidence.",
    ],
    warnings: [],
    model_version: "a02-segment-rule-v1.2",
  };
  rec.anomaly = {
    claim_id: rec.source_id,
    is_anomaly: false,
    anomaly_score: null,
    severity: "INSUFFICIENT_DATA",
    evaluation_status: "NOT_EVALUATED",
    anomaly_decision: "NOT_EVALUATED",
    not_evaluated_reason: "Missing paid amount",
    evaluation_scope: "NOT_EVALUATED",
    line_attribution_status: "NO_PAYMENT_DATA",
    methodology_summary:
      "Single-line benchmark lookup completed. Payment anomaly evaluation was skipped because the paid amount is unavailable.",
    evaluated_line_count: 0,
    total_line_count: 1,
    payment_data_available: false,
    internal_cohort_available: false,
    internal_cohort_size: 0,
    internal_payer_cohort_size: 0,
    internal_service_code_cohort_size: 0,
    internal_cohort_min_threshold: 15,
    internal_comparison_used: false,
    external_benchmark_available: true,
    external_benchmark_sample_count: 2165,
    external_benchmark_selection: "QPA_OFFERS (POS: ALL_POS)",
    actual_benchmark_source: "NONE",
    fallback_reason:
      "Internal payer-specific and procedure-specific cohorts were below the minimum comparison threshold. External CMS PUF reference data was retrieved for informational context. No scoring benchmark was applied because payment evaluation could not be performed.",
    evaluated_metrics: [],
    unevaluated_metrics: ["paid_amount", "puf_initial_paid_deviation"],
    detection_method: "CMS_PUF_BENCHMARK",
    cohort_key: "CMS_PUF:70551",
    cohort_size: 2165,
    model_version: "a02-mad-v1.3",
    features_evaluated: { paid_amount: null },
    contributing_factors: [],
    puf_benchmark_comparison: {
      dataset_type: "QPA_OFFERS",
      publication_release: "2025 Q4",
      service_years: ["2022", "2023", "2024", "2025"],
      matching_record_count: 2167,
      valid_initial_paid_count: 2165,
      suppressed_initial_paid_count: 2,
      invalid_or_unavailable_initial_paid_count: 0,
      valid_qpa_count: 1968,
      suppressed_qpa_count: 199,
      invalid_or_unavailable_qpa_count: 0,
      valid_offers_count: 1983,
      suppressed_offers_count: 184,
      invalid_or_unavailable_offers_count: 0,
      initial_paid_median: 134.47,
      qpa_median: 152.96,
      prevailing_offer_median: 616.2,
      reliability_status: "UNCLASSIFIED",
      reliability_criteria_documented: false,
      min_recommended_sample_size: null,
      currency: "USD",
    },
    warnings: rec.warnings,
  };

  rec.remittance = {
    claim_id: rec.source_id,
    billed_amount: null,
    paid_amount: null,
    net_reduction: null,
    total_adjustments: "0.00",
    unreconciled_delta: null,
    status: "MISSING_CLAIM_TOTALS",
    is_reconciled: false,
    carc_group_breakdown: [],
    top_reason_codes: [],
    notes: [],
  };
  rec.anomaly.puf_benchmark_comparison = {
    ...rec.anomaly.puf_benchmark_comparison!,
    selection_reason:
      "Selected QPA_OFFERS as primary dollar benchmark supporting Initial Payment, QPA, and Prevailing Offer comparison.",
  };

  // Warning aggregation uses structured anomaly and remittance fields rather than regex fallback text
  const groups = organizeAnalysisWarnings(
    rec.warnings,
    rec.segmentation.limitations,
    rec.anomaly,
    rec.remittance
  );
  const anomItems = groups.find((g) => g.key === "ANOMALY_LIMITATIONS")!.items;
  const joinedWarnings = anomItems.map((i) => i.businessSummary).join(" ");
  assert.ok(!joinedWarnings.includes("fell back to broader benchmark"));
  assert.ok(joinedWarnings.includes("informational context"));
  assert.ok(joinedWarnings.includes("No scoring benchmark was applied"));

  const remItems = groups.find((g) => g.key === "REMITTANCE_RECONCILIATION")!.items;
  assert.equal(remItems.length, 1);
  assert.ok(
    remItems[0].businessSummary.includes(
      "Remittance reconciliation was unavailable because billed and paid amounts were not supplied. No remittance adjustment records were available."
    )
  );

  // Balanced remittance leaves Group B clear
  const balancedGroups = organizeAnalysisWarnings(
    [],
    [],
    null,
    {
      ...rec.remittance,
      billed_amount: "500.00",
      paid_amount: "500.00",
      net_reduction: "0.00",
      status: "BALANCED",
      is_reconciled: true,
    }
  );
  assert.equal(
    balancedGroups.find((g) => g.key === "REMITTANCE_RECONCILIATION")!.items.length,
    0
  );

  // Full rendered markup shows Retrieved (not Selected) PUF labels, remittance notice, & 3 metric counts
  const html = renderToStaticMarkup(
    <AnalysisResultsView record={rec} claimReferenceLabel="A01-OPTION-B-TEST-20261107-001" />
  );
  assert.ok(
    html.includes(
      "Single-line benchmark lookup completed. Payment anomaly evaluation was skipped because the paid amount is unavailable."
    )
  );
  assert.ok(html.includes("Retrieved PUF Dataset:"));
  assert.ok(html.includes("Dataset Retrieval Basis:"));
  assert.ok(html.includes("Scoring Benchmark Status:"));
  assert.ok(!html.includes("Selected PUF Dataset:"));
  assert.ok(!html.includes("Selected Scoring Benchmark:"));
  assert.ok(html.includes("Remittance reconciliation was unavailable because billed and paid amounts were not supplied. No remittance adjustment records were available."));
  assert.ok(html.includes("2,165 valid Initial Paid observation(s)"));
  assert.ok(html.includes("2,165 valid"));
  assert.ok(html.includes("1,968 valid"));
  assert.ok(html.includes("1,983 valid"));
  assert.ok(html.includes("2,167 matching"));
  assert.ok(html.includes("Retrieved (Informational CMS PUF Only)"));
  assert.ok(html.includes("No Scoring Benchmark Used"));
  assert.ok(!html.includes("fell back to broader benchmark"));

  // When actually used for scoring, Selected Scoring Benchmark + Selected PUF Dataset + Selection Basis appear
  const scoredRec: typeof rec = {
    ...rec,
    anomaly: {
      ...rec.anomaly!,
      evaluation_status: "EVALUATED",
      anomaly_decision: "NO_ANOMALY_DETECTED",
      anomaly_score: 0.0,
      severity: "NORMAL",
      payment_data_available: true,
      actual_benchmark_source: "EXTERNAL_CMS_PUF",
    },
  };
  const scoredHtml = renderToStaticMarkup(
    <AnalysisResultsView record={scoredRec} claimReferenceLabel="CLM-SCORED-001" />
  );
  assert.ok(scoredHtml.includes("Selected Scoring Benchmark:"));
  assert.ok(scoredHtml.includes("Selected PUF Dataset:"));
  assert.ok(scoredHtml.includes("Selection Basis:"));
});

function buildStagedIntake(
  overrides?: Partial<ClaimIntakeDetailResponse>
): ClaimIntakeDetailResponse {
  return {
    intake_id: "a1111111-2222-3333-4444-555555555555",
    source_system: "EHR_BILLING",
    source_claim_id: "STAGE-CLM-2026-001",
    claim_type: "professional",
    claim_status: "active",
    claim_created_date: "2026-10-01",
    claim_received_date: "2026-10-02T10:00:00Z",
    patient_id: "b2222222-3333-4444-5555-666666666666",
    provider_organization_id: "c3333333-4444-5555-6666-777777777777",
    payer_organization_id: "d4444444-5555-6666-7777-888888888888",
    date_of_service: "2026-09-28",
    billed_amount: "1200.00",
    allowed_amount: "900.00",
    paid_amount: "650.00",
    currency: "USD",
    intake_status: "VALIDATED",
    a02_eligible: true,
    a02_ineligible_reason: null,
    reference_status: "RESOLVED",
    reference_summary: {
      reference_status: "RESOLVED",
      patient_status: "RESOLVED",
      provider_status: "RESOLVED",
      payer_status: "RESOLVED",
      error_codes: [],
      error_count: 0,
    },
    linked_dispute_claim_id: null,
    linked_dispute_id: null,
    created_at: "2026-10-02T10:00:00Z",
    updated_at: "2026-10-02T10:05:00Z",
    validation_result: {
      is_valid: true,
      errors: [],
      warnings: [],
    },
    duplicate_result: {
      is_duplicate: false,
      candidates: [],
    },
    lines: [
      {
        intake_line_id: "l1111111-2222-3333-4444-555555555555",
        intake_id: "a1111111-2222-3333-4444-555555555555",
        line_number: 1,
        service_code_system: "CPT",
        service_code: "99284",
        description: "Emergency department visit",
        service_date: "2026-09-28",
        units: "1",
        source_net_amount: "1200.00",
        currency: "USD",
        linked_dispute_line_item_id: null,
        created_at: "2026-10-02T10:00:00Z",
        updated_at: "2026-10-02T10:00:00Z",
      },
    ],
    ...overrides,
  };
}

function buildCanonicalClaim(
  overrides?: Partial<DisputeClaimResponse>
): DisputeClaimResponse {
  return {
    dispute_claim_id: "e5555555-6666-7777-8888-999999999999",
    dispute_id: "f6666666-7777-8888-9999-aaaaaaaaaaaa",
    claim_number: "DISP-CLM-2026-009",
    claim_type: "institutional",
    claim_status: "PERSISTED",
    patient_reference: "Patient/pt-4421",
    payer_claim_identifier: "PAYER-8821",
    claim_received_date: "2026-10-05T08:00:00Z",
    claim_created_date: "2026-10-04",
    billed_amount: "2400.00",
    allowed_amount: "1800.00",
    paid_amount: "1200.00",
    currency: "USD",
    fhir_claim_id: "Claim/fhir-009",
    source_system: "FHIR_R4",
    patient_id: "b2222222-3333-4444-5555-666666666666",
    created_at: "2026-10-05T08:00:00Z",
    lines: [
      {
        line_item_id: "line-canon-1",
        dispute_claim_id: "e5555555-6666-7777-8888-999999999999",
        dispute_id: "f6666666-7777-8888-9999-aaaaaaaaaaaa",
        line_number: 1,
        service_code_system: "CPT",
        service_code: "99285",
        service_description: "High complexity ED visit",
        modifiers: ["25"],
        place_of_service: "23",
        service_date: "2026-10-03",
        units: "1",
        billed_amount: "2400.00",
        allowed_amount: "1800.00",
        paid_amount: "1200.00",
        disputed_amount: "600.00",
        currency: "USD",
        fhir_item_sequence: 1,
        source_system: "FHIR_R4",
        created_at: "2026-10-05T08:00:00Z",
      },
    ],
    ...overrides,
  };
}

test("Workspace renders staged Option B pre-dispute claim with Business Operations vs Developer Mode separation", () => {
  const staged = buildStagedIntake();
  const htmlOps = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={staged.intake_id}
      staged={staged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="overview"
      developerMode={false}
      maskSensitiveRefs={true}
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(htmlOps.includes("STAGE-CLM-2026-001"));
  assert.ok(htmlOps.includes("Return to All Claims"));
  assert.ok(htmlOps.includes("Pre-Dispute Only"));
  assert.ok(htmlOps.includes("Run Analysis"));
  assert.ok(!htmlOps.includes("Edit Claim"));
  assert.ok(!htmlOps.includes("a1111111-2222-3333-4444-555555555555"));
  assert.ok(htmlOps.includes("Not Executed"));

  const htmlDev = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={staged.intake_id}
      staged={staged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="overview"
      developerMode={true}
      maskSensitiveRefs={false}
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(htmlDev.includes("a1111111-2222-3333-4444-555555555555"));
});

test("Workspace renders canonical Option A dispute-linked claim and Dispute & Documents honesty", () => {
  const canonical = buildCanonicalClaim();
  const overviewHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="CANONICAL"
      sourceId={canonical.dispute_claim_id}
      staged={null}
      canonical={canonical}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="overview"
      developerMode={false}
      maskSensitiveRefs={true}
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(overviewHtml.includes("DISP-CLM-2026-009"));
  assert.ok(overviewHtml.includes("Linked to Dispute"));
  assert.ok(overviewHtml.includes("Canonical Dispute Claim"));

  // Pre-dispute staged claim in Dispute & Documents tab avoids mocking documents
  const staged = buildStagedIntake();
  const docsStagedHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={staged.intake_id}
      staged={staged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="dispute-documents"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(docsStagedHtml.includes("No Dispute Created Yet (Pre-Dispute Claim)"));
  assert.ok(docsStagedHtml.includes("Document Workflow Not Exposed in Backend API"));
});

test("Workspace keeps DUPLICATE_REVIEW eligible for A02 while blocking REFERENCE_FAILED and VALIDATION_FAILED", () => {
  const dupStaged = buildStagedIntake({
    intake_status: "DUPLICATE_REVIEW",
    a02_eligible: true,
    duplicate_result: {
      is_duplicate: true,
      candidates: [
        {
          existing_claim_id: "99999999-8888-7777-6666-555555555555",
          match_type: "ATTRIBUTE_MATCH",
          confidence: "HIGH",
          reasons: ["Matching provider, patient, and service date"],
        },
      ],
    },
  });
  const dupCat = classifyIntakeCategory({
    sourceType: "STAGED",
    staged: dupStaged,
    canonical: null,
  });
  assert.equal(dupCat.key, "POTENTIAL_DUPLICATE");
  assert.equal(dupCat.a02Eligible, true);

  const dupHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={dupStaged.intake_id}
      staged={dupStaged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="intake-validation"
      developerMode={false}
      maskSensitiveRefs={true}
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(dupHtml.includes("Potential Duplicate"));
  assert.ok(!dupHtml.includes("99999999-8888-7777-6666-555555555555"));
  assert.ok(dupHtml.includes("Matching provider, patient, and service date"));

  // REFERENCE_FAILED must disable Run Analysis and mark Step 4 Blocked
  const refFailedStaged = buildStagedIntake({
    intake_status: "REFERENCE_FAILED",
    reference_status: "FAILED",
    a02_eligible: false,
    a02_ineligible_reason: "Unresolved patient reference",
    validation_result: {
      is_valid: true,
      reference_validation: {
        is_valid: false,
        errors: [
          {
            code: "PATIENT_NOT_FOUND",
            field: "patient_reference",
            message: "Patient reference could not be resolved",
          },
        ],
        warnings: [],
      },
      errors: [],
      warnings: [],
    },
  });
  const refCat = classifyIntakeCategory({
    sourceType: "STAGED",
    staged: refFailedStaged,
    canonical: null,
  });
  assert.equal(refCat.key, "REFERENCE_FAILED");
  assert.equal(refCat.a02Eligible, false);

  const refLifecycle = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged: refFailedStaged,
    canonical: null,
    latestAnalysis: null,
  });
  assert.equal(
    refLifecycle.find((s) => s.key === "ANALYSIS_A02")?.state,
    "BLOCKED"
  );

  const refHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={refFailedStaged.intake_id}
      staged={refFailedStaged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="intake-validation"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(refHtml.includes("Patient reference could not be resolved"));
  assert.ok(refHtml.includes("disabled"));

  // VALIDATION_FAILED also blocked
  const valFailedStaged = buildStagedIntake({
    intake_status: "VALIDATION_FAILED",
    a02_eligible: false,
    a02_ineligible_reason: "Missing claim date of service",
  });
  assert.equal(
    classifyIntakeCategory({
      sourceType: "STAGED",
      staged: valFailedStaged,
      canonical: null,
    }).a02Eligible,
    false
  );
});

test("Workspace distinguishes missing financial info on valid claim, empty A02 state, existing analysis, and immutable version history", () => {
  const missingFinStaged = buildStagedIntake({
    paid_amount: null,
    allowed_amount: null,
  });
  assert.equal(
    classifyIntakeCategory({
      sourceType: "STAGED",
      staged: missingFinStaged,
      canonical: null,
    }).a02Eligible,
    true
  );

  const noAnalysisHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={missingFinStaged.intake_id}
      staged={missingFinStaged}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="financial-analysis"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(noAnalysisHtml.includes("No A02 Claim Analysis executed yet"));
  assert.ok(noAnalysisHtml.includes("A02 analysis never runs automatically when opening a claim"));

  // Version 2 latest vs immutable Version 1 historical snapshot
  const v2 = buildBaseRecord({
    anomalyEvaluated: true,
    anomalyScore: 1.85,
  });
  v2.source_type = "STAGED";
  v2.source_id = missingFinStaged.intake_id;
  v2.analysis_version = 2;
  v2.is_latest = true;

  const v1 = buildBaseRecord({
    anomalyEvaluated: false,
    anomalyScore: null,
  });
  v1.analysis_id = "11111111-1111-1111-1111-111111111111";
  v1.source_type = "STAGED";
  v1.source_id = missingFinStaged.intake_id;
  v1.analysis_version = 1;
  v1.is_latest = false;

  const historyHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={missingFinStaged.intake_id}
      staged={missingFinStaged}
      canonical={null}
      latestAnalysis={v2}
      displayedAnalysis={v1}
      historyItems={[v2, v1]}
      historyTotal={2}
      activeTab="analysis-history"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
      onReturnToLatest={() => { }}
    />
  );
  assert.ok(historyHtml.includes("Version 2"));
  assert.ok(historyHtml.includes("Version 1"));
  assert.ok(historyHtml.includes("Not Evaluated (NULL)"));
  assert.ok(historyHtml.includes("Score 1.85"));

  const snapshotHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={missingFinStaged.intake_id}
      staged={missingFinStaged}
      canonical={null}
      latestAnalysis={v2}
      displayedAnalysis={v1}
      historyItems={[v2, v1]}
      historyTotal={2}
      activeTab="financial-analysis"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
      onReturnToLatest={() => { }}
    />
  );
  assert.ok(snapshotHtml.includes("Viewing immutable historical snapshot"));
  assert.ok(snapshotHtml.includes("Switch to Latest Version"));
});

test("Workspace handles loading skeleton, API error banner, empty lines, and never auto-triggers A02 on mount", () => {
  const skeletonHtml = renderToStaticMarkup(<WorkspaceSkeleton />);
  assert.ok(skeletonHtml.includes("Loading claim workspace"));

  const errHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId="a1111111-2222-3333-4444-555555555555"
      staged={null}
      canonical={null}
      latestAnalysis={null}
      displayedAnalysis={null}
      historyItems={[]}
      activeTab="overview"
      error={new Error("Failed to load staged intake record")}
      onBack={() => { }}
      onRetry={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
    />
  );
  assert.ok(errHtml.includes("Unable to load Claim Workspace"));
  assert.ok(errHtml.includes("Failed to load staged intake record"));

  // Lifecycle stepper renders cleanly across all 6 stages
  const stages = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged: buildStagedIntake({ lines: [] }),
    canonical: null,
    latestAnalysis: null,
  });
  const stepperHtml = renderToStaticMarkup(<ClaimLifecycleStepper stages={stages} />);
  assert.ok(stepperHtml.includes("Claim Received"));
  assert.ok(stepperHtml.includes("Subsequent Intelligence"));
  assert.ok(stepperHtml.includes("Not Executed"));

  // Verify explicit A02 analysis eligibility vs completed lifecycle state
  assert.equal(
    stages.find((s) => s.key === "ANALYSIS_A02")?.state,
    "PENDING"
  );
  const completedStages = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged: buildStagedIntake({ lines: [] }),
    canonical: null,
    latestAnalysis: buildBaseRecord({ anomalyEvaluated: false, anomalyScore: null }),
  });
  assert.equal(
    completedStages.find((s) => s.key === "ANALYSIS_A02")?.state,
    "COMPLETED"
  );
});

test("Intake & Validation UI distinguishes blocking failures vs non-blocking notices, friendly reference states, and honest duplicate match links", () => {
  // 1. Helpers treat MISSING_CLAIM_TYPE / MISSING_UNITS warnings as non-blocking INFO, not BLOCKING
  const claimTypeInfo = formatBusinessValidationIssue(
    {
      code: "MISSING_CLAIM_TYPE",
      field: "claim_type",
      message: "Claim type was not supplied by the source",
    },
    "INFO"
  );
  assert.equal(claimTypeInfo.fieldLabel, "Claim Type");
  assert.equal(claimTypeInfo.severity, "INFO");
  assert.equal(claimTypeInfo.severityLabel, "Informational (Non-Blocking)");

  const unitsInfo = formatBusinessValidationIssue(
    {
      code: "MISSING_UNITS",
      field: "lines[0].units",
      message: "Service units were not supplied",
    },
    "INFO"
  );
  assert.equal(unitsInfo.fieldLabel, "Line 1 · Service Units");
  assert.equal(unitsInfo.severity, "INFO");

  const emptyLinesErr = formatBusinessValidationIssue(
    {
      code: "EMPTY_CLAIM_LINES",
      field: "lines",
      message: "A claim must contain at least one line item",
    },
    "BLOCKING"
  );
  assert.equal(emptyLinesErr.severity, "BLOCKING");
  assert.equal(emptyLinesErr.severityLabel, "Blocking Failure");

  assert.equal(getReferenceEntityDisplayMeta("RESOLVED").label, "Resolved in Directory");
  assert.equal(getReferenceEntityDisplayMeta("MISSING").label, "Not Supplied");
  assert.equal(getReferenceEntityDisplayMeta("NOT_FOUND").label, "Not Found in Directory");

  // 2. Duplicate Screening with retrievable staged match + unretrievable canonical match + non-blocking warnings
  const dupWithMatches = buildStagedIntake({
    intake_status: "DUPLICATE_REVIEW",
    a02_eligible: true,
    paid_amount: null,
    validation_result: {
      business_validation: {
        is_valid: true,
        errors: [],
        warnings: [
          {
            code: "MISSING_CLAIM_TYPE",
            field: "claim_type",
            message: "Claim type was not supplied by the source",
          },
          {
            code: "MISSING_UNITS",
            field: "lines[0].units",
            message: "Service units were not supplied",
          },
        ],
      },
      reference_validation: {
        is_valid: true,
        errors: [],
        warnings: [],
      },
    },
    duplicate_result: {
      is_duplicate: true,
      candidates: [
        {
          existing_claim_id: "AUDIT-B-VALID-20261109-001",
          match_type: "EXACT_SOURCE_ID",
          confidence: "HIGH",
          reasons: ["Source system matches", "Source claim identifier matches"],
        },
        {
          existing_claim_id: "CANON-UNLOADED-999",
          match_type: "ATTRIBUTE_MATCH",
          confidence: "MEDIUM",
          reasons: ["Patient reference matches", "Provider reference matches"],
        },
      ],
    },
  });

  const panelOpsHtml = renderToStaticMarkup(
    <IntakeValidationPanel
      staged={dupWithMatches}
      developerMode={false}
      maskSensitiveRefs={true}
      duplicateMatches={{
        "AUDIT-B-VALID-20261109-001": {
          candidateKey: "AUDIT-B-VALID-20261109-001",
          claimReference: "AUDIT-B-VALID-20261109-001",
          retrievable: true,
          sourceType: "STAGED",
          sourceId: "6f6e590b-7ba3-48f5-97f7-fde8c69de380",
        },
        "CANON-UNLOADED-999": {
          candidateKey: "CANON-UNLOADED-999",
          claimReference: "CANON-UNLOADED-999",
          retrievable: false,
          unavailableReason: "Canonical match cannot be retrieved without dispute context.",
        },
      }}
      onOpenMatchingClaim={() => { }}
    />
  );

  // Duplicate screening details
  assert.ok(panelOpsHtml.includes("AUDIT-B-VALID-20261109-001"));
  assert.ok(panelOpsHtml.includes("HIGH Confidence"));
  assert.ok(panelOpsHtml.includes("Exact Source Claim ID Match"));
  assert.ok(panelOpsHtml.includes("Source claim identifier matches"));
  assert.ok(panelOpsHtml.includes("View Matching Claim"));
  // Non-retrievable match never invents a View button and displays honest reason
  assert.ok(panelOpsHtml.includes("CANON-UNLOADED-999"));
  assert.ok(panelOpsHtml.includes("Canonical match cannot be retrieved without dispute context."));
  // Business-friendly Reference Validation labels
  assert.ok(panelOpsHtml.includes("Resolved in Directory"));
  assert.ok(!panelOpsHtml.includes("b2222222-3333-4444-5555-666666666666"));
  // Business Validation structured table shows Mandatory Failures: 0 and non-blocking notices
  assert.ok(panelOpsHtml.includes("Mandatory Failures: 0"));
  assert.ok(panelOpsHtml.includes("Informational Notices: 2"));
  assert.ok(panelOpsHtml.includes("Claim Type"));
  assert.ok(panelOpsHtml.includes("Line 1 · Service Units"));
  assert.ok(panelOpsHtml.includes("Informational (Non-Blocking)"));
  // Financial completeness notice remains separate & A02 remains permitted
  assert.ok(panelOpsHtml.includes("Financial Completeness Notice:"));
  assert.ok(panelOpsHtml.includes("A02 Analysis Permitted"));

  // Developer Mode reveals technical codes and raw fields
  const panelDevHtml = renderToStaticMarkup(
    <IntakeValidationPanel
      staged={dupWithMatches}
      developerMode={true}
      maskSensitiveRefs={false}
    />
  );
  assert.ok(panelDevHtml.includes("lines[0].units"));
  assert.ok(panelDevHtml.includes("MISSING_UNITS"));
  assert.ok(panelDevHtml.includes("b2222222-3333-4444-5555-666666666666"));
});
