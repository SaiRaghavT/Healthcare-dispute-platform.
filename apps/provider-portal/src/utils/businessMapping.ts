import type {
  AnalysisWarning,
  AnomalyDetectionResult,
  ClaimAnalysisRecord,
  ClaimIntakeDetailResponse,
  DisputeClaimResponse,
  RemittanceReconciliationResult,
  SourceType,
  UnderpaymentAssessmentDetailResponse,
} from "../types/providerPreidr";
import { formatMoney, normalizeIsoCurrency } from "./format";

export type BadgeTone = "emerald" | "amber" | "rose" | "sky" | "indigo" | "slate";

const STATUS_META: Record<
  string,
  { label: string; tone: BadgeTone; description?: string }
> = {
  // Intake statuses
  RECEIVED: { label: "Received", tone: "sky" },
  VALIDATED: { label: "Validated", tone: "emerald" },
  READY_FOR_REVIEW: { label: "Ready for Review", tone: "emerald" },
  READY_TO_LINK: { label: "Ready to Link", tone: "emerald" },
  LINKED: { label: "Linked to Dispute", tone: "indigo" },
  PERSISTED: { label: "Claim Saved", tone: "emerald" },
  VALIDATION_FAILED: { label: "Needs Correction", tone: "rose" },
  REFERENCE_FAILED: { label: "Reference Validation Failed", tone: "rose" },
  MISSING_REQUIRED_REFERENCES: { label: "Missing Entity References", tone: "amber" },
  REFERENCE_NOT_FOUND: { label: "Reference Not Found", tone: "rose" },
  REFERENCE_INACTIVE: { label: "Inactive Entity Reference", tone: "rose" },
  REFERENCE_AMBIGUOUS: { label: "Ambiguous Entity Reference", tone: "rose" },
  INVALID_REFERENCE: { label: "Invalid Reference Format", tone: "rose" },
  MIXED_REFERENCE_ISSUES: { label: "Multiple Reference Issues", tone: "rose" },
  RESOLVED: { label: "References Resolved", tone: "emerald" },
  MISSING: { label: "Not Supplied", tone: "amber" },
  NOT_FOUND: { label: "Not Found in Directory", tone: "rose" },
  INACTIVE: { label: "Inactive Record", tone: "rose" },
  AMBIGUOUS: { label: "Multiple Matches", tone: "rose" },
  INVALID: { label: "Invalid Format", tone: "rose" },
  DUPLICATE_REVIEW: { label: "Potential Duplicate", tone: "amber" },
  DISPUTE_INVALID: { label: "Dispute Mismatch", tone: "rose" },

  // Benchmark / evaluation scopes
  UNCLASSIFIED: { label: "Reference Sample Unclassified", tone: "slate" },
  INTERNAL_PAYER_COHORT: { label: "Internal Payer Historical Cohort", tone: "indigo" },
  INTERNAL_SERVICE_CODE_COHORT: { label: "Internal Procedure Historical Cohort", tone: "indigo" },
  EXTERNAL_CMS_PUF: { label: "External CMS Federal IDR PUF", tone: "sky" },
  NONE: { label: "No Scoring Benchmark Used", tone: "amber" },
  SUFFICIENT: { label: "Sufficient Sample", tone: "emerald" },
  LOW_SAMPLE: { label: "Low Statistical Reliability", tone: "amber" },
  INSUFFICIENT: { label: "Insufficient Sample", tone: "rose" },
  SINGLE_LINE: { label: "Single-Line Evaluation", tone: "slate" },
  LINE_LEVEL_AGGREGATION: { label: "Per-Line Evaluation", tone: "indigo" },
  CLAIM_LEVEL_HOMOGENEOUS: { label: "Claim-Level (Identical CPT)", tone: "sky" },
  UNATTRIBUTABLE_CLAIM_LEVEL: { label: "Unattributable Lump-Sum Payment", tone: "amber" },

  // Pipeline execution
  COMPLETED: { label: "Execution Completed", tone: "emerald" },
  FAILED: { label: "Execution Failed", tone: "rose" },

  // Data completeness
  COMPLETE: { label: "Complete Data", tone: "emerald" },
  PARTIAL_DATA: { label: "Partial Data", tone: "amber" },
  MISSING_PAYMENT_DATA: { label: "Missing Payment Info", tone: "amber" },
  UNBILLED: { label: "Unbilled", tone: "slate" },
  NO_LINES: { label: "No Service Lines", tone: "rose" },

  // Consistency
  PERFECT_MATCH: { label: "Totals Match", tone: "emerald" },
  ROUNDING_VARIANCE: { label: "Minor Rounding Difference", tone: "amber" },
  MATERIAL_DISCREPANCY: { label: "Material Discrepancy", tone: "rose" },
  CURRENCY_MISMATCH: { label: "Currency Mismatch", tone: "rose" },
  DATA_INCOMPLETE: { label: "Incomplete Comparison", tone: "amber" },

  // Remittance
  BALANCED: { label: "Reconciled", tone: "emerald" },
  UNRECONCILED_GAP: { label: "Claim-record comparison residual", tone: "rose" },
  MISSING_REMITTANCE: { label: "No Claim-record Adjustments", tone: "amber" },
  MISSING_CLAIM_TOTALS: { label: "Missing Claim Totals", tone: "amber" },

  // Segmentation
  HIGH_DOLLAR_SURGICAL: { label: "High-Dollar Surgical", tone: "indigo" },
  MULTI_LINE_DIAGNOSTIC: { label: "Multi-Line Diagnostic", tone: "sky" },
  EMERGENCY_E_AND_M: { label: "Emergency Evaluation & Mgmt", tone: "amber" },
  ROUTINE_OUTPATIENT: { label: "Routine Outpatient", tone: "slate" },
  OTHER: { label: "Standard / Other", tone: "slate" },

  // Anomaly severity & evaluation status
  NORMAL: { label: "No Anomaly Detected", tone: "emerald" },
  LOW: { label: "Low Variance", tone: "amber" },
  MEDIUM: { label: "Moderate Anomaly", tone: "amber" },
  HIGH: { label: "High Anomaly Signal", tone: "rose" },
  INSUFFICIENT_DATA: { label: "Insufficient Cohort Data", tone: "slate" },
  MODEL_UNAVAILABLE: { label: "Experimental ML disabled", tone: "slate" },
  EVALUATED: { label: "Evaluated", tone: "emerald" },
  NOT_EVALUATED: { label: "Not Evaluated", tone: "amber" },
  ANOMALY_DETECTED: { label: "Anomaly Detected", tone: "rose" },
  NO_ANOMALY_DETECTED: { label: "No Anomaly Detected", tone: "emerald" },

  // Detection method
  ROBUST_MAD_PAYER: { label: "Payer Peer Benchmark (MAD)", tone: "indigo" },
  ROBUST_MAD_SERVICE_CODE: { label: "Procedure Benchmark (MAD)", tone: "indigo" },
  CMS_PUF_BENCHMARK: { label: "CMS Federal IDR Reference", tone: "sky" },
  ISOLATION_FOREST: { label: "Multi-Factor Outlier Model", tone: "indigo" },

  // Source type
  STAGED: { label: "Staged Claim", tone: "sky" },
  CANONICAL: { label: "Dispute Claim", tone: "indigo" },

  // Agent A03 — Underpayment Detection statuses & finding types
  PARTIAL: { label: "Partial Assessment", tone: "amber" },
  POTENTIAL_UNDERPAYMENT: { label: "Potential Underpayment", tone: "rose" },
  PAYMENT_VARIANCE: { label: "Payment Variance", tone: "amber" },
  INSUFFICIENT_EVIDENCE: { label: "Insufficient Evidence", tone: "slate" },
};

export function getBusinessStatusMeta(value: string | null | undefined): {
  label: string;
  tone: BadgeTone;
} {
  if (!value) {
    return { label: "Not Available", tone: "slate" };
  }
  return (
    STATUS_META[value] ?? {
      label: value
        .toLowerCase()
        .replace(/_/g, " ")
        .replace(/\b\w/g, (ch) => ch.toUpperCase()),
      tone: "slate",
    }
  );
}

export function getIntakeValidationDisplayMeta(
  intakeStatus: string | null | undefined,
  referenceStatus?: string | null
): {
  value: string;
  label: string;
  tone: BadgeTone;
} {
  if (intakeStatus === "REFERENCE_FAILED" && referenceStatus) {
    const meta = getBusinessStatusMeta(referenceStatus);
    return { value: referenceStatus, label: meta.label, tone: meta.tone };
  }
  const meta = getBusinessStatusMeta(intakeStatus);
  return {
    value: intakeStatus ?? "",
    label: meta.label,
    tone: meta.tone,
  };
}

export type IntakeCategoryKey =
  | "INCOMPLETE_DRAFT"
  | "POTENTIAL_DUPLICATE"
  | "REFERENCE_FAILED"
  | "VALIDATION_FAILED"
  | "ELIGIBLE_STAGED"
  | "CANONICAL_DISPUTE";

export interface IntakeClassificationSummary {
  key: IntakeCategoryKey;
  label: string;
  tone: BadgeTone;
  explanation: string;
  hasMissingFinancialInfo: boolean;
  missingFinancialNote: string | null;
  a02Eligible: boolean;
}

export function classifyIntakeCategory({
  sourceType,
  staged,
  canonical,
}: {
  sourceType: SourceType;
  staged: Pick<
    ClaimIntakeDetailResponse,
    | "intake_status"
    | "reference_status"
    | "billed_amount"
    | "allowed_amount"
    | "paid_amount"
    | "a02_eligible"
    | "a02_ineligible_reason"
    | "linked_dispute_id"
  > | null;
  canonical: Pick<
    DisputeClaimResponse,
    "claim_status" | "billed_amount" | "allowed_amount" | "paid_amount"
  > | null;
}): IntakeClassificationSummary {
  const isPresent = (v: unknown) =>
    v !== null && v !== undefined && String(v).trim() !== "";

  const rec = staged ?? canonical;
  const missingFields: string[] = [];
  if (rec) {
    if (!isPresent(rec.billed_amount)) missingFields.push("Billed");
    if (!isPresent(rec.allowed_amount)) missingFields.push("Allowed");
    if (!isPresent(rec.paid_amount)) missingFields.push("Paid");
  }
  const hasMissingFinancialInfo = missingFields.length > 0;
  const missingFinancialNote = hasMissingFinancialInfo
    ? `Missing optional financial amounts (${missingFields.join(", ")}). Missing financial data is tracked as a data completeness notice and does not block staging or A02 analysis.`
    : null;

  if (sourceType === "CANONICAL") {
    return {
      key: "CANONICAL_DISPUTE",
      label: "Canonical Dispute Claim",
      tone: "indigo",
      explanation:
        "Persisted canonical claim linked to a formal dispute after passing A01 intake, reference, and dispute alignment validation.",
      hasMissingFinancialInfo,
      missingFinancialNote,
      a02Eligible: true,
    };
  }

  const status = String(staged?.intake_status ?? "").toUpperCase();
  const a02Eligible =
    staged?.a02_eligible !== undefined
      ? staged.a02_eligible
      : status !== "REFERENCE_FAILED" && status !== "VALIDATION_FAILED";

  if (status === "REFERENCE_FAILED") {
    const refMeta = getIntakeValidationDisplayMeta(
      status,
      staged?.reference_status
    );
    return {
      key: "REFERENCE_FAILED",
      label: `Reference Validation Failed (${refMeta.label})`,
      tone: "rose",
      explanation:
        staged?.a02_ineligible_reason ??
        "Required patient, provider, or payer entity references could not be resolved during intake. Claim Analysis (A02) is blocked until resolved.",
      hasMissingFinancialInfo,
      missingFinancialNote,
      a02Eligible: false,
    };
  }

  if (status === "VALIDATION_FAILED") {
    return {
      key: "VALIDATION_FAILED",
      label: "Business Validation Failed",
      tone: "rose",
      explanation:
        staged?.a02_ineligible_reason ??
        "Mandatory structural or business validation rules failed at intake. Claim Analysis (A02) is blocked until corrected.",
      hasMissingFinancialInfo,
      missingFinancialNote,
      a02Eligible: false,
    };
  }

  if (status === "DUPLICATE_REVIEW") {
    return {
      key: "POTENTIAL_DUPLICATE",
      label: "Potential Duplicate (Review Required)",
      tone: "amber",
      explanation:
        "Flagged for duplicate screening during intake. Distinct from a validation failure—reviewer verification is required, and A02 financial analysis remains permitted.",
      hasMissingFinancialInfo,
      missingFinancialNote,
      a02Eligible,
    };
  }

  if (status === "RECEIVED") {
    return {
      key: "INCOMPLETE_DRAFT",
      label: "Incomplete Draft / Received",
      tone: "sky",
      explanation:
        "Claim intake record is staged in initial RECEIVED state prior to full review completion. Eligible for manual A02 analysis when line items are present.",
      hasMissingFinancialInfo,
      missingFinancialNote,
      a02Eligible,
    };
  }

  return {
    key: "ELIGIBLE_STAGED",
    label: staged?.linked_dispute_id
      ? "Validated & Linked Staged Claim"
      : "Validated Pre-Dispute Staged Claim",
    tone: "emerald",
    explanation: staged?.linked_dispute_id
      ? "Staged claim passed A01 intake validation and is associated with a formal dispute."
      : "Staged claim passed A01 intake validation under Option B without requiring an immediate dispute link. Eligible for manual A02 analysis.",
    hasMissingFinancialInfo,
    missingFinancialNote,
    a02Eligible,
  };
}

export type LifecycleStageState =
  | "COMPLETED"
  | "ATTENTION"
  | "BLOCKED"
  | "PENDING"
  | "NOT_APPLICABLE";

export interface ClaimLifecycleStage {
  step: number;
  key:
    | "RECEIVED"
    | "VALIDATION"
    | "STAGING_OR_LINKED"
    | "ANALYSIS_A02"
    | "FUTURE_INTELLIGENCE"
    | "DISPUTE_ASSOCIATION";
  title: string;
  state: LifecycleStageState;
  statusLabel: string;
  detail: string;
}

export function deriveClaimLifecycle({
  sourceType,
  staged,
  canonical,
  latestAnalysis,
  latestAssessment,
  assessmentExecuting,
}: {
  sourceType: SourceType;
  staged: Pick<
    ClaimIntakeDetailResponse,
    | "intake_status"
    | "reference_status"
    | "linked_dispute_id"
    | "claim_received_date"
    | "a02_eligible"
  > | null;
  canonical: Pick<
    DisputeClaimResponse,
    "claim_status" | "dispute_id" | "claim_received_date"
  > | null;
  latestAnalysis: Pick<
    ClaimAnalysisRecord,
    "analysis_status" | "analysis_version" | "created_at"
  > | null;
  latestAssessment?: Pick<
    UnderpaymentAssessmentDetailResponse,
    "assessment_status" | "assessment_version" | "created_at"
  > | null;
  assessmentExecuting?: boolean;
}): ClaimLifecycleStage[] {
  const intakeStatus = String(staged?.intake_status ?? "").toUpperCase();
  const classification = classifyIntakeCategory({
    sourceType,
    staged: staged
      ? {
          ...staged,
          billed_amount: null,
          allowed_amount: null,
          paid_amount: null,
          a02_ineligible_reason: null,
        }
      : null,
    canonical: canonical
      ? {
          ...canonical,
          billed_amount: null,
          allowed_amount: null,
          paid_amount: null,
        }
      : null,
  });

  const stage2: ClaimLifecycleStage =
    sourceType === "CANONICAL"
      ? {
          step: 2,
          key: "VALIDATION",
          title: "Intake Validation",
          state: "COMPLETED",
          statusLabel: "Passed",
          detail:
            "Passed business, reference, and dispute-alignment validation at intake.",
        }
      : classification.key === "REFERENCE_FAILED" ||
        classification.key === "VALIDATION_FAILED"
      ? {
          step: 2,
          key: "VALIDATION",
          title: "Intake Validation",
          state: "BLOCKED",
          statusLabel:
            classification.key === "REFERENCE_FAILED"
              ? "Reference Failed"
              : "Validation Failed",
          detail: classification.explanation,
        }
      : classification.key === "POTENTIAL_DUPLICATE"
      ? {
          step: 2,
          key: "VALIDATION",
          title: "Intake Validation",
          state: "ATTENTION",
          statusLabel: "Duplicate Review",
          detail:
            "References and mandatory business checks passed; flagged as Potential Duplicate for review.",
        }
      : classification.key === "INCOMPLETE_DRAFT"
      ? {
          step: 2,
          key: "VALIDATION",
          title: "Intake Validation",
          state: "PENDING",
          statusLabel: "Draft / Received",
          detail: "Claim received in staging; full intake review not yet finalized.",
        }
      : {
          step: 2,
          key: "VALIDATION",
          title: "Intake Validation",
          state: "COMPLETED",
          statusLabel: "Passed",
          detail:
            "Passed A01 reference resolution and business validation checks.",
        };

  const isLinked =
    sourceType === "CANONICAL" || Boolean(staged?.linked_dispute_id);
  const stage3: ClaimLifecycleStage = isLinked
    ? {
        step: 3,
        key: "STAGING_OR_LINKED",
        title: "Claim State",
        state: "COMPLETED",
        statusLabel: "Dispute-Linked",
        detail:
          sourceType === "CANONICAL"
            ? "Canonical dispute claim persisted under Option A."
            : "Staged claim linked to an existing dispute.",
      }
    : {
        step: 3,
        key: "STAGING_OR_LINKED",
        title: "Claim State",
        state: "COMPLETED",
        statusLabel: "Staged (Pre-Dispute)",
        detail: `Held in Option B staging (${getBusinessStatusMeta(intakeStatus || "READY_FOR_REVIEW").label}).`,
      };

  const stage4: ClaimLifecycleStage = latestAnalysis
    ? latestAnalysis.analysis_status === "COMPLETED"
      ? {
          step: 4,
          key: "ANALYSIS_A02",
          title: "Financial Analysis (A02)",
          state: "COMPLETED",
          statusLabel: `Completed (v${latestAnalysis.analysis_version})`,
          detail: `Version ${latestAnalysis.analysis_version} persisted from explicit A02 execution.`,
        }
      : {
          step: 4,
          key: "ANALYSIS_A02",
          title: "Financial Analysis (A02)",
          state: "BLOCKED",
          statusLabel: `Failed (v${latestAnalysis.analysis_version})`,
          detail: `Latest execution (v${latestAnalysis.analysis_version}) failed; review error notices before re-running.`,
        }
    : !classification.a02Eligible
    ? {
        step: 4,
        key: "ANALYSIS_A02",
        title: "Financial Analysis (A02)",
        state: "BLOCKED",
        statusLabel: "Blocked by Validation",
        detail: "Resolve intake validation or entity reference errors to enable A02.",
      }
    : {
        step: 4,
        key: "ANALYSIS_A02",
        title: "Financial Analysis (A02)",
        state: "PENDING",
        statusLabel: "Not Yet Executed",
        detail: "Eligible for manual A02 execution (never triggered automatically).",
      };

  let stage5: ClaimLifecycleStage;
  const isA02Completed = latestAnalysis?.analysis_status === "COMPLETED";

  if (!isA02Completed) {
    stage5 = {
      step: 5,
      key: "FUTURE_INTELLIGENCE",
      title: "Subsequent Intelligence (A03)",
      state: "NOT_APPLICABLE",
      statusLabel: "Not Executed",
      detail:
        "Subsequent intelligence modules (A03–A07) require completed Claim Analysis (A02).",
    };
  } else if (assessmentExecuting) {
    stage5 = {
      step: 5,
      key: "FUTURE_INTELLIGENCE",
      title: "Underpayment (A03)",
      state: "ATTENTION",
      statusLabel: "In Progress",
      detail:
        "Evaluating contractual benchmarks against A02 analysis snapshot...",
    };
  } else if (latestAssessment) {
    if (latestAssessment.assessment_status === "COMPLETED") {
      stage5 = {
        step: 5,
        key: "FUTURE_INTELLIGENCE",
        title: "Underpayment (A03)",
        state: "COMPLETED",
        statusLabel: `Completed (v${latestAssessment.assessment_version})`,
        detail: `Contractual underpayment assessment v${latestAssessment.assessment_version} persisted.`,
      };
    } else if (latestAssessment.assessment_status === "FAILED") {
      stage5 = {
        step: 5,
        key: "FUTURE_INTELLIGENCE",
        title: "Underpayment (A03)",
        state: "BLOCKED",
        statusLabel: `Failed (v${latestAssessment.assessment_version})`,
        detail:
          "Underpayment assessment failed; review error notices before re-running.",
      };
    } else if (latestAssessment.assessment_status === "PARTIAL") {
      stage5 = {
        step: 5,
        key: "FUTURE_INTELLIGENCE",
        title: "Underpayment (A03)",
        state: "ATTENTION",
        statusLabel: `Partial (v${latestAssessment.assessment_version})`,
        detail:
          "Assessment evaluated with partial contractual benchmark coverage.",
      };
    } else {
      stage5 = {
        step: 5,
        key: "FUTURE_INTELLIGENCE",
        title: "Underpayment (A03)",
        state: "ATTENTION",
        statusLabel: latestAssessment.assessment_status,
        detail: `Assessment evaluated with status ${latestAssessment.assessment_status}.`,
      };
    }
  } else {
    stage5 = {
      step: 5,
      key: "FUTURE_INTELLIGENCE",
      title: "Underpayment (A03)",
      state: "PENDING",
      statusLabel: "Eligible for A03",
      detail:
        "A02 snapshot verified. Ready for manual Underpayment Detection (A03).",
    };
  }

  const stage6: ClaimLifecycleStage = isLinked
    ? {
        step: 6,
        key: "DISPUTE_ASSOCIATION",
        title: "Dispute Association",
        state: "COMPLETED",
        statusLabel: "Linked to Dispute",
        detail: "Associated with an active formal dispute record.",
      }
    : {
        step: 6,
        key: "DISPUTE_ASSOCIATION",
        title: "Dispute Association",
        state: "NOT_APPLICABLE",
        statusLabel: "Pre-Dispute Only",
        detail: "No dispute created yet under Option B pre-dispute staging.",
      };

  return [
    {
      step: 1,
      key: "RECEIVED",
      title: "Claim Received",
      state: "COMPLETED",
      statusLabel: "Recorded",
      detail:
        sourceType === "CANONICAL"
          ? "Claim intake recorded and persisted."
          : "FHIR Claim payload normalized and staged.",
    },
    stage2,
    stage3,
    stage4,
    stage5,
    stage6,
  ];
}

export function describeAmountSource(source: string): string {
  switch (source) {
    case "HEADER":
      return "Claim header total";
    case "DERIVED_FROM_LINES":
      return "Derived from service lines";
    case "UNAVAILABLE":
      return "Not supplied in source data";
    default:
      return source;
  }
}

export interface ResolvedCurrency {
  currency: string | null;
  source: "FINANCIAL" | "CONSISTENCY" | "UNAVAILABLE";
  label: string;
  reason: string | null;
}

/**
 * Resolve claim display currency safely without silently assuming USD:
 * 1. Use financial.currency if present and valid 3-letter ISO code.
 * 2. Otherwise use consistency.currencies_found only if currency_consistent is true
 *    and exactly one valid currency is present.
 * 3. Otherwise mark currency as unavailable.
 */
export function resolveAnalysisCurrency(
  record: Pick<ClaimAnalysisRecord, "financial" | "consistency">
): ResolvedCurrency {
  const finCurrency = normalizeIsoCurrency(record.financial?.currency);
  if (finCurrency) {
    return {
      currency: finCurrency,
      source: "FINANCIAL",
      label: finCurrency,
      reason: null,
    };
  }

  const consistency = record.consistency;
  if (consistency && consistency.currency_consistent === false) {
    return {
      currency: null,
      source: "UNAVAILABLE",
      label: "Unavailable (Inconsistent)",
      reason: "Currency consistency check failed across claim and service lines.",
    };
  }

  const validFound = Array.from(
    new Set(
      (consistency?.currencies_found ?? [])
        .map((c) => normalizeIsoCurrency(c))
        .filter((c): c is string => c !== null)
    )
  );

  if (consistency?.currency_consistent === true && validFound.length === 1) {
    return {
      currency: validFound[0],
      source: "CONSISTENCY",
      label: `${validFound[0]} (Consistent Line Currency)`,
      reason: null,
    };
  }

  if (validFound.length > 1) {
    return {
      currency: null,
      source: "UNAVAILABLE",
      label: "Unavailable (Multiple Currencies)",
      reason: `Multiple currencies found (${validFound.join(", ")}) without a unified claim currency.`,
    };
  }

  return {
    currency: null,
    source: "UNAVAILABLE",
    label: "Unavailable",
    reason: "No valid currency was supplied on the claim header or service lines.",
  };
}

export interface RemittanceAdjustmentDisplay {
  hasAdjustmentData: boolean;
  isActualZero: boolean;
  displayText: string;
  caption: string;
  numericAmount: number | null;
}

export interface RemittanceLifecycleStatus {
  match_status?: string | null;
  acceptance_status?: string | null;
}

export function getRemittanceLifecycleLabel(
  status: RemittanceLifecycleStatus
): string {
  if (status.acceptance_status === "ACCEPTED") return "Accepted";
  if (status.acceptance_status === "EXCLUDED") return "Excluded";
  if (status.match_status === "MATCHED") return "Matched · not accepted";
  if (status.match_status === "NEEDS_REVIEW") return "Needs review";
  if (status.match_status) return status.match_status.replaceAll("_", " ");
  return "Retained; not matched";
}

/**
 * Distinguish claim-associated adjustment records from missing adjustment data.
 */
export function getRemittanceAdjustmentDisplay(
  record: ClaimAnalysisRecord,
  currency: string | null
): RemittanceAdjustmentDisplay {
  const remittance =
    record.claim_record_adjustment_comparison ?? record.remittance;
  if (!remittance) {
    return {
      hasAdjustmentData: false,
      isActualZero: false,
      displayText: "Unavailable — No Remittance Data",
      caption: "Remittance reconciliation was not generated for this execution.",
      numericAmount: null,
    };
  }

  const hasBreakdown = remittance.carc_group_breakdown.length > 0;

  // Case A: no source adjustment entries exist for this reconciliation.
  if (remittance.total_adjustments === null || (!hasBreakdown && Number(remittance.total_adjustments) !== 0)) {
    return {
      hasAdjustmentData: false,
      isActualZero: false,
      displayText: "Unavailable — No Claim Adjustment Records",
      caption:
        "No claim-associated adjustment entries are available for this reconciliation. Accepted remittance CAS evidence, when available, is shown separately.",
      numericAmount: null,
    };
  }

  const numeric = Number(remittance.total_adjustments);
  const validNum = !Number.isNaN(numeric);
  const isActualZero = validNum && numeric === 0;

  return {
    hasAdjustmentData: true,
    isActualZero,
    displayText: formatMoney(remittance.total_adjustments, currency),
    caption: isActualZero
      ? currency
        ? `Actual ${formatMoney(0, currency)} across claim-associated adjustment records.`
        : "Actual zero across claim-associated adjustment records (currency unavailable)."
      : `Calculated from ${remittance.carc_group_breakdown.length} claim-record CARC adjustment group${remittance.carc_group_breakdown.length === 1 ? "" : "s"}.`,
    numericAmount: validNum ? numeric : null,
  };
}

export function getFinancialCompletenessGuidance(
  completeness: string | null | undefined,
  sourceType: SourceType
): {
  title: string;
  tone: BadgeTone;
  description: string;
} {
  switch (completeness) {
    case "COMPLETE":
      return {
        title: "Complete Financial Data",
        tone: "emerald",
        description:
          "Billed, allowed, and paid amounts are all available for financial analysis.",
      };
    case "UNBILLED":
      return {
        title: "Incomplete Financial Data — No Billed Charges",
        tone: "amber",
        description:
          sourceType === "STAGED"
            ? "No billed charges were supplied on service lines or header. Staged claims also await payer adjudication and payment data."
            : "Billed, allowed, and paid amounts were not supplied in the source claim record.",
      };
    case "MISSING_PAYMENT_DATA":
      return {
        title: "Incomplete Financial Data — Payment Info Unavailable",
        tone: "amber",
        description:
          sourceType === "STAGED"
            ? "Submitted billed charges are present; payer allowed and paid amounts are not included in initial staged claim submissions."
            : "Submitted billed charges are present, while payer allowed or paid amounts are unavailable in the source record.",
      };
    case "NO_LINES":
      return {
        title: "Incomplete Financial Data — No Service Lines",
        tone: "rose",
        description:
          "This claim has zero service lines, preventing financial calculation.",
      };
    case "PARTIAL_DATA":
    default:
      return {
        title: "Incomplete Financial Data",
        tone: "amber",
        description:
          sourceType === "STAGED"
            ? "Some financial fields are missing. Initial staged claims do not include payer adjudication or payment totals."
            : "Some financial fields are missing from the source claim record.",
      };
  }
}

export function getUnavailableAmountReason(
  field: "billed" | "allowed" | "paid" | "disallowed" | "disputed" | "payment_ratio",
  sourceType: SourceType,
  completeness: string | null | undefined
): string {
  switch (field) {
    case "billed":
      return completeness === "UNBILLED"
        ? "No billed charge entered on claim lines or header"
        : "Billed amount not supplied by source";
    case "allowed":
      return sourceType === "STAGED"
        ? "Awaiting Payer Adjudication (not provided at claim intake)"
        : "Allowed amount unavailable in source claim data";
    case "paid":
      return sourceType === "STAGED"
        ? "Awaiting Payment Data (not provided at claim intake)"
        : "Paid amount unavailable in source claim data";
    case "disallowed":
      return "Requires both billed and allowed amounts";
    case "disputed":
      return "Requires both billed and paid amounts";
    case "payment_ratio":
      return "Requires both billed and paid amounts";
  }
}

export interface PufBroaderScopeReference {
  benchmark_scope?: string;
  dataset_type?: string;
  publication_release?: string | null;
  service_years?: string[];
  total_puf_records?: number;
  valid_initial_paid_count?: number | null;
  initial_paid_median?: number | null;
  qpa_median?: number | null;
  prevailing_offer_median?: number | null;
  effective_sample_size?: number;
  reliability_status?: string;
  note?: string;
}

export interface AnomalyCohortClarity {
  isEvaluated: boolean;
  evaluationStatus: "EVALUATED" | "NOT_EVALUATED";
  decisionLabel: string;
  notEvaluatedReason: string | null;
  evaluationScope: string;
  lineAttributionStatus: string;
  methodologySummary: string | null;
  evaluatedLineCount: number;
  totalLineCount: number;
  lineResults: NonNullable<AnomalyDetectionResult["line_results"]>;
  anomalyLimitations: string[];
  benchmarkAvailabilityLabel: string;
  paymentAvailabilityLabel: string;
  internalCohortLabel: string;
  internalCohortDetail: string;
  internalPayerCohortSize: number;
  internalServiceCodeCohortSize: number;
  internalThreshold: number;
  internalComparisonUsed: boolean;
  externalBenchmarkSelection: string | null;
  actualBenchmarkSource: string;
  actualBenchmarkSourceLabel: string;
  fallbackReason: string | null;
  externalPufLabel: string;
  externalPufDetail: string;
  pufDatasetType: string | null;
  pufDatasetVersion: string | null;
  pufPublicationRelease: string | null;
  pufSourceFileNames: string[];
  pufServiceYears: string[];
  pufSamplingMethodology: string | null;
  pufTotalPopulationCount: number | null;
  pufIsTruncatedSample: boolean;
  pufReliabilityStatus: string | null;
  pufReliabilityCriteriaDocumented: boolean;
  pufIsLowSample: boolean;
  pufMinSampleSize: number | null;
  pufReliabilityExplanation: string | null;
  pufValidInitialPaidCount: number | null;
  pufSuppressedInitialPaidCount: number | null;
  pufInvalidInitialPaidCount: number | null;
  pufValidQpaCount: number | null;
  pufSuppressedQpaCount: number | null;
  pufInvalidQpaCount: number | null;
  pufValidPrevailingOfferCount: number | null;
  pufSuppressedPrevailingOfferCount: number | null;
  pufInvalidPrevailingOfferCount: number | null;
  pufValidQpaPctOfMedianCount: number | null;
  pufSuppressedQpaPctOfMedianCount: number | null;
  pufInvalidQpaPctOfMedianCount: number | null;
  pufValidPrevailingOfferPctOfQpaCount: number | null;
  pufSuppressedPrevailingOfferPctOfQpaCount: number | null;
  pufInvalidPrevailingOfferPctOfQpaCount: number | null;
  pufProviderFavoredCount: number | null;
  pufRequestedPlaceOfService: string | null;
  pufActualPosScope: string | null;
  pufMatchingRecordCount: number | null;
  pufAlternativeDatasetsAvailable: string[];
  pufLimitations: string[];
  pufFallbackApplied: boolean;
  pufFallbackReason: string | null;
  pufSelectionReason: string | null;
  pufSupportsDollarScoring: boolean;
  pufMetricUnit: string | null;
  pufBroaderScopeReference: PufBroaderScopeReference | null;
  pufInitialPaidMedian: number | null;
  pufQpaMedian: number | null;
  pufPrevailingOfferMedian: number | null;
  pufQpaPctOfMedian: number | null;
  pufPrevailingOfferPctOfQpa: number | null;
  pufProviderFavoredRate: number | null;
  isUsingExternalPuf: boolean;
  hasExternalPufContext: boolean;
  evaluatedMetrics: string[];
  unevaluatedMetrics: string[];
  missingPaidNotice: string | null;
}

function extractReportedSampleSize(
  warnings: string[],
  kind: "payer" | "service"
): number | null {
  for (const w of warnings) {
    const lower = w.toLowerCase();
    if (kind === "payer" && !lower.includes("payer cohort")) continue;
    if (kind === "service" && !lower.includes("service code cohort")) continue;
    const m = w.match(/sample size\s*\((\d+)\)/i);
    if (m) return Number(m[1]);
  }
  return null;
}

/**
 * Separate internal claim cohort availability, external CMS PUF sample size,
 * payment data availability, and evaluation state strictly from API fields.
 */
export function getAnomalyCohortClarity(
  anomaly: AnomalyDetectionResult
): AnomalyCohortClarity {
  const legacyPayerSample = extractReportedSampleSize(anomaly.warnings, "payer");
  const legacyServiceSample = extractReportedSampleSize(anomaly.warnings, "service");

  const puf = anomaly.puf_benchmark_comparison as Record<string, unknown> | null | undefined;

  const pufDatasetType =
    typeof puf?.dataset_type === "string" ? puf.dataset_type : null;
  const pufValidCount =
    typeof puf?.valid_initial_paid_count === "number"
      ? puf.valid_initial_paid_count
      : null;
  const pufSuppressedInitialPaidCount =
    typeof puf?.suppressed_initial_paid_count === "number"
      ? puf.suppressed_initial_paid_count
      : null;
  const pufInvalidInitialPaidCount =
    typeof puf?.invalid_or_unavailable_initial_paid_count === "number"
      ? puf.invalid_or_unavailable_initial_paid_count
      : null;
  const pufValidQpaCount =
    typeof puf?.valid_qpa_count === "number" ? puf.valid_qpa_count : null;
  const pufSuppressedQpaCount =
    typeof puf?.suppressed_qpa_count === "number" ? puf.suppressed_qpa_count : null;
  const pufInvalidQpaCount =
    typeof puf?.invalid_or_unavailable_qpa_count === "number"
      ? puf.invalid_or_unavailable_qpa_count
      : null;
  const pufValidPrevailingOfferCount =
    typeof puf?.valid_offers_count === "number"
      ? puf.valid_offers_count
      : typeof puf?.valid_prevailing_offer_count === "number"
      ? puf.valid_prevailing_offer_count
      : null;
  const pufSuppressedPrevailingOfferCount =
    typeof puf?.suppressed_offers_count === "number"
      ? puf.suppressed_offers_count
      : typeof puf?.suppressed_prevailing_offer_count === "number"
      ? puf.suppressed_prevailing_offer_count
      : null;
  const pufInvalidPrevailingOfferCount =
    typeof puf?.invalid_or_unavailable_offers_count === "number"
      ? puf.invalid_or_unavailable_offers_count
      : typeof puf?.invalid_or_unavailable_prevailing_offer_count === "number"
      ? puf.invalid_or_unavailable_prevailing_offer_count
      : null;
  const pufValidQpaPctOfMedianCount =
    typeof puf?.valid_qpa_pct_of_median_count === "number"
      ? puf.valid_qpa_pct_of_median_count
      : null;
  const pufSuppressedQpaPctOfMedianCount =
    typeof puf?.suppressed_qpa_pct_of_median_count === "number"
      ? puf.suppressed_qpa_pct_of_median_count
      : null;
  const pufInvalidQpaPctOfMedianCount =
    typeof puf?.invalid_or_unavailable_qpa_pct_of_median_count === "number"
      ? puf.invalid_or_unavailable_qpa_pct_of_median_count
      : null;
  const pufValidPrevailingOfferPctOfQpaCount =
    typeof puf?.valid_prevailing_offer_pct_of_qpa_count === "number"
      ? puf.valid_prevailing_offer_pct_of_qpa_count
      : null;
  const pufSuppressedPrevailingOfferPctOfQpaCount =
    typeof puf?.suppressed_prevailing_offer_pct_of_qpa_count === "number"
      ? puf.suppressed_prevailing_offer_pct_of_qpa_count
      : null;
  const pufInvalidPrevailingOfferPctOfQpaCount =
    typeof puf?.invalid_or_unavailable_prevailing_offer_pct_of_qpa_count ===
    "number"
      ? puf.invalid_or_unavailable_prevailing_offer_pct_of_qpa_count
      : null;
  const pufProviderFavoredCount =
    typeof puf?.provider_favored_count === "number"
      ? puf.provider_favored_count
      : null;
  const pufSampledCount =
    typeof puf?.total_puf_records_sampled === "number"
      ? puf.total_puf_records_sampled
      : null;
  const pufMatchingRecordCount =
    typeof puf?.matching_record_count === "number"
      ? puf.matching_record_count
      : typeof puf?.total_population_count === "number"
      ? puf.total_population_count
      : pufSampledCount;
  const pufTotalPopulationCount =
    typeof puf?.total_population_count === "number"
      ? puf.total_population_count
      : pufSampledCount;
  const pufSamplingMethodology =
    typeof puf?.sampling_methodology === "string"
      ? puf.sampling_methodology
      : null;
  const pufIsTruncatedSample = puf?.is_truncated_sample === true;
  const pufDatasetVersion =
    typeof puf?.dataset_version === "string" ? puf.dataset_version : null;
  const pufRequestedPlaceOfService =
    typeof puf?.requested_place_of_service === "string"
      ? puf.requested_place_of_service
      : null;
  const pufActualPosScope =
    typeof puf?.actual_pos_scope === "string"
      ? puf.actual_pos_scope
      : typeof puf?.place_of_service === "string"
      ? puf.place_of_service
      : null;
  const pufAlternativeDatasetsAvailable = Array.isArray(
    puf?.alternative_datasets_available
  )
    ? puf.alternative_datasets_available
        .map((x) => {
          if (typeof x === "string") return x;
          if (x && typeof x === "object") {
            const rec = x as Record<string, unknown>;
            if (typeof rec.dataset_type === "string") {
              const cnt =
                typeof rec.matching_record_count === "number"
                  ? ` (${rec.matching_record_count})`
                  : "";
              return `${rec.dataset_type}${cnt}`;
            }
          }
          return null;
        })
        .filter((x): x is string => x !== null)
    : [];
  const pufLimitations = Array.isArray(puf?.limitations)
    ? puf.limitations.filter((x): x is string => typeof x === "string")
    : [];

  let pufPublicationRelease =
    typeof puf?.publication_release === "string" ? puf.publication_release : null;
  if (
    !pufPublicationRelease &&
    typeof puf?.publication_reporting_year === "number" &&
    typeof puf?.publication_reporting_quarter === "number"
  ) {
    pufPublicationRelease = `${puf.publication_reporting_year} Q${puf.publication_reporting_quarter}`;
  }
  const pufSourceFileNames = Array.isArray(puf?.source_file_names)
    ? puf.source_file_names.filter((x): x is string => typeof x === "string")
    : [];
  const rawServiceYears = Array.isArray(puf?.service_years)
    ? puf.service_years
    : Array.isArray(puf?.reporting_periods)
    ? puf.reporting_periods
    : [];
  const pufServiceYears = rawServiceYears.filter(
    (x): x is string => typeof x === "string"
  );

  const pufInitialPaidMedian =
    typeof puf?.initial_paid_median === "number" ? puf.initial_paid_median : null;
  const pufQpaMedian =
    typeof puf?.qpa_median === "number" ? puf.qpa_median : null;
  const pufPrevailingOfferMedian =
    typeof puf?.prevailing_offer_median === "number"
      ? puf.prevailing_offer_median
      : null;
  const pufQpaPctOfMedian =
    typeof puf?.qpa_pct_of_median_median === "number"
      ? puf.qpa_pct_of_median_median
      : null;
  const pufPrevailingOfferPctOfQpa =
    typeof puf?.prevailing_offer_pct_of_qpa_median === "number"
      ? puf.prevailing_offer_pct_of_qpa_median
      : null;
  const pufProviderFavoredRate =
    typeof puf?.provider_favored_rate === "number"
      ? puf.provider_favored_rate
      : null;

  const pufMinSampleSize =
    typeof puf?.min_recommended_sample_size === "number"
      ? puf.min_recommended_sample_size
      : null;
  const pufReliabilityCriteriaDocumented =
    puf?.reliability_criteria_documented === true;
  const pufSupportsDollarScoring = puf?.supports_dollar_payment_scoring !== false;
  const pufMetricUnit =
    typeof puf?.metric_unit === "string" ? puf.metric_unit : null;
  const pufFallbackApplied = puf?.fallback_applied === true;
  const pufFallbackReason =
    typeof puf?.fallback_reason === "string" ? puf.fallback_reason : null;
  const pufSelectionReason =
    typeof puf?.selection_reason === "string" ? puf.selection_reason : null;
  const pufBroaderScopeReference =
    puf?.broader_scope_reference && typeof puf.broader_scope_reference === "object"
      ? (puf.broader_scope_reference as PufBroaderScopeReference)
      : null;

  const paidFeatureMissing =
    anomaly.payment_data_available === false ||
    (anomaly.features_evaluated &&
      Object.prototype.hasOwnProperty.call(anomaly.features_evaluated, "paid_amount") &&
      anomaly.features_evaluated.paid_amount === null);

  const isNotEvaluated =
    anomaly.evaluation_status === "NOT_EVALUATED" ||
    anomaly.anomaly_score === null ||
    anomaly.severity === "INSUFFICIENT_DATA" ||
    (paidFeatureMissing && anomaly.contributing_factors.length === 0);

  const evaluationStatus: "EVALUATED" | "NOT_EVALUATED" = isNotEvaluated
    ? "NOT_EVALUATED"
    : "EVALUATED";

  const decisionLabel =
    evaluationStatus === "NOT_EVALUATED"
      ? "Not Evaluated"
      : anomaly.anomaly_decision === "ANOMALY_DETECTED" || anomaly.is_anomaly
      ? "Anomaly Detected"
      : "No Anomaly Detected";

  const notEvaluatedReason =
    evaluationStatus === "NOT_EVALUATED"
      ? anomaly.not_evaluated_reason ??
        (paidFeatureMissing
          ? "Missing paid amount"
          : "Insufficient internal cohort and external CMS PUF benchmark data")
      : null;

  const paymentAvailabilityLabel = paidFeatureMissing
    ? "Unavailable (Missing Paid Amount)"
    : "Available";

  const internalAvailable =
    anomaly.internal_cohort_available ??
    (anomaly.detection_method === "ROBUST_MAD_PAYER" ||
      anomaly.detection_method === "ROBUST_MAD_SERVICE_CODE" ||
      anomaly.detection_method === "ISOLATION_FOREST");
  const threshold = anomaly.internal_cohort_min_threshold ?? 15;
  const internalPayerCohortSize =
    anomaly.internal_payer_cohort_size ??
    legacyPayerSample ??
    (anomaly.detection_method === "ROBUST_MAD_PAYER" ? anomaly.cohort_size : 0);
  const internalServiceCodeCohortSize =
    anomaly.internal_service_code_cohort_size ??
    legacyServiceSample ??
    (anomaly.detection_method === "ROBUST_MAD_SERVICE_CODE" ? anomaly.cohort_size : 0);
  const internalSize =
    anomaly.internal_cohort_size ??
    (internalAvailable
      ? anomaly.cohort_size
      : internalServiceCodeCohortSize || internalPayerCohortSize || 0);
  const internalComparisonUsed =
    anomaly.internal_comparison_used ??
    (internalAvailable && evaluationStatus === "EVALUATED");

  const actualBenchmarkSource =
    anomaly.actual_benchmark_source ??
    (evaluationStatus !== "EVALUATED"
      ? "NONE"
      : anomaly.detection_method === "ROBUST_MAD_PAYER"
      ? "INTERNAL_PAYER_COHORT"
      : anomaly.detection_method === "ROBUST_MAD_SERVICE_CODE"
      ? "INTERNAL_SERVICE_CODE_COHORT"
      : anomaly.detection_method === "CMS_PUF_BENCHMARK"
      ? "EXTERNAL_CMS_PUF"
      : "NONE");
  const actualBenchmarkSourceLabel =
    STATUS_META[actualBenchmarkSource]?.label ?? actualBenchmarkSource;

  const externalBenchmarkSelection =
    anomaly.external_benchmark_selection ??
    (pufDatasetType
      ? `${pufDatasetType} (POS: ${pufActualPosScope ?? "ALL"})`
      : null);
  const fallbackReason = anomaly.fallback_reason ?? null;

  const externalAvailable =
    anomaly.external_benchmark_available ??
    ((anomaly.detection_method === "CMS_PUF_BENCHMARK" || Boolean(puf)) &&
      (pufMatchingRecordCount !== null || pufSampledCount !== null));
  const externalCount =
    anomaly.external_benchmark_sample_count ?? pufValidCount;

  const pufReliabilityStatus = externalAvailable
    ? typeof puf?.reliability_status === "string"
      ? puf.reliability_status
      : "UNCLASSIFIED"
    : null;
  const pufIsLowSample =
    typeof puf?.is_low_sample === "boolean"
      ? puf.is_low_sample
      : pufReliabilityStatus === "LOW_SAMPLE";
  const pufReliabilityExplanation =
    typeof puf?.reliability_explanation === "string"
      ? puf.reliability_explanation
      : externalAvailable
    ? pufSupportsDollarScoring
      ? `${pufValidCount === null ? "Initial Paid observation count was not supplied" : `${pufValidCount} valid Initial Paid observations were reported`} among ${pufMatchingRecordCount ?? pufSampledCount ?? "an unspecified number of"} matching CMS PUF records. No formal external sample sufficiency cutoff is defined.`
      : "This CMS Federal IDR PUF dataset reports QPA-relative ratios and determination outcomes, not dollar payment amounts. Metric-specific observation counts are shown below; no formal external sample sufficiency cutoff is defined."
    : null;

  const benchmarkAvailabilityLabel = internalAvailable
    ? "Internal Comparison Available"
    : externalAvailable
    ? actualBenchmarkSource === "EXTERNAL_CMS_PUF"
    ? "CMS Federal IDR PUF Selected"
    : "CMS Federal IDR PUF Retrieved — Not Selected"
    : "Unavailable";

  const evaluatedMetrics = anomaly.evaluated_metrics ?? [];
  const unevaluatedMetrics = anomaly.unevaluated_metrics ?? [];

  const lineResults = anomaly.line_results ?? [];
  const totalLineCount = anomaly.total_line_count ?? lineResults.length;
  const evaluatedLineCount =
    anomaly.evaluated_line_count ??
    lineResults.filter((lr) => lr.evaluation_status === "EVALUATED").length;
  const evaluationScope =
    anomaly.evaluation_scope ??
    (evaluationStatus === "NOT_EVALUATED" ? "NOT_EVALUATED" : "SINGLE_LINE");
  const lineAttributionStatus =
    anomaly.line_attribution_status ??
    (paidFeatureMissing ? "NO_PAYMENT_DATA" : "SINGLE_LINE_ATTRIBUTED");
  const rawMethodology = anomaly.methodology_summary ?? null;
  const methodologySummary =
    evaluationStatus === "NOT_EVALUATED" &&
    paidFeatureMissing &&
    rawMethodology &&
    rawMethodology.toLowerCase().includes("evaluated directly")
      ? "Single-line benchmark lookup completed. Payment anomaly evaluation was skipped because the paid amount is unavailable."
      : rawMethodology;
  const anomalyLimitations = anomaly.limitations ?? [];

  const hasExternalPufContext =
    anomaly.detection_method === "CMS_PUF_BENCHMARK" || Boolean(puf);

  if (hasExternalPufContext) {
    const internalCountText = internalAvailable
      ? `${internalSize} claims${internalComparisonUsed ? " (used)" : " available"}`
      : `${internalSize} claims (below internal minimum of ${threshold})`;
    const internalDetail = internalAvailable
      ? `Internal payer cohort: ${internalPayerCohortSize} claims; procedure cohort: ${internalServiceCodeCohortSize} claims. ${
          internalComparisonUsed
            ? "An internal cohort contributed to this evaluation."
            : "No internal cohort was selected for this evaluation."
        }`
      : `Internal payer cohort (${internalPayerCohortSize}) and procedure cohort (${internalServiceCodeCohortSize}) were below the ${threshold}-claim internal comparison minimum.`;
    const lowTag =
      pufReliabilityStatus === "LOW_SAMPLE" ? " — Low Sample Reliability" : "";
    const matchingText =
      pufMatchingRecordCount !== null &&
      externalCount !== null &&
      pufMatchingRecordCount !== externalCount
        ? ` (of ${pufMatchingRecordCount.toLocaleString()} matching records)`
        : "";
    const externalLabelText = !externalAvailable
      ? "CMS Federal IDR PUF lookup unavailable"
      : pufSupportsDollarScoring
      ? externalCount === null
        ? `Initial Paid observation count unavailable${matchingText}${lowTag}`
        : `${externalCount.toLocaleString()} valid Initial Paid observation(s)${matchingText}${lowTag}`
      : `${(pufMatchingRecordCount ?? pufSampledCount ?? 0).toLocaleString()} CMS PUF reference disclosure(s); dollar payment metrics are not published`;
    const externalDetail =
      actualBenchmarkSource === "EXTERNAL_CMS_PUF" &&
      pufSupportsDollarScoring &&
      externalAvailable
        ? externalCount === null
          ? "CMS Federal IDR PUF was selected as the external reference, but the metric-specific Initial Paid sample count is unavailable."
          : `${externalCount.toLocaleString()} valid Initial Paid observations (out of ${(pufMatchingRecordCount ?? externalCount).toLocaleString()} matching PUF records) were selected and applied as an external NSA Federal IDR reference. Per-metric counts vary independently for Initial Paid, QPA, and Prevailing Offer.`
        : actualBenchmarkSource === "EXTERNAL_CMS_PUF" && !externalAvailable
        ? "CMS Federal IDR PUF reference data is unavailable for this comparison."
        : actualBenchmarkSource === "EXTERNAL_CMS_PUF"
        ? "This CMS Federal IDR PUF dataset does not publish dollar Initial Paid values and was not applied to dollar payment scoring."
        : paidFeatureMissing
        ? pufSupportsDollarScoring
          ? `External CMS PUF reference data was retrieved for informational context (${externalCount === null ? "Initial Paid count unavailable" : `${externalCount.toLocaleString()} valid Initial Paid observations`} out of ${pufMatchingRecordCount ?? "an unspecified number of"} matching records). No scoring benchmark was applied because payment evaluation could not be performed.`
          : "External CMS PUF ratio and determination data was retrieved for context. Dollar payment evaluation was not performed because payment evidence is unavailable."
        : pufSupportsDollarScoring
        ? `${pufMatchingRecordCount ?? pufSampledCount ?? 0} CMS PUF records retrieved for informational context; not used for dollar payment deviation scoring.`
        : "CMS Federal IDR PUF ratio and determination records were retrieved for reference; they do not contain dollar payment values.";
    const effectiveFallbackReason =
      actualBenchmarkSource === "NONE" && paidFeatureMissing
        ? "Internal payer-specific and procedure-specific cohorts were below the minimum comparison threshold. External CMS PUF reference data was retrieved for informational context. No scoring benchmark was applied because payment evaluation could not be performed."
        : fallbackReason;
    const effectiveSelectionReason =
      actualBenchmarkSource !== "EXTERNAL_CMS_PUF" &&
      pufSelectionReason &&
      pufSelectionReason.toLowerCase().includes("primary dollar benchmark")
        ? `Retrieved ${pufDatasetType ?? "QPA_OFFERS"} dataset covering Initial Payment, QPA, and Prevailing Offer reference context (not applied as a scoring benchmark).`
        : pufSelectionReason;

    return {
      isEvaluated: evaluationStatus === "EVALUATED",
      evaluationStatus,
      decisionLabel,
      notEvaluatedReason,
      evaluationScope,
      lineAttributionStatus,
      methodologySummary,
      evaluatedLineCount,
      totalLineCount,
      lineResults,
      anomalyLimitations,
      benchmarkAvailabilityLabel,
      paymentAvailabilityLabel,
      internalCohortLabel: internalCountText,
      internalCohortDetail: internalDetail,
      internalPayerCohortSize,
      internalServiceCodeCohortSize,
      internalThreshold: threshold,
      internalComparisonUsed,
      externalBenchmarkSelection,
      actualBenchmarkSource,
      actualBenchmarkSourceLabel,
      fallbackReason: effectiveFallbackReason,
      externalPufLabel: externalLabelText,
      externalPufDetail: externalDetail,
      pufDatasetType,
      pufDatasetVersion,
      pufPublicationRelease,
      pufSourceFileNames,
      pufServiceYears,
      pufSamplingMethodology,
      pufTotalPopulationCount,
      pufIsTruncatedSample,
      pufReliabilityStatus,
      pufReliabilityCriteriaDocumented,
      pufIsLowSample,
      pufMinSampleSize,
      pufReliabilityExplanation,
      pufValidInitialPaidCount: pufValidCount,
      pufSuppressedInitialPaidCount,
      pufInvalidInitialPaidCount,
      pufValidQpaCount,
      pufSuppressedQpaCount,
      pufInvalidQpaCount,
      pufValidPrevailingOfferCount,
      pufSuppressedPrevailingOfferCount,
      pufInvalidPrevailingOfferCount,
      pufValidQpaPctOfMedianCount,
      pufSuppressedQpaPctOfMedianCount,
      pufInvalidQpaPctOfMedianCount,
      pufValidPrevailingOfferPctOfQpaCount,
      pufSuppressedPrevailingOfferPctOfQpaCount,
      pufInvalidPrevailingOfferPctOfQpaCount,
      pufProviderFavoredCount,
      pufRequestedPlaceOfService,
      pufActualPosScope,
      pufMatchingRecordCount,
      pufAlternativeDatasetsAvailable,
      pufLimitations,
      pufFallbackApplied,
      pufFallbackReason,
      pufSelectionReason: effectiveSelectionReason,
      pufSupportsDollarScoring,
      pufMetricUnit,
      pufBroaderScopeReference,
      pufInitialPaidMedian,
      pufQpaMedian,
      pufPrevailingOfferMedian,
      pufQpaPctOfMedian,
      pufPrevailingOfferPctOfQpa,
      pufProviderFavoredRate,
      isUsingExternalPuf: true,
      hasExternalPufContext: true,
      evaluatedMetrics,
      unevaluatedMetrics,
      missingPaidNotice: paidFeatureMissing
        ? "Paid amount is unavailable on this claim, so payment deviation was not evaluated and anomaly score is unavailable."
        : null,
    };
  }

  if (internalAvailable) {
    return {
      isEvaluated: evaluationStatus === "EVALUATED",
      evaluationStatus,
      decisionLabel,
      notEvaluatedReason,
      evaluationScope,
      lineAttributionStatus,
      methodologySummary,
      evaluatedLineCount,
      totalLineCount,
      lineResults,
      anomalyLimitations,
      benchmarkAvailabilityLabel,
      paymentAvailabilityLabel,
      internalCohortLabel: `Available — ${internalSize} claims`,
      internalCohortDetail:
        internalPayerCohortSize > 0 && internalPayerCohortSize < threshold
          ? `Payer cohort (${internalPayerCohortSize} < ${threshold}) fell back to procedure cohort (${internalServiceCodeCohortSize} claims >= ${threshold} internal minimum).`
          : `Evaluated directly against internal comparison cohort (${internalSize} claims >= ${threshold} internal minimum).`,
      internalPayerCohortSize,
      internalServiceCodeCohortSize,
      internalThreshold: threshold,
      internalComparisonUsed,
      externalBenchmarkSelection,
      actualBenchmarkSource,
      actualBenchmarkSourceLabel,
      fallbackReason,
      externalPufLabel: "Not Used",
      externalPufDetail: `Internal comparison cohort met the ${threshold}-claim minimum threshold; external CMS PUF fallback was not needed.`,
      pufDatasetType: null,
      pufDatasetVersion: null,
      pufPublicationRelease: null,
      pufSourceFileNames: [],
      pufServiceYears: [],
      pufSamplingMethodology: null,
      pufTotalPopulationCount: null,
      pufIsTruncatedSample: false,
      pufReliabilityStatus: null,
      pufReliabilityCriteriaDocumented: false,
      pufIsLowSample: false,
      pufMinSampleSize: null,
      pufReliabilityExplanation: null,
      pufValidInitialPaidCount: null,
      pufSuppressedInitialPaidCount: null,
      pufInvalidInitialPaidCount: null,
      pufValidQpaCount: null,
      pufSuppressedQpaCount: null,
      pufInvalidQpaCount: null,
      pufValidPrevailingOfferCount: null,
      pufSuppressedPrevailingOfferCount: null,
      pufInvalidPrevailingOfferCount: null,
      pufValidQpaPctOfMedianCount: null,
      pufSuppressedQpaPctOfMedianCount: null,
      pufInvalidQpaPctOfMedianCount: null,
      pufValidPrevailingOfferPctOfQpaCount: null,
      pufSuppressedPrevailingOfferPctOfQpaCount: null,
      pufInvalidPrevailingOfferPctOfQpaCount: null,
      pufProviderFavoredCount: null,
      pufRequestedPlaceOfService: null,
      pufActualPosScope: null,
      pufMatchingRecordCount: null,
      pufAlternativeDatasetsAvailable: [],
      pufLimitations: [],
      pufFallbackApplied: false,
      pufFallbackReason: null,
      pufSelectionReason: null,
      pufSupportsDollarScoring: true,
      pufMetricUnit: null,
      pufBroaderScopeReference: null,
      pufInitialPaidMedian: null,
      pufQpaMedian: null,
      pufPrevailingOfferMedian: null,
      pufQpaPctOfMedian: null,
      pufPrevailingOfferPctOfQpa: null,
      pufProviderFavoredRate: null,
      isUsingExternalPuf: false,
      hasExternalPufContext: false,
      evaluatedMetrics,
      unevaluatedMetrics,
      missingPaidNotice: paidFeatureMissing
        ? "Paid amount is unavailable on this claim, preventing payment anomaly evaluation."
        : null,
    };
  }

  return {
    isEvaluated: false,
    evaluationStatus: "NOT_EVALUATED",
    decisionLabel: "Not Evaluated",
    notEvaluatedReason:
      notEvaluatedReason ??
      "Insufficient internal cohort and external CMS PUF benchmark data",
    evaluationScope,
    lineAttributionStatus,
    methodologySummary,
    evaluatedLineCount,
    totalLineCount,
    lineResults,
    anomalyLimitations,
    benchmarkAvailabilityLabel: "Unavailable",
    paymentAvailabilityLabel,
    internalCohortLabel: `${internalSize} claims (< ${threshold} internal minimum)`,
    internalCohortDetail: `Internal peer comparison cohorts (payer: ${internalPayerCohortSize}, procedure: ${internalServiceCodeCohortSize}) did not reach the ${threshold}-claim internal minimum.`,
    internalPayerCohortSize,
    internalServiceCodeCohortSize,
    internalThreshold: threshold,
    internalComparisonUsed: false,
    externalBenchmarkSelection,
    actualBenchmarkSource: "NONE",
    actualBenchmarkSourceLabel: STATUS_META.NONE.label,
    fallbackReason,
    externalPufLabel: "Unavailable (0 records)",
    externalPufDetail:
      "No usable CMS PUF external reference records were available for this procedure code.",
    pufDatasetType: null,
    pufDatasetVersion: null,
    pufPublicationRelease: null,
    pufSourceFileNames: [],
    pufServiceYears: [],
    pufSamplingMethodology: null,
    pufTotalPopulationCount: null,
    pufIsTruncatedSample: false,
    pufReliabilityStatus: null,
    pufReliabilityCriteriaDocumented: false,
    pufIsLowSample: false,
    pufMinSampleSize: null,
    pufReliabilityExplanation: null,
    pufValidInitialPaidCount: null,
    pufSuppressedInitialPaidCount: null,
    pufInvalidInitialPaidCount: null,
    pufValidQpaCount: null,
    pufSuppressedQpaCount: null,
    pufInvalidQpaCount: null,
    pufValidPrevailingOfferCount: null,
    pufSuppressedPrevailingOfferCount: null,
    pufInvalidPrevailingOfferCount: null,
    pufValidQpaPctOfMedianCount: null,
    pufSuppressedQpaPctOfMedianCount: null,
    pufInvalidQpaPctOfMedianCount: null,
    pufValidPrevailingOfferPctOfQpaCount: null,
    pufSuppressedPrevailingOfferPctOfQpaCount: null,
    pufInvalidPrevailingOfferPctOfQpaCount: null,
    pufProviderFavoredCount: null,
    pufRequestedPlaceOfService: null,
    pufActualPosScope: null,
    pufMatchingRecordCount: null,
    pufAlternativeDatasetsAvailable: [],
    pufLimitations: [],
    pufFallbackApplied: false,
    pufFallbackReason: null,
    pufSelectionReason: null,
    pufSupportsDollarScoring: true,
    pufMetricUnit: null,
    pufBroaderScopeReference: null,
    pufInitialPaidMedian: null,
    pufQpaMedian: null,
    pufPrevailingOfferMedian: null,
    pufQpaPctOfMedian: null,
    pufPrevailingOfferPctOfQpa: null,
    pufProviderFavoredRate: null,
    isUsingExternalPuf: false,
    hasExternalPufContext: false,
    evaluatedMetrics,
    unevaluatedMetrics,
    missingPaidNotice: paidFeatureMissing
      ? "Paid amount is unavailable on this claim, preventing payment anomaly evaluation."
      : null,
  };
}

export type WarningGroupKey =
  | "FINANCIAL_COMPLETENESS"
  | "CLAIM_RECORD_ADJUSTMENT_COMPARISON"
  | "REMITTANCE_RECONCILIATION"
  | "SEGMENTATION_LIMITATIONS"
  | "ANOMALY_LIMITATIONS";

export interface OrganizedWarningItem {
  rawMessage: string;
  businessSummary: string;
  badgeLabel: string;
  tone: BadgeTone;
  identity?: string;
  evidenceSource?: string;
  affectedMetric?: string | null;
  financialImpact?: string | null;
  recommendedAction?: string;
}

function stableWarningSlug(message: string): string {
  return message
    .trim()
    .toLowerCase()
    .replace(/\b[0-9a-f]{8,}\b/g, "{id}")
    .replace(/\$?\d+(?:[,.]\d+)*/g, "{n}")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 96) || "notice";
}

function warningCodeSlug(code: string): string {
  const separator = code.indexOf(":");
  return separator >= 0 ? code.slice(separator + 1) : code;
}

function legacyWarningIdentity(message: string, groupKey: WarningGroupKey): string | null {
  let text = message.trim();
  let lineNumber: number | null = null;
  let lineTag: string | null = null;
  const lineMatch = text.match(/^([A-Z][A-Z0-9_]+):\s*Line\s+(\d+)\s*:\s*/i);
  const plainLineMatch = lineMatch ? null : text.match(/^Line\s+(\d+)\s*:\s*/i);
  if (lineMatch) {
    lineTag = lineMatch[1].toUpperCase();
    lineNumber = Number(lineMatch[2]);
    text = text.slice(lineMatch[0].length);
  } else if (plainLineMatch) {
    lineNumber = Number(plainLineMatch[1]);
    text = text.slice(plainLineMatch[0].length);
  } else {
    text = text.replace(/^Claim-level:\s*/i, "");
  }

  const tagMatch = text.match(/^([A-Z][A-Z0-9_]+):/i);
  const lower = text.toLowerCase();
  let warningType = lineTag ?? tagMatch?.[1]?.toUpperCase();
  if (!warningType) {
    if (lower.includes("paid amount") && lower.includes("exceeds billed amount") && lower.includes("net exposure is zero")) {
      warningType = "OVERPAYMENT";
    } else if (lower.includes("allowed amount") && lower.includes("exceeds billed amount")) {
      warningType = "NEGATIVE_DISALLOWED";
    } else if (lower.includes("cannot calculate payment ratio on zero billed amount")) {
      warningType = "PAYMENT_RATIO_ZERO_BILLED";
    } else if (lower.includes("cannot calculate payment ratio on zero allowed amount")) {
      warningType = "PAYMENT_RATIO_ZERO_ALLOWED";
    } else if (lower.includes("claim-record comparison residual")) {
      warningType = "CLAIM_RECORD_COMPARISON_RESIDUAL";
    }
  }
  if (!warningType) return null;

  const category = ({
    FINANCIAL_COMPLETENESS: "FINANCIAL_DATA_COMPLETENESS",
    CLAIM_RECORD_ADJUSTMENT_COMPARISON: "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
    REMITTANCE_RECONCILIATION: "REMITTANCE_RECONCILIATION",
    SEGMENTATION_LIMITATIONS: "SEGMENTATION_LIMITATIONS",
    ANOMALY_LIMITATIONS: "ANOMALY_DETECTION_LIMITATIONS",
  } as const)[groupKey];
  const scope = lineNumber === null ? "CLAIM" : "SERVICE_LINE";
  return `${category}:${warningType}:${scope}:${lineNumber ?? ""}`;
}

function legacyAnomalyWarningKind(message: string): string | null {
  const normalized = message.trim().toLowerCase();
  if (/^payer cohort sample size\b/.test(normalized)) return "payer-cohort-sample";
  if (/^service code cohort sample size\b/.test(normalized)) return "service-cohort-sample";
  if (/^payment deviation not evaluated\b/.test(normalized)) return "payment-not-evaluated";
  return null;
}

export interface OrganizedWarningGroup {
  key: WarningGroupKey;
  code: "A" | "B" | "C" | "D" | "E";
  title: string;
  subtitle: string;
  items: OrganizedWarningItem[];
}

function summarizeWarningForBusiness(raw: string): OrganizedWarningItem & {
  groupKey: WarningGroupKey;
} {
  const lower = raw.toLowerCase();

  // Claim-record adjustments are their own evidence source, even in legacy text.
  if (lower.includes("claim-record") || lower.includes("claim record")) {
    return {
      groupKey: "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
      rawMessage: raw,
      businessSummary: raw,
      badgeLabel: "Claim-record Adjustment Data",
      tone: "amber",
    };
  }
  if (
    lower.includes("claim adjustment reconciliation") ||
    lower.includes("remittance reconciliation was unavailable") ||
    lower.includes("claim-associated adjustment")
  ) {
    return {
      groupKey: "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
      rawMessage: raw,
      businessSummary: raw,
      badgeLabel: "Claim-record Adjustment Data",
      tone: "amber",
    };
  }

  // Only explicit accepted-remittance/CAS evidence belongs in this group.
  if (
    lower.includes("accepted remittance") ||
    lower.includes("remittance cas") ||
    lower.includes("cas discrepancy") ||
    lower.includes("cas reconciliation")
  ) {
    let businessSummary = raw;
    if (lower.includes("paid amount is missing")) {
      businessSummary = raw;
    } else if (lower.includes("cannot reconcile remittance")) {
      businessSummary =
        "Remittance reconciliation could not run because required claim billed or paid totals are missing.";
    } else if (lower.includes("no remittance") || lower.includes("missing adjustments")) {
      businessSummary =
        "No payer remittance adjustment breakdown (CARC/RARC) was available to reconcile net payment reduction.";
    }
    return {
      groupKey: "REMITTANCE_RECONCILIATION",
      rawMessage: raw,
      businessSummary,
      badgeLabel: "Remittance Data",
      tone: "amber",
    };
  }

  // Group C: Segmentation Limitations
  if (
    lower.includes("place of service") ||
    lower.includes("segmentation") ||
    lower.includes("pos ")
  ) {
    return {
      groupKey: "SEGMENTATION_LIMITATIONS",
      rawMessage: raw,
      businessSummary: raw,
      badgeLabel: "Segmentation Scope",
      tone: "sky",
    };
  }

  // Group D: Anomaly Detection Limitations
  if (
    lower.includes("cohort") ||
    lower.includes("puf") ||
    lower.includes("anomaly") ||
    lower.includes("payment deviation") ||
    lower.includes("statistical reliability") ||
    lower.includes("could not be assessed")
  ) {
    let businessSummary = raw;
    if (lower.includes("payer cohort sample size")) {
      businessSummary =
        "Insufficient payer-specific historical claims (< 15 minimum) in internal comparison data; fell back to broader benchmark.";
    } else if (lower.includes("service code cohort sample size")) {
      businessSummary =
        "Insufficient internal service-code claims (< 15 minimum); checked external CMS Federal IDR PUF reference where available.";
    } else if (lower.includes("no empirical cms puf")) {
      businessSummary =
        "No external CMS Federal IDR PUF reference data was found for this service code.";
    } else if (lower.includes("payment deviation not evaluated")) {
      businessSummary =
        "Anomaly evaluation skipped because paid amount is missing; no anomaly score was computed.";
    } else if (lower.includes("could not be assessed")) {
      businessSummary =
        "Anomaly detection could not be evaluated due to missing internal cohorts and external CMS PUF reference data.";
    }
    return {
      groupKey: "ANOMALY_LIMITATIONS",
      rawMessage: raw,
      businessSummary,
      badgeLabel: "Anomaly Scope",
      tone: "indigo",
    };
  }

  // Group A: Financial Data Completeness (header/line missing values, discrepancies, currency)
  let businessSummary = raw;
  let badgeLabel = "Missing Value";
  let tone: BadgeTone = "amber";

  if (lower.includes("header billed_amount is missing")) {
    businessSummary =
      "Claim header billed amount was not supplied, so header-to-service-line billed reconciliation could not run.";
  } else if (lower.includes("header allowed_amount is missing")) {
    businessSummary =
      "Claim header allowed amount is missing, preventing header-to-line allowed reconciliation.";
  } else if (lower.includes("header paid_amount is missing")) {
    businessSummary =
      "Claim header paid amount is missing, preventing header-to-line paid reconciliation.";
  } else if (
    lower.includes("discrepancy") ||
    lower.includes("mismatch") ||
    lower.includes("variance")
  ) {
    badgeLabel = "Totals Variance";
    tone = "rose";
  }

  return {
    groupKey: "FINANCIAL_COMPLETENESS",
    rawMessage: raw,
    businessSummary,
    badgeLabel,
    tone,
  };
}

function buildStructuredAnomalyWarnings(
  anomaly: AnomalyDetectionResult
): OrganizedWarningItem[] {
  const clarity = getAnomalyCohortClarity(anomaly);
  const items: OrganizedWarningItem[] = [];

  if (!clarity.internalComparisonUsed) {
    items.push({
      rawMessage: `STRUCTURED:internal_cohorts:${clarity.internalPayerCohortSize}/${clarity.internalServiceCodeCohortSize}`,
      businessSummary: `Internal payer-specific (${clarity.internalPayerCohortSize} claims) and procedure-specific (${clarity.internalServiceCodeCohortSize} claims) cohorts were below the ${clarity.internalThreshold}-claim minimum comparison threshold.`,
      badgeLabel: "Internal Cohorts",
      tone: "indigo",
    });
  } else if (
    anomaly.detection_method === "ROBUST_MAD_SERVICE_CODE" &&
    clarity.internalPayerCohortSize < clarity.internalThreshold
  ) {
    items.push({
      rawMessage: `STRUCTURED:internal_fallback:${clarity.internalPayerCohortSize}->${clarity.internalServiceCodeCohortSize}`,
      businessSummary: `Internal payer cohort (${clarity.internalPayerCohortSize} claims) was below the ${clarity.internalThreshold}-claim minimum; fell back to internal procedure cohort (${clarity.internalServiceCodeCohortSize} claims).`,
      badgeLabel: "Internal Fallback",
      tone: "indigo",
    });
  }

  if (clarity.hasExternalPufContext) {
    if (clarity.actualBenchmarkSource === "EXTERNAL_CMS_PUF") {
      items.push({
        rawMessage: "STRUCTURED:external_puf:selected",
        businessSummary: `External CMS PUF reference (${clarity.externalPufLabel}) was selected and applied for payment anomaly scoring.`,
        badgeLabel: "External Benchmark Applied",
        tone: "sky",
      });
    } else if (anomaly.payment_data_available === false) {
      items.push({
        rawMessage: "STRUCTURED:external_puf:informational_no_paid",
        businessSummary: `External CMS PUF reference data was retrieved for informational context (${clarity.externalPufLabel}). No scoring benchmark was applied because payment evaluation could not be performed.`,
        badgeLabel: "Informational Reference",
        tone: "sky",
      });
    } else {
      items.push({
        rawMessage: "STRUCTURED:external_puf:non_scoring",
        businessSummary: `External CMS PUF dataset (${clarity.pufDatasetType ?? "PUF"}) matched for context but could not be applied as a dollar scoring benchmark.`,
        badgeLabel: "Informational Reference",
        tone: "amber",
      });
    }
  } else if (!clarity.internalComparisonUsed) {
    items.push({
      rawMessage: "STRUCTURED:external_puf:unavailable",
      businessSummary:
        "No usable empirical CMS PUF external reference matched this procedure code.",
      badgeLabel: "No External Reference",
      tone: "amber",
    });
  }

  if (!clarity.isEvaluated) {
    items.push({
      rawMessage: `STRUCTURED:anomaly_not_evaluated:${clarity.notEvaluatedReason ?? "missing_inputs"}`,
      businessSummary: `Payment anomaly evaluation was skipped (${clarity.notEvaluatedReason ?? "insufficient inputs"}); anomaly score remains unavailable (null).`,
      badgeLabel: "Not Evaluated",
      tone: "amber",
    });
  }

  return items;
}

/**
 * Group and deduplicate raw A02 pipeline warnings plus segmentation limitations into
 * four business sections:
 * A. Financial Data Completeness
 * B. Remittance Reconciliation
 * C. Segmentation Limitations
 * D. Anomaly Detection Limitations
 */
export function organizeAnalysisWarnings(
  warnings: string[],
  segmentationLimitations: string[] = [],
  anomaly: AnomalyDetectionResult | null = null,
  remittance: RemittanceReconciliationResult | null = null,
  structuredWarnings: AnalysisWarning[] = []
): OrganizedWarningGroup[] {
  const seen = new Set<string>();
  const buckets: Record<WarningGroupKey, OrganizedWarningItem[]> = {
    FINANCIAL_COMPLETENESS: [],
    CLAIM_RECORD_ADJUSTMENT_COMPARISON: [],
    REMITTANCE_RECONCILIATION: [],
    SEGMENTATION_LIMITATIONS: [],
    ANOMALY_LIMITATIONS: [],
  };

  const typedCategoryMap: Record<AnalysisWarning["category"], WarningGroupKey> = {
    FINANCIAL_DATA_COMPLETENESS: "FINANCIAL_COMPLETENESS",
    CLAIM_RECORD_ADJUSTMENT_COMPARISON: "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
    REMITTANCE_RECONCILIATION: "REMITTANCE_RECONCILIATION",
    SEGMENTATION_LIMITATIONS: "SEGMENTATION_LIMITATIONS",
    ANOMALY_DETECTION_LIMITATIONS: "ANOMALY_LIMITATIONS",
  };
  const typedSeen = new Set<string>();
  const typedLegacyIdentities = new Set<string>();
  for (const warning of structuredWarnings) {
    const groupKey = typedCategoryMap[warning.category];
    const compatibilityIdentity = legacyWarningIdentity(warning.explanation, groupKey);
    const codeType = warningCodeSlug(warning.code);
    const identity = `${warning.category}:${codeType}:${warning.evidence_source}:${warning.evidence_identity ?? compatibilityIdentity ?? `${warning.scope ?? "UNKNOWN"}:${warning.line_number ?? ""}`}`;
    if (typedSeen.has(identity)) continue;
    typedSeen.add(identity);
    for (const key of warning.legacy_identity_keys ?? []) typedLegacyIdentities.add(key);
    typedLegacyIdentities.add(
      `${warning.category}:${codeType}:${warning.scope ?? "UNKNOWN"}:${warning.line_number ?? ""}`
    );
    // Exact-text aliases only bridge historical typed/legacy serialization;
    // primary identity remains code + evidence source + scope + line.
    typedLegacyIdentities.add(`EXACT:${warning.explanation.trim()}`);
    buckets[typedCategoryMap[warning.category]].push({
      identity,
      rawMessage: warning.code,
      businessSummary: warning.explanation,
      badgeLabel: warning.severity,
      tone: warning.severity === "ERROR" ? "rose" : warning.severity === "INFO" ? "sky" : "amber",
      evidenceSource: warning.evidence_source,
      affectedMetric: warning.affected_metric,
      financialImpact: warning.financial_impact,
      recommendedAction: warning.recommended_action,
    });
  }

  if (!structuredWarnings.length && anomaly) {
    for (const item of buildStructuredAnomalyWarnings(anomaly)) {
      item.identity = `frontend-anomaly:${stableWarningSlug(item.rawMessage)}`;
      buckets.ANOMALY_LIMITATIONS.push(item);
    }
  }

  if (!structuredWarnings.length && remittance) {
    if (remittance.status === "MISSING_CLAIM_TOTALS") {
      const summary =
        "Remittance reconciliation was unavailable because billed and paid amounts were not supplied. No remittance adjustment records were available.";
      buckets.REMITTANCE_RECONCILIATION.push({
        rawMessage: "REMITTANCE:MISSING_CLAIM_TOTALS",
        businessSummary: summary,
        badgeLabel: "Remittance Data",
        tone: "amber",
        identity: "frontend-remittance:missing-totals",
      });
    }
  }

  for (const w of warnings) {
    const trimmed = w.trim();
    if (!trimmed) continue;
    const parsed = summarizeWarningForBusiness(trimmed);
    const identity = legacyWarningIdentity(trimmed, parsed.groupKey);
    if (
      (identity && typedLegacyIdentities.has(identity)) ||
      typedLegacyIdentities.has(`EXACT:${trimmed}`)
    ) continue;
    if (!structuredWarnings.length && anomaly) {
      const legacyKind = legacyAnomalyWarningKind(trimmed);
      const clarity = getAnomalyCohortClarity(anomaly);
      if (
        (legacyKind === "payer-cohort-sample" || legacyKind === "service-cohort-sample") &&
        !clarity.internalComparisonUsed
      ) continue;
      if (legacyKind === "payment-not-evaluated" && !clarity.isEvaluated) continue;
    }
    const normKey = identity ?? `${parsed.groupKey}:EXACT:${trimmed}`;
    if (seen.has(normKey)) continue;
    seen.add(normKey);

    buckets[parsed.groupKey].push({
      identity: `legacy:${normKey}`,
      rawMessage: parsed.rawMessage,
      businessSummary: parsed.businessSummary,
      badgeLabel: parsed.badgeLabel,
      tone: parsed.tone,
    });
  }

  for (const lim of segmentationLimitations) {
    const trimmed = lim.trim();
    if (!trimmed) continue;
    const identity = legacyWarningIdentity(trimmed, "SEGMENTATION_LIMITATIONS");
    if (
      (identity && typedLegacyIdentities.has(identity)) ||
      typedLegacyIdentities.has(`EXACT:${trimmed}`)
    ) continue;
    const normKey = identity ?? `SEGMENTATION_LIMITATIONS:EXACT:${trimmed}`;
    if (seen.has(normKey)) continue;
    seen.add(normKey);
    buckets.SEGMENTATION_LIMITATIONS.push({
      rawMessage: trimmed,
      businessSummary: trimmed,
      badgeLabel: "Segmentation Input",
      tone: "sky",
    });
  }

  return [
    {
      key: "FINANCIAL_COMPLETENESS",
      code: "A",
      title: "Financial Data Completeness",
      subtitle:
        "Missing header/line financial values, currency checks, or data gaps affecting completeness.",
      items: buckets.FINANCIAL_COMPLETENESS,
    },
    {
      key: "CLAIM_RECORD_ADJUSTMENT_COMPARISON",
      code: "B",
      title: "Claim-record Adjustment Comparison",
      subtitle: "Claim-record adjustment entries, separate from accepted remittance evidence.",
      items: buckets.CLAIM_RECORD_ADJUSTMENT_COMPARISON,
    },
    {
      key: "REMITTANCE_RECONCILIATION",
      code: "C",
      title: "Remittance Reconciliation",
      subtitle:
        "Accepted remittance evidence and CAS reconciliation, separate from claim-record adjustments.",
      items: buckets.REMITTANCE_RECONCILIATION,
    },
    {
      key: "SEGMENTATION_LIMITATIONS",
      code: "D",
      title: "Segmentation Limitations",
      subtitle:
        "Missing, unsupported, or conflicting Place of Service (POS) and classification evidence limits.",
      items: buckets.SEGMENTATION_LIMITATIONS,
    },
    {
      key: "ANOMALY_LIMITATIONS",
      code: "E",
      title: "Anomaly Detection Limitations",
      subtitle:
        "Internal cohort thresholds (< 15 claims), external CMS PUF scope, or missing payment scoring.",
      items: buckets.ANOMALY_LIMITATIONS,
    },
  ];
}

export function classifyWarningCategory(warning: string): {
  category:
    | "Missing Information"
    | "Data Inconsistency"
    | "Remittance Reconciliation"
    | "Anomaly Signal"
    | "Financial Notice";
  tone: BadgeTone;
} {
  const lower = warning.toLowerCase();
  if (lower.includes("missing") || lower.includes("unavailable") || lower.includes("zero service lines")) {
    return { category: "Missing Information", tone: "amber" };
  }
  if (lower.includes("discrepancy") || lower.includes("mismatch") || lower.includes("variance")) {
    return { category: "Data Inconsistency", tone: "rose" };
  }
  if (lower.includes("remittance") || lower.includes("adjustment") || lower.includes("carc") || lower.includes("unreconciled")) {
    return { category: "Remittance Reconciliation", tone: "amber" };
  }
  if (lower.includes("anomaly") || lower.includes("puf") || lower.includes("cohort")) {
    return { category: "Anomaly Signal", tone: "indigo" };
  }
  return { category: "Financial Notice", tone: "slate" };
}

export interface DuplicateMatchTarget {
  candidateKey: string;
  claimReference: string;
  retrievable: boolean;
  sourceType?: SourceType;
  sourceId?: string;
  disputeId?: string;
  intakeStatus?: string;
  unavailableReason?: string;
}

export interface StructuredValidationIssue {
  fieldLabel: string;
  rawField: string;
  code: string | null;
  issue: string;
  severity: "BLOCKING" | "INFO";
  severityLabel: string;
  tone: BadgeTone;
  resolutionGuidance: string;
}

const VALIDATION_FIELD_LABELS: Record<string, string> = {
  source_system: "Source System",
  source_claim_id: "Source Claim ID",
  claim_type: "Claim Type",
  claim_status: "Claim Status",
  claim_created_date: "Claim Creation Date",
  currency: "Header Currency",
  billed_amount: "Header Billed Amount",
  allowed_amount: "Header Allowed Amount",
  paid_amount: "Header Paid Amount",
  lines: "Service Lines",
  patient_reference: "Patient Reference",
  provider_reference: "Provider Reference",
  payer_reference: "Payer Reference",
};

const LINE_SUBFIELD_LABELS: Record<string, string> = {
  line_number: "Line Number",
  service_code: "Procedure / Service Code",
  place_of_service: "Place of Service",
  units: "Service Units",
  source_net_amount: "Source Net Amount",
  currency: "Line Currency",
  service_date: "Service Date",
};

export function formatValidationFieldLabel(rawField?: string | null): string {
  const field = String(rawField ?? "").trim();
  if (!field) return "Claim Field";

  if (VALIDATION_FIELD_LABELS[field]) {
    return VALIDATION_FIELD_LABELS[field];
  }

  const lineMatch = field.match(/^lines\[(\d+)\]\.(.+)$/);
  if (lineMatch) {
    const lineNum = Number(lineMatch[1]) + 1;
    const subKey = lineMatch[2];
    const subLabel =
      LINE_SUBFIELD_LABELS[subKey] ??
      subKey
        .replace(/_/g, " ")
        .replace(/\b\w/g, (ch) => ch.toUpperCase());
    return `Line ${lineNum} · ${subLabel}`;
  }

  return field
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

const BUSINESS_GUIDANCE_BY_CODE: Record<string, string> = {
  MISSING_CLAIM_TYPE:
    "Optional source attribute. Does not block staging or A02 analysis; include Claim.type in the source payload if needed for reporting.",
  MISSING_CLAIM_STATUS:
    "Optional source attribute. Does not block staging or A02 analysis; verify source Claim.status if status tracking is needed.",
  MISSING_CLAIM_CREATED_DATE:
    "Optional source attribute. Does not block staging or A02 analysis; provide Claim.created date in the source payload if available.",
  MISSING_UNITS:
    "Optional line attribute during intake. Does not block staging or A02 analysis unless flagged as invalid; supply positive units if available.",
  MISSING_SERVICE_CODE:
    "Optional at intake, but supplying valid CPT/HCPCS codes improves A02 segmentation and external CMS PUF matching.",
  MISSING_SERVICE_DATE:
    "Optional source attribute. Does not block staging or A02 analysis; supply servicedDate/servicedPeriod for timeline completeness.",
  MISSING_SOURCE_NET_AMOUNT:
    "Optional financial attribute. Missing amounts do not invalidate the claim or block A02; supply line net amount for line-level totals.",
  MISSING_CURRENCY:
    "Optional line currency. Does not block staging; supply a 3-letter ISO currency code (such as USD) for unambiguous monetary display.",
  MISSING_HEADER_CURRENCY:
    "Supply a 3-letter uppercase ISO currency code alongside the header billed amount.",
  UNSUPPORTED_PLACE_OF_SERVICE:
    "Non-blocking notice. Standardize the source Place of Service value (2-digit CMS POS code) to enable accurate A02 segmentation.",
  CONFLICTING_PLACE_OF_SERVICE:
    "Non-blocking notice. Resolve conflicting Place of Service values in the source line payload for clearer segmentation.",
  MIXED_LINE_CURRENCIES:
    "Review header and line currencies so all monetary amounts share a consistent 3-letter ISO currency code.",
  MISSING_SOURCE_SYSTEM:
    "Provide a non-blank source system identifier and resubmit the claim.",
  MISSING_CLAIM_ID:
    "Provide a non-blank source claim identifier and resubmit the claim.",
  EMPTY_CLAIM_LINES:
    "Include at least one service line item in the claim payload and resubmit intake.",
  DUPLICATE_LINE_NUMBERS:
    "Assign unique positive line sequence numbers (1, 2, 3...) to every service line and resubmit.",
  INVALID_LINE_NUMBER:
    "Use a positive integer (>= 1) for every line number and resubmit.",
  INVALID_UNITS:
    "Correct service units to a finite number greater than zero and resubmit.",
  INVALID_CURRENCY_FORMAT:
    "Use a 3-letter uppercase ISO 4217 currency code (for example, USD) and resubmit.",
};

export function formatBusinessValidationIssue(
  raw: { code?: string | null; field?: string | null; message?: string | null },
  severity: "BLOCKING" | "INFO"
): StructuredValidationIssue {
  const code = raw.code ? String(raw.code).trim() : null;
  const rawField = raw.field ? String(raw.field).trim() : "";
  const isBlocking = severity === "BLOCKING";

  let guidance = code ? BUSINESS_GUIDANCE_BY_CODE[code] : undefined;
  if (!guidance) {
    if (!isBlocking) {
      guidance =
        "Informational notice only. Does not block staging or A02 analysis; review source payload if greater completeness is desired.";
    } else if (code && (code.startsWith("NEGATIVE_") || code.startsWith("NON_FINITE_"))) {
      guidance =
        "Provide a valid non-negative finite numeric amount in the source payload and resubmit intake.";
    } else {
      guidance =
        "Correct this required field in the source payload and resubmit intake to unblock A02 analysis.";
    }
  }

  return {
    fieldLabel: formatValidationFieldLabel(rawField),
    rawField: rawField || "claim",
    code,
    issue:
      raw.message ??
      (isBlocking
        ? "Mandatory business validation rule failed."
        : "Optional source data completeness notice."),
    severity,
    severityLabel: isBlocking
      ? "Blocking Failure"
      : "Informational (Non-Blocking)",
    tone: isBlocking ? "rose" : "sky",
    resolutionGuidance: guidance,
  };
}

const REFERENCE_GUIDANCE_BY_CODE: Record<string, string> = {
  MISSING_REFERENCE:
    "Supply a valid FHIR reference string (e.g., Patient/<id> or Organization/<id>) and resubmit intake.",
  PATIENT_NOT_FOUND:
    "Verify the patient identifier exists in the Patient directory before resubmitting.",
  ORGANIZATION_NOT_FOUND:
    "Verify the provider or payer identifier exists in the Organization directory before resubmitting.",
  INACTIVE_PATIENT:
    "The matched patient directory record is inactive. Reference an active patient record and resubmit.",
  INACTIVE_ORGANIZATION:
    "The matched organization directory record is inactive. Reference an active provider or payer record and resubmit.",
  AMBIGUOUS_PATIENT:
    "Multiple active patient records matched this identifier. Supply an exact unambiguous patient reference.",
  AMBIGUOUS_ORGANIZATION:
    "Multiple active organization records matched this identifier. Supply an exact unambiguous organization reference.",
  UNSUPPORTED_CONTAINED_REFERENCE:
    "Replace contained (#) FHIR references with external directory references (Patient/... or Organization/...).",
};

export function formatReferenceValidationIssue(
  raw: { code?: string | null; field?: string | null; message?: string | null },
  severity: "BLOCKING" | "INFO"
): StructuredValidationIssue {
  const code = raw.code ? String(raw.code).trim() : null;
  const rawField = raw.field ? String(raw.field).trim() : "";
  const isBlocking = severity === "BLOCKING";

  return {
    fieldLabel: formatValidationFieldLabel(rawField || "reference"),
    rawField: rawField || "reference",
    code,
    issue:
      raw.message ??
      (isBlocking
        ? "Entity reference could not be resolved."
        : "Entity reference notice."),
    severity,
    severityLabel: isBlocking
      ? "Blocking Failure"
      : "Informational (Non-Blocking)",
    tone: isBlocking ? "rose" : "amber",
    resolutionGuidance:
      (code && REFERENCE_GUIDANCE_BY_CODE[code]) ??
      (isBlocking
        ? "Provide a valid FHIR entity reference matching an active record in the directory and resubmit."
        : "Review entity reference metadata in the directory."),
  };
}

export function getReferenceEntityDisplayMeta(
  status: string | null | undefined
): { status: string; label: string; tone: BadgeTone } {
  const norm = String(status ?? "").toUpperCase();
  switch (norm) {
    case "RESOLVED":
      return {
        status: "RESOLVED",
        label: "Resolved in Directory",
        tone: "emerald",
      };
    case "MISSING":
      return {
        status: "MISSING",
        label: "Not Supplied",
        tone: "rose",
      };
    case "NOT_FOUND":
      return {
        status: "NOT_FOUND",
        label: "Not Found in Directory",
        tone: "rose",
      };
    case "INACTIVE":
      return {
        status: "INACTIVE",
        label: "Inactive Record",
        tone: "rose",
      };
    case "AMBIGUOUS":
      return {
        status: "AMBIGUOUS",
        label: "Multiple Matches Found",
        tone: "amber",
      };
    case "INVALID":
      return {
        status: "INVALID",
        label: "Invalid Reference Format",
        tone: "rose",
      };
    default: {
      const meta = getBusinessStatusMeta(status);
      return {
        status: norm || "UNKNOWN",
        label: meta.label,
        tone: meta.tone,
      };
    }
  }
}
