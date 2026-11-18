import { AlertCircle, AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { StatusBadge } from "../../components/common/StatusBadge";
import type { ClaimAnalysisRecord } from "../../types/providerPreidr";
import {
  describeAmountSource,
  getAnomalyCohortClarity,
  getBusinessStatusMeta,
  getFinancialCompletenessGuidance,
  getRemittanceAdjustmentDisplay,
  getRemittanceLifecycleLabel,
  getUnavailableAmountReason,
  organizeAnalysisWarnings,
  resolveAnalysisCurrency,
} from "../../utils/businessMapping";
import {
  formatMoney,
  formatPercent,
  formatTimestamp,
  maskIdentifier,
  normalizeIsoCurrency,
} from "../../utils/format";

function isPresentValue(value: string | number | null | undefined): boolean {
  return value !== null && value !== undefined && value !== "";
}

function formatMetricCoverage(
  valid: number | null,
  suppressed: number | null,
  invalid: number | null
): string {
  if (valid === null && suppressed === null && invalid === null) {
    return "Observation counts not supplied";
  }
  return [
    valid === null ? "valid count unavailable" : `${valid.toLocaleString()} valid`,
    suppressed === null
      ? "suppressed count unavailable"
      : `${suppressed.toLocaleString()} suppressed`,
    invalid === null ? "invalid count unavailable" : `${invalid.toLocaleString()} invalid`,
  ].join(" · ");
}

function formatReportedAmount(
  value: { amount: string | number | null; currency: string | null } | null | undefined,
  fallbackCurrency: string | null
): string {
  return value && isPresentValue(value.amount)
    ? formatMoney(value.amount, normalizeIsoCurrency(value.currency) ?? fallbackCurrency)
    : "Not reported";
}

function formatMadMetricValue(metric: string, value: unknown, currency: string | null): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "Not available";
  if (metric.includes("ratio")) return formatPercent(value);
  return formatMoney(value, currency);
}

function MadMetricBaselineTable({
  baselines,
  currency,
  title,
}: {
  baselines: Record<string, Record<string, unknown>>;
  currency: string | null;
  title?: string;
}) {
  const entries = Object.entries(baselines).filter(([, baseline]) =>
    baseline.cohort_type !== "CMS_PUF_BENCHMARK" &&
    baseline.decision !== "NOT_EVALUATED" &&
    (baseline.decision === "ANOMALY" || baseline.decision === "NO_ANOMALY")
  );
  if (entries.length === 0) return null;
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200">
      {title && <div className="bg-slate-50 px-2.5 py-1.5 font-semibold text-slate-700">{title}</div>}
      <table className="min-w-full divide-y divide-slate-200 text-[11px]">
        <thead className="bg-slate-50 text-left font-semibold text-slate-600">
          <tr>
            <th className="px-2.5 py-1.5">Metric</th>
            <th className="px-2.5 py-1.5">Observed</th>
            <th className="px-2.5 py-1.5">Baseline median</th>
            <th className="px-2.5 py-1.5">Raw MAD</th>
            <th className="px-2.5 py-1.5">Applied scale / floor</th>
            <th className="px-2.5 py-1.5">Modified Z-score</th>
            <th className="px-2.5 py-1.5">Valid claims</th>
            <th className="px-2.5 py-1.5">Threshold / decision</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {entries.map(([metric, baseline]) => {
            const metricCurrency = typeof baseline.currency === "string" ? baseline.currency : currency;
            const scale = typeof baseline.applied_scale === "number"
              ? formatMadMetricValue(metric, baseline.applied_scale, metricCurrency)
              : "Not available";
            const floor = typeof baseline.scale_floor === "number"
              ? formatMadMetricValue(metric, baseline.scale_floor, metricCurrency)
              : "Not available";
            const threshold = typeof baseline.decision_threshold === "number"
              ? `|z| ≥ ${baseline.decision_threshold}`
              : "Not available";
            return (
              <tr key={metric}>
                <td className="px-2.5 py-1.5 font-medium text-slate-800">{metric}</td>
                <td className="px-2.5 py-1.5">{formatMadMetricValue(metric, baseline.observed_value, metricCurrency)}</td>
                <td className="px-2.5 py-1.5">{formatMadMetricValue(metric, baseline.baseline_median, metricCurrency)}</td>
                <td className="px-2.5 py-1.5">{formatMadMetricValue(metric, baseline.raw_mad, metricCurrency)}</td>
                <td className="px-2.5 py-1.5">{scale} / {floor}</td>
                <td className="px-2.5 py-1.5">{typeof baseline.modified_z_score === "number" ? baseline.modified_z_score.toFixed(2) : "Not available"}</td>
                <td className="px-2.5 py-1.5">{typeof baseline.valid_claim_count === "number" ? baseline.valid_claim_count : "Not available"}</td>
                <td className="px-2.5 py-1.5">{threshold} · {String(baseline.decision)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function experimentalMlStatusLabel(status: string): string {
  switch (status) {
    case "MODEL_UNAVAILABLE":
      return "Experimental ML disabled";
    case "INSUFFICIENT_EVIDENCE":
      return "Not evaluated — insufficient evidence";
    case "EVALUATION_GATE_FAILED":
      return "Not evaluated — evidence checks not met";
    case "NOT_EVALUATED":
      return "Not evaluated";
    case "EVALUATED":
      return "Experimental review signal available";
    default:
      return "Status unavailable";
  }
}

function SourceProvenancePill({
  source,
  isZero,
  field,
  sourceType,
}: {
  source: string;
  isZero?: boolean;
  field: "billed" | "allowed" | "paid";
  sourceType: "STAGED" | "CANONICAL";
}) {
  if (isZero) {
    return (
      <span className="inline-flex items-center rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
        Actual Zero
      </span>
    );
  }
  switch (source) {
    case "DERIVED_FROM_LINES":
      return (
        <span className="inline-flex items-center rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800">
          Derived from Service Lines
        </span>
      );
    case "HEADER":
      return (
        <span className="inline-flex items-center rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
          Available (Claim Header)
        </span>
      );
    case "UNAVAILABLE":
    default: {
      const missingLabel =
        sourceType === "STAGED"
          ? field === "allowed"
            ? "Awaiting Payer Adjudication"
            : field === "paid"
            ? "Awaiting Payment Data"
            : "Missing at Intake"
          : "Missing Value";
      return (
        <span className="inline-flex items-center rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
          {missingLabel}
        </span>
      );
    }
  }
}

function FinancialBar({
  label,
  amount,
  maxAmount,
  currency,
  barColor,
  unavailableText,
}: {
  label: string;
  amount: string | number | null | undefined;
  maxAmount: number;
  currency: string | null;
  barColor: string;
  unavailableText?: string;
}) {
  const hasValue = !unavailableText && isPresentValue(amount);
  const num = hasValue ? Number(amount) : NaN;
  const pct =
    !Number.isNaN(num) && maxAmount > 0
      ? Math.min(100, Math.max(0, (num / maxAmount) * 100))
      : 0;

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="font-medium text-slate-700">{label}</span>
        {unavailableText ? (
          <span className="font-medium text-slate-500">{unavailableText}</span>
        ) : hasValue ? (
          <span className="font-semibold text-slate-900">
            {formatMoney(amount, currency)}
          </span>
        ) : (
          <span className="font-medium text-slate-500">Unavailable</span>
        )}
      </div>
      <div
        className={`h-2.5 w-full overflow-hidden rounded-full ${
          hasValue
            ? "bg-slate-100"
            : "border border-dashed border-slate-200 bg-slate-50"
        }`}
      >
        {hasValue && (
          <div
            className={`h-full rounded-full ${barColor}`}
            style={{ width: `${pct}%` }}
          />
        )}
      </div>
    </div>
  );
}

export function AnalysisResultsView({
  record,
  claimReferenceLabel,
  maskSensitiveRefs = true,
  developerMode = false,
}: {
  record: ClaimAnalysisRecord;
  claimReferenceLabel?: string | null;
  maskSensitiveRefs?: boolean;
  developerMode?: boolean;
}) {
  const {
    financial,
    consistency,
    segmentation,
    anomaly,
  } = record;
  const remittance =
    record.claim_record_adjustment_comparison ?? record.remittance;
  const remittanceEvidence = record.details.remittance_evidence_analysis;
  const mlResults = anomaly?.ml_results ?? [];
  const currencyResolution = resolveAnalysisCurrency(record);
  const currency = currencyResolution.currency;
  const pufCurrency = normalizeIsoCurrency(
    typeof anomaly?.puf_benchmark_comparison?.currency === "string"
      ? anomaly.puf_benchmark_comparison.currency
      : null
  );
  const remittanceAdjustment = getRemittanceAdjustmentDisplay(record, currency);
  const completenessGuidance = getFinancialCompletenessGuidance(
    financial?.data_completeness,
    record.source_type
  );
  const cohortClarity = anomaly ? getAnomalyCohortClarity(anomaly) : null;
  const cohortProvenance = anomaly?.cohort_reproducibility;
  const cohortProvenanceUnits = cohortProvenance?.unit_cohorts?.length
    ? cohortProvenance.unit_cohorts
    : cohortProvenance?.selection_method
      ? [cohortProvenance]
      : [];
  const warningGroups = organizeAnalysisWarnings(
    record.warnings,
    segmentation?.limitations ?? [],
    anomaly,
    remittance,
    record.structured_warnings ?? []
  );
  const deduplicatedWarningCount = warningGroups.reduce(
    (sum, g) => sum + g.items.length,
    0
  );

  const numericAmounts = [
    financial?.billed_amount_effective,
    financial?.allowed_amount_effective,
    financial?.paid_amount_effective,
    financial?.total_disallowed_calculated,
    remittanceAdjustment.hasAdjustmentData ? remittance?.total_adjustments : null,
  ]
    .map((v) => (v !== null && v !== undefined ? Number(v) : 0))
    .filter((v) => !Number.isNaN(v) && v > 0);
  const maxBarValue = numericAmounts.length > 0 ? Math.max(...numericAmounts) : 1;

  return (
    <div className="space-y-5">
      {/* A. Analysis Overview */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-base font-bold text-[#16325b]">
              A. Analysis Overview
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Pipeline execution outcome is tracked separately from claim financial and
              reconciliation indicators below.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge value={record.source_type} />
            <StatusBadge value={record.analysis_status} />
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-700">
              Version {record.analysis_version}
            </span>
            {record.is_latest && (
              <StatusBadge value="LATEST" tone="indigo">
                Latest Version
              </StatusBadge>
            )}
          </div>
        </div>

        <dl className="mt-4 grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-slate-500">Claim Reference</dt>
            <dd className="mt-0.5 font-semibold text-slate-900">
              {claimReferenceLabel ??
                (developerMode
                  ? maskIdentifier(record.source_id, maskSensitiveRefs)
                  : record.source_type === "STAGED"
                  ? "Staged Claim Record"
                  : "Dispute Claim Record")}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-slate-500">
              {developerMode ? "Analysis Reference" : "Execution Version"}
            </dt>
            <dd className="mt-0.5 font-medium text-slate-800">
              {developerMode ? (
                <span className="font-mono">
                  {maskIdentifier(record.analysis_id, maskSensitiveRefs)}
                </span>
              ) : (
                <span>
                  Version {record.analysis_version}
                  {record.is_latest ? " (Latest)" : " (Historical)"}
                </span>
              )}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-slate-500">Analysis Date</dt>
            <dd className="mt-0.5 font-medium text-slate-900">
              {formatTimestamp(record.created_at)}
            </dd>
          </div>
          <div className="rounded-lg bg-slate-50 p-3">
            <dt className="text-slate-500">Dispute Link</dt>
            <dd className="mt-0.5 font-medium text-slate-900">
              {record.dispute_id
                ? developerMode
                  ? maskIdentifier(record.dispute_id, maskSensitiveRefs)
                  : "Linked to Dispute"
                : "Pre-Dispute Claim"}
            </dd>
          </div>
        </dl>
      </section>

      {/* B. Financial Analysis */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <h3 className="text-base font-bold text-[#16325b]">
            B. Financial Analysis
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                currency
                  ? "bg-slate-100 text-slate-700"
                  : "bg-amber-100 text-amber-800"
              }`}
            >
              Currency: {currencyResolution.label}
            </span>
            {financial && <StatusBadge value={financial.data_completeness} />}
          </div>
        </div>

        {financial ? (
          <div className="mt-4 space-y-5">
            {/* Completeness Indicator Banner */}
            <div
              className={`flex items-start gap-2.5 rounded-lg border p-3 text-xs ${
                completenessGuidance.tone === "emerald"
                  ? "border-emerald-200 bg-emerald-50/70 text-emerald-950"
                  : completenessGuidance.tone === "rose"
                  ? "border-rose-200 bg-rose-50/70 text-rose-950"
                  : "border-amber-200 bg-amber-50/70 text-amber-950"
              }`}
            >
              {completenessGuidance.tone === "emerald" ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              ) : (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              )}
              <div>
                <div className="font-semibold">{completenessGuidance.title}</div>
                <p className="mt-0.5 leading-relaxed opacity-90">
                  {completenessGuidance.description}
                </p>
              </div>
            </div>

            {/* 1. Claim Financial Summary */}
            <div className="space-y-3.5">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                1. Claim Financial Summary
              </h4>
              <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
                {[
                  {
                    label: "Effective Billed Amount",
                    value: financial.billed_amount_effective,
                    source: financial.billed_amount_source,
                    headerValue: financial.total_billed_header,
                    linesValue: financial.total_billed_lines,
                    aggregate: financial.line_billed_aggregate,
                    unavailableField: "billed" as const,
                  },
                  {
                    label: "Effective Allowed Amount",
                    value: financial.allowed_amount_effective,
                    source: financial.allowed_amount_source,
                    headerValue: financial.total_allowed_header,
                    linesValue: financial.total_allowed_lines,
                    aggregate: financial.line_allowed_aggregate,
                    unavailableField: "allowed" as const,
                  },
                  {
                    label: "Effective Paid Amount",
                    value: financial.paid_amount_effective,
                    source: financial.paid_amount_source,
                    headerValue: financial.total_paid_header,
                    linesValue: financial.total_paid_lines,
                    aggregate: financial.line_paid_aggregate,
                    unavailableField: "paid" as const,
                  },
                ].map((metric) => {
                  const present = isPresentValue(metric.value);
                  const isZero = present && Number(metric.value) === 0;
                  const headerPresent = isPresentValue(metric.headerValue);
                  const linesPresent = isPresentValue(metric.linesValue);
                  return (
                    <div
                      key={metric.label}
                      className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-3.5"
                    >
                      <div>
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <span className="text-xs font-medium text-slate-600">
                            {metric.label}
                          </span>
                          <SourceProvenancePill
                            source={metric.source}
                            isZero={isZero}
                            field={metric.unavailableField}
                            sourceType={record.source_type}
                          />
                        </div>
                        <div
                          className={`mt-1.5 text-lg font-bold ${
                            present ? "text-slate-900" : "text-slate-500"
                          }`}
                        >
                          {present
                            ? formatMoney(metric.value, currency)
                            : "Unavailable"}
                        </div>
                        <div className="mt-1 text-[11px] leading-snug text-slate-500">
                          {present
                            ? isZero
                              ? currency
                                ? `Actual ${formatMoney(0, currency)} reported in source data`
                                : "Actual zero reported in source data (currency unavailable)"
                              : describeAmountSource(metric.source)
                            : getUnavailableAmountReason(
                                metric.unavailableField,
                                record.source_type,
                                financial.data_completeness
                              )}
                        </div>
                      </div>

                      <dl className="mt-3 space-y-1 border-t border-slate-200/80 pt-2 text-[11px]">
                        <div className="flex items-center justify-between gap-2">
                          <dt className="text-slate-500">Claim Header:</dt>
                          <dd
                            className={
                              headerPresent
                                ? "font-semibold text-slate-800"
                                : "text-slate-400"
                            }
                          >
                            {headerPresent
                              ? formatMoney(metric.headerValue, currency)
                              : "Unavailable"}
                          </dd>
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <dt className="text-slate-500">
                            Service-Line Sum ({metric.aggregate.lines_with_values}/
                            {metric.aggregate.total_lines}):
                          </dt>
                          <dd
                            className={
                              linesPresent
                                ? "font-semibold text-slate-800"
                                : "text-slate-400"
                            }
                          >
                            {linesPresent
                              ? formatMoney(metric.linesValue, currency)
                              : "Unavailable"}
                          </dd>
                        </div>
                      </dl>
                    </div>
                  );
                })}

                <div className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="text-xs font-medium text-slate-600">
                        Payment Ratio (Billed)
                      </span>
                      <span
                        className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          isPresentValue(financial.payment_ratio_billed)
                            ? "bg-slate-200/80 text-slate-700"
                            : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {isPresentValue(financial.payment_ratio_billed)
                          ? "Calculated"
                          : "Unavailable"}
                      </span>
                    </div>
                    <div
                      className={`mt-1.5 text-lg font-bold ${
                        isPresentValue(financial.payment_ratio_billed)
                          ? "text-slate-900"
                          : "text-slate-500"
                      }`}
                    >
                      {isPresentValue(financial.payment_ratio_billed)
                        ? formatPercent(financial.payment_ratio_billed)
                        : "Unavailable"}
                    </div>
                    <div className="mt-1 text-[11px] leading-snug text-slate-500">
                      {isPresentValue(financial.payment_ratio_billed)
                        ? "Effective Paid divided by Effective Billed"
                        : getUnavailableAmountReason(
                            "payment_ratio",
                            record.source_type,
                            financial.data_completeness
                          )}
                    </div>
                  </div>
                </div>
              </div>

              {financial.billed_amount_source === "DERIVED_FROM_LINES" &&
                !isPresentValue(financial.total_billed_header) && (
                  <div className="flex items-start gap-2.5 rounded-lg border border-sky-200 bg-sky-50/70 p-3 text-xs text-sky-950">
                    <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#1e4d8c]" />
                    <span>
                      <strong>Header vs. Service-Line Attribution:</strong>{" "}
                      Effective Billed Amount (
                      {formatMoney(financial.billed_amount_effective, currency)})
                      was derived from the sum of service-line billed amounts because
                      the claim header billed amount is missing; header-to-line
                      reconciliation could not be performed.
                    </span>
                  </div>
                )}
            </div>

            {/* 2. Calculated Differences */}
            <div>
              <h4 className="mb-2.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
                2. Calculated Differences
              </h4>
              <div className="grid gap-3.5 sm:grid-cols-3">
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="text-xs font-medium text-slate-600">
                      Disallowed Amount (Billed − Allowed)
                    </span>
                    <span
                      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        isPresentValue(financial.billed_minus_allowed ?? financial.total_disallowed_calculated)
                          ? "bg-slate-200/80 text-slate-700"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {isPresentValue(financial.billed_minus_allowed ?? financial.total_disallowed_calculated)
                        ? Number(financial.billed_minus_allowed ?? financial.total_disallowed_calculated) === 0
                          ? "Actual Zero ($0.00)"
                          : "Derived Difference"
                        : "Unavailable Calculation"}
                    </span>
                  </div>
                  <div
                    className={`mt-1.5 text-lg font-bold ${
                      isPresentValue(financial.billed_minus_allowed ?? financial.total_disallowed_calculated)
                        ? "text-slate-900"
                        : "text-slate-500"
                    }`}
                  >
                      {isPresentValue(financial.billed_minus_allowed ?? financial.total_disallowed_calculated)
                        ? formatMoney(financial.billed_minus_allowed ?? financial.total_disallowed_calculated, currency)
                      : "Unavailable"}
                  </div>
                  <div className="mt-1 text-[11px] leading-snug text-slate-500">
                    {isPresentValue(financial.billed_minus_allowed ?? financial.total_disallowed_calculated)
                      ? "Difference between Effective Billed and Effective Allowed."
                      : getUnavailableAmountReason(
                          "disallowed",
                          record.source_type,
                          financial.data_completeness
                        )}
                  </div>
                </div>

                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="text-xs font-medium text-slate-600">
                      Billed Minus Paid
                    </span>
                    <span
                      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        isPresentValue(financial.billed_minus_paid ?? financial.total_disputed_calculated)
                          ? "bg-slate-200/80 text-slate-700"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {isPresentValue(financial.billed_minus_paid ?? financial.total_disputed_calculated)
                        ? Number(financial.billed_minus_paid ?? financial.total_disputed_calculated) === 0
                          ? "Actual Zero ($0.00)"
                          : "Derived Difference"
                        : "Unavailable Calculation"}
                    </span>
                  </div>
                  <div
                    className={`mt-1.5 text-lg font-bold ${
                      isPresentValue(financial.billed_minus_paid ?? financial.total_disputed_calculated)
                        ? "text-[#1e4d8c]"
                        : "text-slate-500"
                    }`}
                  >
                      {isPresentValue(financial.billed_minus_paid ?? financial.total_disputed_calculated)
                        ? formatMoney(financial.billed_minus_paid ?? financial.total_disputed_calculated, currency)
                      : "Unavailable"}
                  </div>
                  <div className="mt-1 text-[11px] leading-snug text-slate-500">
                    {isPresentValue(financial.billed_minus_paid ?? financial.total_disputed_calculated)
                      ? "Difference between Effective Billed and Effective Paid."
                      : getUnavailableAmountReason(
                          "disputed",
                          record.source_type,
                          financial.data_completeness
                        )}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-xs font-medium text-slate-600">
                    Allowed Minus Paid
                  </div>
                  <div className={`mt-1.5 text-lg font-bold ${isPresentValue(financial.allowed_minus_paid) ? "text-slate-900" : "text-slate-500"}`}>
                    {isPresentValue(financial.allowed_minus_paid)
                      ? formatMoney(financial.allowed_minus_paid, currency)
                      : "Unavailable"}
                  </div>
                  <div className="mt-1 text-[11px] leading-snug text-slate-500">
                    Difference between Effective Allowed and Effective Paid.
                  </div>
                </div>
              </div>
            </div>

            {/* 3. Claim-Record Adjustment Information */}
            <div>
              <h4 className="mb-2.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
                3. Claim-Record Adjustment Information
              </h4>
              <div className="grid gap-3.5 sm:grid-cols-3">
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-xs font-medium text-slate-600">
                    Adjustment Reconciliation Status
                  </div>
                  <div className="mt-2">
                    <StatusBadge value={remittance?.status} />
                  </div>
                  <div className="mt-1.5 text-[11px] leading-snug text-slate-500">
                    {remittance?.notes[0] ??
                      (remittanceAdjustment.hasAdjustmentData
                        ? "Claim-associated adjustment records were evaluated."
                        : "Claim amounts or associated adjustment records are incomplete.")}
                  </div>
                </div>

                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="text-xs font-medium text-slate-600">
                      Claim-Record Adjustments
                    </span>
                    <span
                      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        remittanceAdjustment.hasAdjustmentData
                          ? remittanceAdjustment.isActualZero
                            ? "bg-slate-200/80 text-slate-700"
                            : "bg-indigo-100 text-indigo-800"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {remittanceAdjustment.hasAdjustmentData
                        ? remittanceAdjustment.isActualZero
                          ? currency
                            ? `Actual Zero (${formatMoney(0, currency)})`
                            : "Actual Zero"
                          : "Claim Adjustment Total"
                        : "Missing Value"}
                    </span>
                  </div>
                  <div
                    className={`mt-1.5 text-base font-bold ${
                      remittanceAdjustment.hasAdjustmentData
                        ? "text-slate-900"
                        : "text-slate-500"
                    }`}
                  >
                    {remittanceAdjustment.displayText}
                  </div>
                  <div className="mt-1 text-[11px] leading-snug text-slate-500">
                    {remittanceAdjustment.caption}
                  </div>
                </div>

                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <div className="text-xs font-medium text-slate-600">
                    Claim-Record CARC Breakdown
                  </div>
                  {remittance && remittance.carc_group_breakdown.length > 0 ? (
                    <div className="mt-1.5 space-y-1 text-xs text-slate-800">
                      {remittance.carc_group_breakdown.map((grp) => (
                        <div
                          key={grp.group_code}
                          className="flex items-center justify-between gap-2"
                        >
                          <span className="font-medium">
                            {grp.group_code} ({grp.reason_codes.join(", ") || "—"})
                          </span>
                          <span className="font-semibold">
                            {formatMoney(grp.total_amount, currency)}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <>
                      <div className="mt-1.5 text-sm font-semibold text-slate-500">
                        {remittanceAdjustment.hasAdjustmentData
                          ? currency
                            ? `No CARC Groups (${formatMoney(0, currency)})`
                            : "No CARC Groups"
                          : "Unavailable"}
                      </div>
                      <div className="mt-1 text-[11px] leading-snug text-slate-500">
                        {remittanceAdjustment.hasAdjustmentData
                          ? "No positive adjustment reason-code groups reported."
                          : "No CARC/RARC adjustment breakdown exists for this claim."}
                      </div>
                    </>
                  )}
                </div>
              </div>
            </div>

            {/* Meaningful Comparative Visual Chart */}
            <div className="rounded-lg border border-slate-200 bg-slate-50/50 p-4">
              <div className="mb-3 text-xs font-semibold text-slate-700">
                Claim Amount Comparison ({currency ?? "Currency Unavailable"})
              </div>
              <div className="space-y-3">
                <FinancialBar
                  label="Effective Billed"
                  amount={financial.billed_amount_effective}
                  maxAmount={maxBarValue}
                  currency={currency}
                  barColor="bg-[#16325b]"
                />
                <FinancialBar
                  label="Effective Allowed"
                  amount={financial.allowed_amount_effective}
                  maxAmount={maxBarValue}
                  currency={currency}
                  barColor="bg-[#2c6fbb]"
                />
                <FinancialBar
                  label="Effective Paid"
                  amount={financial.paid_amount_effective}
                  maxAmount={maxBarValue}
                  currency={currency}
                  barColor="bg-emerald-600"
                />
                <FinancialBar
                  label="Claim-Record Adjustments"
                  amount={
                    remittanceAdjustment.hasAdjustmentData
                      ? remittance?.total_adjustments
                      : null
                  }
                  maxAmount={maxBarValue}
                  currency={currency}
                  barColor="bg-amber-500"
                  unavailableText={
                    !remittanceAdjustment.hasAdjustmentData
                      ? remittanceAdjustment.displayText
                      : undefined
                  }
                />
              </div>
            </div>

            {/* Line-level breakdown */}
            {financial.lines.length > 0 && (
              <div>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Service Line Financial Breakdown ({financial.lines.length})
                  </h4>
                  <span className="text-[11px] text-slate-500">
                    Unavailable indicates values not supplied or requiring missing payment totals.
                  </span>
                </div>
                <div className="overflow-x-auto rounded-lg border border-slate-200">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                      <tr>
                        <th className="px-3 py-2">Line</th>
                        <th className="px-3 py-2">Billed</th>
                        <th className="px-3 py-2">Allowed</th>
                        <th className="px-3 py-2">Paid</th>
                        <th className="px-3 py-2">Disallowed</th>
                        <th className="px-3 py-2">Billed − Paid</th>
                        <th className="px-3 py-2">Paid % of Billed</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 bg-white">
                      {financial.lines.map((line) => {
                        const lineCurrency =
                          normalizeIsoCurrency(line.currency) ?? currency;
                        return (
                        <tr key={line.line_number}>
                          <td className="px-3 py-2 font-medium">#{line.line_number}</td>
                          <td
                            className={`px-3 py-2 ${
                              isPresentValue(line.billed_amount)
                                ? "text-slate-900"
                                : "text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.billed_amount)
                              ? formatMoney(line.billed_amount, lineCurrency)
                              : "Unavailable"}
                          </td>
                          <td
                            className={`px-3 py-2 ${
                              isPresentValue(line.allowed_amount)
                                ? "text-slate-900"
                                : "text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.allowed_amount)
                              ? formatMoney(line.allowed_amount, lineCurrency)
                              : "Unavailable"}
                          </td>
                          <td
                            className={`px-3 py-2 ${
                              isPresentValue(line.paid_amount)
                                ? "text-slate-900"
                                : "text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.paid_amount)
                              ? formatMoney(line.paid_amount, lineCurrency)
                              : "Unavailable"}
                          </td>
                          <td
                            className={`px-3 py-2 ${
                              isPresentValue(line.disallowed_amount)
                                ? "text-slate-900"
                                : "text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.disallowed_amount)
                              ? formatMoney(line.disallowed_amount, lineCurrency)
                              : "Unavailable"}
                          </td>
                          <td
                            className={`px-3 py-2 font-semibold ${
                              isPresentValue(line.disputed_amount)
                                ? "text-[#16325b]"
                                : "font-normal text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.disputed_amount)
                              ? formatMoney(line.disputed_amount, lineCurrency)
                              : "Unavailable"}
                          </td>
                          <td
                            className={`px-3 py-2 ${
                              isPresentValue(line.payment_ratio_billed)
                                ? "text-slate-900"
                                : "text-slate-400"
                            }`}
                          >
                            {isPresentValue(line.payment_ratio_billed)
                              ? formatPercent(line.payment_ratio_billed)
                              : "Unavailable"}
                          </td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        ) : (
          <p className="mt-3 text-xs text-slate-500">
            Financial metrics are unavailable because the claim did not contain enough
            line items to complete execution.
          </p>
        )}
      </section>

      {/* C. Consistency Checks & D. Remittance Reconciliation */}
      <div className="grid gap-5 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <h3 className="text-base font-bold text-[#16325b]">
              C. Consistency Checks
            </h3>
            {consistency && <StatusBadge value={consistency.status} />}
          </div>
          {consistency ? (
            <div className="mt-4 space-y-3 text-xs">
              <p className="text-slate-600">
                Header totals compared against service-line sums:{" "}
                <strong className="text-slate-900">
                  {getBusinessStatusMeta(consistency.status).label}
                </strong>
                .
              </p>

              <div className="space-y-2">
                {[
                  consistency.billed_consistency,
                  consistency.allowed_consistency,
                  consistency.paid_consistency,
                ]
                  .filter((d): d is NonNullable<typeof d> => d !== null)
                  .map((disc) => (
                    <div
                      key={disc.field}
                      className="rounded-lg border border-slate-200 bg-slate-50 p-3"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold capitalize text-slate-900">
                          {disc.field} Totals
                        </span>
                        <StatusBadge value={disc.status} />
                      </div>
                      <p className="mt-1 text-slate-600">{disc.description}</p>
                    </div>
                  ))}
              </div>

              {consistency.issues.length > 0 && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-950">
                  <div className="font-semibold">
                    Missing Information / Identified Issues
                  </div>
                  <ul className="mt-1 list-disc pl-4">
                    {consistency.issues.map((issue, idx) => (
                      <li key={idx}>{issue}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">
              Consistency check results were not generated for this execution.
            </p>
          )}
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <h3 className="text-base font-bold text-[#16325b]">
              D. Claim-record Adjustment Comparison
            </h3>
            {remittance && <StatusBadge value={remittance.status} />}
          </div>
          {remittance ? (
            <div className="mt-4 space-y-3 text-xs">
              <p className="text-[11px] text-slate-600">
                This comparison uses claim-record adjustment entries. They are not
                verified accepted-remittance CAS evidence. CAS is shown separately below.
              </p>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Billed − Paid</div>
                  <div
                    className={`mt-0.5 font-bold ${
                      isPresentValue(remittance.net_reduction)
                        ? "text-slate-900"
                        : "font-medium text-slate-500"
                    }`}
                  >
                    {isPresentValue(remittance.net_reduction)
                      ? formatMoney(remittance.net_reduction, currency)
                      : "Unavailable"}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Claim-Record Adjustments</div>
                  <div
                    className={`mt-0.5 font-bold ${
                      remittanceAdjustment.hasAdjustmentData
                        ? "text-slate-900"
                        : "font-medium text-slate-500"
                    }`}
                  >
                    {remittanceAdjustment.displayText}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Claim-record comparison residual</div>
                  <div
                    className={`mt-0.5 font-bold ${
                      isPresentValue(remittance.unreconciled_delta)
                        ? "text-slate-900"
                        : "font-medium text-slate-500"
                    }`}
                  >
                    {isPresentValue(remittance.unreconciled_delta)
                      ? formatMoney(remittance.unreconciled_delta, currency)
                      : "Unavailable"}
                  </div>
                </div>
              </div>

              {remittance.carc_group_breakdown.length > 0 && (
                <div className="overflow-x-auto rounded-lg border border-slate-200">
                  <table className="min-w-full divide-y divide-slate-200">
                    <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                      <tr>
                        <th className="px-2.5 py-1.5">Claim-Record Adjustment Group</th>
                        <th className="px-2.5 py-1.5">Amount</th>
                        <th className="px-2.5 py-1.5">Reason Codes</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {remittance.carc_group_breakdown.map((grp) => (
                        <tr key={grp.group_code}>
                          <td className="px-2.5 py-1.5 font-medium">
                            {grp.group_name} ({grp.group_code})
                          </td>
                          <td className="px-2.5 py-1.5">
                            {formatMoney(grp.total_amount, currency)}
                          </td>
                          <td className="px-2.5 py-1.5 text-slate-600">
                            {grp.reason_codes.join(", ") || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {(remittance.adjustment_entries?.length ?? 0) > 0 && (
                <div className="rounded-lg border border-slate-200 p-2.5 text-[11px]">
                  <div className="mb-1 font-semibold text-slate-700">
                    Claim-record adjustment provenance
                  </div>
                  <ul className="space-y-1">
                    {remittance.adjustment_entries?.map((entry, index) => (
                      <li key={`${entry.group_code}-${entry.reason_code}-${index}`}>
                        {entry.group_code}/{entry.reason_code} · {formatMoney(entry.adjustment_amount, currency)}
                        {entry.source_system ? ` · Source ${entry.source_system}` : ""}
                        {entry.source_reference ? ` · Reference ${entry.source_reference}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {remittance.notes.length > 0 && (
                <ul className="list-disc space-y-1 rounded-lg bg-slate-50 p-3 pl-6 text-slate-700">
                  {remittance.notes.map((n, idx) => (
                    <li key={idx}>{n}</li>
                  ))}
                </ul>
              )}

              {remittanceEvidence && (
                <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-semibold text-slate-800">
                        {remittanceEvidence.remittance_evidence_statuses?.some(
                          (item) => item.acceptance_status === "ACCEPTED"
                        )
                          ? "Remittance Evidence Status"
                          : "Remittance Evidence (Not Accepted)"}
                      </div>
                      <p className="mt-0.5 text-[11px] text-slate-600">
                        Remittance-reported amounts are distinct from original claim
                        values and the values selected for A02 calculations.
                      </p>
                      <p className="mt-0.5 text-[11px] text-slate-600">
                        A payer-verified value is selected only from accepted, active
                        remittance evidence; original claim amounts remain source-only.
                      </p>
                      <p className="mt-0.5 text-[11px] text-slate-600">
                        Payments use signed amounts from active remittance evidence.
                        A negative amount alone does not establish that a payment was
                        reversed; correction lineage is considered separately.
                      </p>
                    </div>
                    <StatusBadge value={remittanceEvidence.evidence_status} />
                  </div>

                  {(remittanceEvidence.remittance_evidence_statuses?.length ?? 0) > 0 && (
                    <div className="space-y-2 rounded-lg border border-slate-200 p-3">
                      <div className="text-xs font-semibold text-slate-800">
                        Batch and adjudication lifecycle
                      </div>
                      {remittanceEvidence.remittance_evidence_statuses?.map((item) => (
                        <div
                          key={`${item.batch_id}-${item.adjudication_id}`}
                          className="space-y-2 rounded bg-slate-50 p-2 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-mono text-slate-700">
                              Batch {item.batch_id} · Adjudication {item.adjudication_id}
                            </span>
                            <StatusBadge
                              value={getRemittanceLifecycleLabel(item)}
                              rawLabel
                            />
                          </div>
                          <div className="flex flex-wrap gap-2 text-slate-600">
                            <span>Retained: {item.ingestion_disposition ?? "Unknown"}</span>
                            <span>Validation: {item.validation_status ?? "Unknown"}</span>
                            <span>Match: {item.match_status}</span>
                            <span>
                              Review: {item.review_status === "UNAVAILABLE_HUMAN_REVIEW_AUTH"
                                ? "Unavailable (human reviewer authentication is not configured)"
                                : item.review_status === "NOT_REQUIRED"
                                  ? "Not required"
                                  : item.review_status}
                            </span>
                          </div>
                          {item.exclusion_reason && (
                            <p className="font-medium text-amber-800">
                              Excluded: {item.exclusion_reason.replaceAll("_", " ")}
                            </p>
                          )}
                          {item.validation_issues.length > 0 && (
                            <ul className="list-disc space-y-1 pl-5 text-slate-600">
                              {item.validation_issues.map((issue, index) => (
                                <li key={`${issue.code ?? "issue"}-${index}`}>
                                  {issue.severity ?? "INFO"}: {issue.code ?? "Validation finding"}
                                  {issue.message ? ` — ${issue.message}` : ""}
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {[
                      {
                        label: "Original Claim Paid",
                        value:
                          remittanceEvidence.source_claim_financials?.claim_header
                            ?.paid,
                        valueCurrency:
                          remittanceEvidence.source_claim_financials?.claim_header
                            ?.currency,
                      },
                      {
                        label: "Paid Selected for A02",
                        value:
                          remittanceEvidence.selected_for_calculation?.claim_header
                            ?.paid,
                        valueCurrency:
                          remittanceEvidence.selected_for_calculation?.claim_header
                            ?.currency,
                      },
                      {
                        label: "Original Claim Allowed",
                        value:
                          remittanceEvidence.source_claim_financials?.claim_header
                            ?.allowed,
                        valueCurrency:
                          remittanceEvidence.source_claim_financials?.claim_header
                            ?.currency,
                      },
                      {
                        label: "Allowed Selected for A02",
                        value:
                          remittanceEvidence.selected_for_calculation?.claim_header
                            ?.allowed,
                        valueCurrency:
                          remittanceEvidence.selected_for_calculation?.claim_header
                            ?.currency,
                      },
                    ].map((item) => (
                      <div key={item.label} className="rounded bg-slate-50 p-2">
                        <div className="text-[11px] text-slate-500">{item.label}</div>
                        <div className="mt-0.5 font-semibold text-slate-900">
                          {isPresentValue(item.value)
                            ? formatMoney(
                                item.value,
                                normalizeIsoCurrency(item.valueCurrency) ?? currency
                              )
                            : "Unavailable"}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="flex flex-wrap gap-2 text-[11px]">
                    <span className="rounded bg-slate-100 px-2 py-1">
                      Claim payment:{" "}
                      {remittanceEvidence.claim_payment_status ?? "Not reported"}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-1">
                      Claim allowed:{" "}
                      {remittanceEvidence.claim_allowed_status ?? "Not reported"}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-1">
                      Currency:{" "}
                      {remittanceEvidence.currency_consistent === undefined
                        ? "Not assessed"
                        : remittanceEvidence.currency_consistent
                        ? "Consistent"
                        : "Conflict"}
                    </span>
                  </div>

                  {(remittanceEvidence.remittance_reported?.claim?.length ?? 0) >
                    0 && (
                    <div>
                      <div className="mb-1 text-[11px] font-semibold text-slate-700">
                        Active Claim-Level Remittance Reports
                      </div>
                      <div className="overflow-x-auto rounded border border-slate-200">
                        <table className="min-w-full divide-y divide-slate-200 text-[11px]">
                          <thead className="bg-slate-50 text-left text-slate-600">
                            <tr>
                              <th className="px-2 py-1.5">Reported Billed</th>
                              <th className="px-2 py-1.5">Reported Allowed</th>
                              <th className="px-2 py-1.5">Reported Paid</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {remittanceEvidence.remittance_reported?.claim?.map(
                              (item, index) => (
                                <tr key={index}>
                                  <td className="px-2 py-1.5">
                                    {formatReportedAmount(
                                      item.payer_reported_submitted_charge,
                                      currency
                                    )}
                                  </td>
                                  <td className="px-2 py-1.5">
                                    {formatReportedAmount(
                                      item.payer_reported_allowed_amount,
                                      currency
                                    )}
                                  </td>
                                  <td className="px-2 py-1.5">
                                    {formatReportedAmount(
                                      item.payer_paid_amount,
                                      currency
                                    )}
                                  </td>
                                </tr>
                              )
                            )}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {(remittanceEvidence.remittance_reported?.service_lines?.length ??
                    0) > 0 && (
                    <div>
                      <div className="mb-1 text-[11px] font-semibold text-slate-700">
                        Service-Line Remittance Evidence
                      </div>
                      <ul className="space-y-1 text-[11px]">
                        {remittanceEvidence.remittance_reported?.service_lines?.map(
                          (item, index) => (
                            <li
                              key={`${item.line_number ?? "unmatched"}-${item.dimension}-${index}`}
                              className="flex flex-wrap items-center justify-between gap-2 rounded bg-slate-50 px-2.5 py-1.5"
                            >
                              <span className="text-slate-700">
                                {item.line_number === null ||
                                item.line_number === undefined
                                  ? "Unmatched service line"
                                  : `Service line ${item.line_number}`}
                                {" · "}
                                {item.dimension === "paid"
                                  ? "Reported paid"
                                  : item.dimension === "allowed"
                                  ? "Reported allowed"
                                  : "Reported amount"}
                                {" · "}
                                {item.calculation_status ===
                                "AVAILABLE_FOR_PROJECTION"
                                  ? "Available for calculation"
                                  : item.calculation_status ===
                                    "DUPLICATE_LINE_NOT_APPLIED"
                                  ? "Duplicate evidence not applied"
                                  : item.matching_status === "AMBIGUOUS"
                                  ? "Ambiguous match; not applied"
                                  : item.matching_status === "UNMATCHED"
                                  ? "No verified match; not applied"
                                  : "Retained, not applied"}
                              </span>
                              <span className="font-semibold text-slate-900">
                                {isPresentValue(item.amount)
                                  ? formatMoney(
                                      item.amount,
                                      normalizeIsoCurrency(item.currency) ?? currency
                                    )
                                  : "Not reported"}
                              </span>
                            </li>
                          )
                        )}
                      </ul>
                    </div>
                  )}

                  {remittanceEvidence.cas_reconciliation && (
                    <div className="space-y-2 rounded border border-slate-200 bg-slate-50/70 p-2.5">
                      <div className="font-semibold text-slate-800">
                        Accepted Remittance CAS Reconciliation
                      </div>
                      {remittanceEvidence.evidence_status === "NOT_PRESENT" ||
                      remittanceEvidence.evidence_status === "NO_ACCEPTED_EVIDENCE" ||
                      remittanceEvidence.evidence_status === "NO_ACTIVE_EVIDENCE" ? (
                        <p className="text-[11px] font-medium text-amber-800">
                          Not evaluated &#8212; no accepted remittance evidence.
                        </p>
                      ) : null}
                      <p className="text-[11px] text-slate-600">
                        Differences describe reconciliation only; they do not
                        establish an underpayment or overpayment.
                      </p>
                      {[
                        remittanceEvidence.cas_reconciliation.claim,
                        ...(remittanceEvidence.cas_reconciliation.service_lines ?? []),
                      ].some((item) => item?.status === "MISSING_CAS") && (
                        <p className="text-[11px] font-medium text-amber-800">
                          Accepted remittance is present, but required CAS evidence is missing; the CAS difference is unavailable.
                        </p>
                      )}
                      {[
                        remittanceEvidence.cas_reconciliation.claim,
                        ...(remittanceEvidence.cas_reconciliation.service_lines ?? []),
                      ]
                        .filter(
                          (
                            item
                          ): item is NonNullable<typeof item> => Boolean(item)
                        )
                        .map((item, index) => (
                          <div
                            key={`${item.line_number ?? "claim"}-${index}`}
                            className="flex flex-wrap items-center justify-between gap-2 text-[11px]"
                          >
                            <span className="font-medium text-slate-700">
                              {item.line_number === null ||
                              item.line_number === undefined
                                ? "Claim"
                                : item.line_number < 1
                                ? "Unmatched service-line adjustments"
                                : `Service line ${item.line_number}`}
                              : {item.status}
                            </span>
                            <span className="text-slate-600">
                              Signed CAS:{" "}
                              {isPresentValue(item.signed_adjustment_total)
                                ? formatMoney(item.signed_adjustment_total, item.currency ?? currency)
                                : "Unavailable"}
                              {" · "}Remittance-based CAS difference:{" "}
                              {isPresentValue(item.unreconciled_delta)
                                ? formatMoney(item.unreconciled_delta, item.currency ?? currency)
                                : "Unavailable"}
                            </span>
                          </div>
                        ))}
                      {[
                        ...(remittanceEvidence.adjustments?.claim ?? []),
                        ...(remittanceEvidence.adjustments?.service_lines ?? []),
                      ].length > 0 && (
                        <ul className="space-y-1 border-t border-slate-200 pt-2 text-[11px] text-slate-600">
                          {[
                            ...(remittanceEvidence.adjustments?.claim ?? []).map(
                              (item) => ({ ...item, scopeLabel: "Claim CAS" })
                            ),
                            ...(remittanceEvidence.adjustments?.service_lines ?? []).map(
                              (item) => ({
                                ...item,
                                scopeLabel:
                                  item.line_number === null ||
                                  item.line_number === undefined
                                    ? "Unmatched line CAS"
                                    : `Line ${item.line_number} CAS`,
                              })
                            ),
                          ].map((item, index) => (
                            <li key={`${item.scopeLabel}-${item.carc}-${index}`}>
                              {item.scopeLabel} · Group {item.group_code ?? "not reported"} ·
                              CARC {item.carc ?? "not reported"}:{" "}
                              {formatReportedAmount(item.amount, currency)}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  {(remittanceEvidence.adjustments?.provider_level?.length ?? 0) >
                    0 && (
                    <div className="rounded border border-amber-200 bg-amber-50/70 p-2.5">
                      <div className="font-semibold text-amber-950">
                        Provider-Level Adjustments (PLB)
                      </div>
                      <p className="mt-0.5 text-[11px] text-amber-900">
                        These adjustments remain provider-level evidence and are
                        not allocated to this claim.
                      </p>
                      <ul className="mt-1 space-y-1 text-[11px] text-amber-950">
                        {remittanceEvidence.adjustments?.provider_level?.map(
                          (item, index) => (
                            <li key={index}>
                              {item.reason_code ?? "Provider adjustment"}:{" "}
                              {formatReportedAmount(item.amount, currency)}
                            </li>
                          )
                        )}
                      </ul>
                    </div>
                  )}

                  {(remittanceEvidence.remittance_reported?.patient_responsibility
                    ?.length ?? 0) > 0 && (
                    <div className="text-[11px] text-slate-700">
                      <strong>Reported patient responsibility:</strong>{" "}
                      {remittanceEvidence.remittance_reported?.patient_responsibility
                        ?.map((item) =>
                          formatReportedAmount(item.amount, currency)
                        )
                        .join(", ")}
                    </div>
                  )}

                  {(remittanceEvidence.source_remittance_conflicts?.length ?? 0) >
                    0 && (
                    <div className="rounded border border-amber-200 bg-amber-50 p-2.5 text-[11px] text-amber-950">
                      Original claim values differ from accepted remittance
                      evidence. Both are retained; the selected calculation values
                      are shown above.
                    </div>
                  )}

                  {(remittanceEvidence.limitations?.length ?? 0) > 0 && (
                    <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-600">
                      {remittanceEvidence.limitations?.map((item, index) => (
                        <li key={index}>{item}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <div className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-[11px] text-slate-600">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" />
                <span>
                  An unreconciled difference or missing claim-record adjustment
                  breakdown is an accounting gap to review. It does not by itself
                  establish an underpayment or IDR eligibility.
                </span>
              </div>
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">
              Remittance reconciliation was not generated for this execution.
            </p>
          )}
        </section>
      </div>

      {/* E. Claim Segmentation & F. Anomaly Detection */}
      <div className="grid gap-5 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <h3 className="text-base font-bold text-[#16325b]">
              E. Claim Segmentation
            </h3>
            {segmentation && <StatusBadge value={segmentation.service_category ?? "UNKNOWN"} />}
          </div>
          {segmentation ? (
            <div className="mt-4 space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Service Category</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {segmentation.service_category ?? "UNKNOWN"}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Care Setting (POS)</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {segmentation.care_setting ?? "UNKNOWN"}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Financial Value Category</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {segmentation.financial_value_category ?? "NOT_CLASSIFIED"}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Evidence Strength</div>
                  <div className="mt-0.5 font-bold text-slate-900">Uncalibrated; not a probability</div>
                </div>
              </div>

              <div className="text-[11px] text-slate-500">
                Reported service code: {segmentation.primary_service_code ?? "Not supplied"} · POS values: {(segmentation.pos_values ?? []).join(", ") || "Not available"} · Taxonomy: {segmentation.taxonomy_version ?? "Not available"}
              </div>

              <div className="rounded-lg bg-slate-50 p-3">
                <div className="font-semibold text-slate-800">
                  Classification Explanation
                </div>
                <p className="mt-1 text-slate-600">{segmentation.segment_rationale}</p>
              </div>

              {segmentation.evidence_used && segmentation.evidence_used.length > 0 && (
                <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-3">
                  <div className="font-semibold text-slate-800">
                    Classification Evidence
                  </div>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-600">
                    {segmentation.evidence_used.map((ev, idx) => (
                      <li key={idx}>{ev}</li>
                    ))}
                  </ul>
                </div>
              )}

              {segmentation.limitations && segmentation.limitations.length > 0 && (
                <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/80 p-2.5 text-[11px] text-amber-950">
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                  <div className="space-y-0.5">
                    <div className="font-semibold">Missing Inputs / Limitations</div>
                    {segmentation.limitations.map((lim, idx) => (
                      <div key={idx}>{lim}</div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">
              Segmentation details are unavailable for this execution.
            </p>
          )}
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <h3 className="text-base font-bold text-[#16325b]">
              F. Anomaly Detection
            </h3>
            {anomaly && cohortClarity && (
              <StatusBadge
                value={
                  cohortClarity.isEvaluated ? anomaly.severity : "NOT_EVALUATED"
                }
              />
            )}
          </div>
          {anomaly && cohortClarity ? (
            <div className="mt-4 space-y-3 text-xs">
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Evaluation Status</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {cohortClarity.isEvaluated ? "Evaluated" : "Not Evaluated"}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Anomaly Decision</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {cohortClarity.decisionLabel}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Relative Anomaly Score</div>
                  <div
                    className={`mt-0.5 font-bold ${
                      cohortClarity.isEvaluated && anomaly.anomaly_score !== null
                        ? "text-slate-900"
                        : "font-medium text-slate-500"
                    }`}
                  >
                    {cohortClarity.isEvaluated && anomaly.anomaly_score !== null
                      ? anomaly.anomaly_score.toFixed(2)
                      : "Unavailable — Not Evaluated"}
                  </div>
                  <div className="mt-0.5 text-[10px] text-slate-500">
                    A relative score, not a probability.
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Benchmark Availability</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {cohortClarity.benchmarkAvailabilityLabel}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Payment Data Availability</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {cohortClarity.paymentAvailabilityLabel}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5">
                  <div className="text-slate-500">Internal Comparison Cohort</div>
                  <div className="mt-0.5 font-bold text-slate-900">
                    {cohortClarity.internalCohortLabel}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-50 p-2.5 sm:col-span-2 lg:col-span-3">
                  <div className="text-slate-500">
                    CMS Federal IDR Public Use File (PUF)
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center justify-between gap-2 font-bold text-slate-900">
                    <span>{cohortClarity.externalPufLabel}</span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {cohortClarity.pufReliabilityStatus && (
                        <StatusBadge value={cohortClarity.pufReliabilityStatus}>
                          {cohortClarity.pufReliabilityStatus === "UNCLASSIFIED"
                            ? "External reliability unclassified"
                            : getBusinessStatusMeta(
                                cohortClarity.pufReliabilityStatus
                              ).label}
                        </StatusBadge>
                      )}
                      {developerMode && cohortClarity.pufDatasetVersion && (
                        <span className="text-[11px] font-normal text-slate-600">
                          {cohortClarity.pufDatasetVersion}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              {/* Multi-Line / Claim Evaluation Scope Banner */}
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-slate-800">
                    Evaluation Methodology &amp; Attribution Scope
                  </span>
                  <StatusBadge value={cohortClarity.evaluationScope} />
                </div>
                {cohortClarity.methodologySummary && (
                  <p className="text-[11px] leading-snug text-slate-600">
                    {cohortClarity.methodologySummary}
                  </p>
                )}
                {cohortClarity.anomalyLimitations.length > 0 && (
                  <ul className="list-disc pl-4 text-[11px] text-amber-800 space-y-0.5">
                    {cohortClarity.anomalyLimitations.map((lim, idx) => (
                      <li key={idx}>{lim}</li>
                    ))}
                  </ul>
                )}
              </div>

              {/* Separated Internal Historical Cohorts vs External CMS PUF Reference */}
              <div className="space-y-2.5 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="text-slate-500">
                      {cohortClarity.actualBenchmarkSource !== "NONE"
                        ? "Selected Scoring Benchmark: "
                        : "Scoring Benchmark Status: "}
                    </span>
                    <strong className="text-slate-900">
                      {cohortClarity.actualBenchmarkSourceLabel}
                    </strong>
                    {developerMode && (
                      <span className="ml-1.5 font-mono text-[11px] text-slate-600">
                        ({anomaly.cohort_key})
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {cohortClarity.actualBenchmarkSource === "NONE" &&
                      cohortClarity.hasExternalPufContext && (
                        <span className="rounded bg-sky-100 px-2 py-0.5 text-[10px] font-semibold text-sky-800">
                          Retrieved (Informational CMS PUF Only)
                        </span>
                      )}
                    <StatusBadge value={cohortClarity.actualBenchmarkSource} />
                  </div>
                </div>

                <div className="grid gap-2 sm:grid-cols-2">
                  <div className="rounded-md border border-slate-200 bg-white p-2 text-[11px]">
                    <div className="text-slate-500">
                      1. Internal Payer Historical Cohort
                    </div>
                    <div className="mt-0.5 font-semibold text-slate-900">
                      {cohortClarity.internalPayerCohortSize} claims (min{" "}
                      {cohortClarity.internalThreshold})
                    </div>
                  </div>
                  <div className="rounded-md border border-slate-200 bg-white p-2 text-[11px]">
                    <div className="text-slate-500">
                      2. Internal Procedure Historical Cohort
                    </div>
                    <div className="mt-0.5 font-semibold text-slate-900">
                      {cohortClarity.internalServiceCodeCohortSize} claims (min{" "}
                      {cohortClarity.internalThreshold})
                    </div>
                  </div>
                </div>

                {cohortClarity.fallbackReason && (
                  <p className="text-[11px] leading-snug text-slate-600">
                    <strong>Benchmark Selection / Fallback Basis:</strong>{" "}
                    {cohortClarity.fallbackReason}
                  </p>
                )}

                <p className="text-[11px] leading-snug text-slate-600">
                  <strong>Internal Cohort Basis:</strong>{" "}
                  {cohortClarity.internalCohortDetail}
                </p>
                <p className="text-[11px] leading-snug text-slate-600">
                  <strong>External CMS PUF Reference:</strong>{" "}
                  {cohortClarity.externalPufDetail}
                </p>

                {cohortClarity.hasExternalPufContext && (
                  <dl className="grid gap-2 border-t border-slate-200 pt-2 text-[11px] sm:grid-cols-2">
                    <div>
                      <span className="text-slate-500">
                        {cohortClarity.actualBenchmarkSource === "EXTERNAL_CMS_PUF"
                          ? "Selected PUF Dataset: "
                          : "Retrieved PUF Dataset: "}
                      </span>
                      <span className="font-semibold text-slate-800">
                        {cohortClarity.pufDatasetType === "QPA_OFFERS"
                          ? "QPA & Payment Offers"
                          : cohortClarity.pufDatasetType === "GENERAL_OON"
                          ? "Non-Air Ambulance PUF"
                          : cohortClarity.pufDatasetType === "AIR_AMBULANCE"
                          ? "Air Ambulance PUF"
                          : cohortClarity.pufDatasetType ?? "QPA & Payment Offers"}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">CMS Publication Release: </span>
                      <span className="font-semibold text-slate-800">
                        {cohortClarity.pufPublicationRelease ?? "Unspecified"}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">Service Years Covered: </span>
                      <span className="font-semibold text-slate-800">
                        {cohortClarity.pufServiceYears.length > 0
                          ? cohortClarity.pufServiceYears.join(", ")
                          : "Not Supplied in Dataset"}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">POS Scope: </span>
                      <span className="font-semibold text-slate-800">
                        {cohortClarity.pufRequestedPlaceOfService
                          ? `Requested ${cohortClarity.pufRequestedPlaceOfService} -> Used ${cohortClarity.pufActualPosScope ?? "ALL"}`
                          : cohortClarity.pufActualPosScope ?? "ALL"}
                      </span>
                    </div>
                    <div className="sm:col-span-2">
                      <span className="text-slate-500">Total Matching PUF Records: </span>
                      <span className="font-semibold text-slate-800">
                        {cohortClarity.pufMatchingRecordCount !== null
                          ? `${cohortClarity.pufMatchingRecordCount.toLocaleString()} records`
                          : "Complete Population"}
                      </span>
                    </div>
                    {cohortClarity.pufSupportsDollarScoring ? (
                    <div className="sm:col-span-2 grid gap-2 sm:grid-cols-3">
                      <div className="rounded border border-slate-200 bg-white p-2">
                        <div className="text-[10px] font-semibold text-slate-700">
                          Initial Paid Coverage
                        </div>
                        <div className="mt-0.5 font-semibold text-slate-900">
                          {formatMetricCoverage(
                            cohortClarity.pufValidInitialPaidCount,
                            cohortClarity.pufSuppressedInitialPaidCount,
                            cohortClarity.pufInvalidInitialPaidCount
                          )}
                        </div>
                      </div>
                      <div className="rounded border border-slate-200 bg-white p-2">
                        <div className="text-[10px] font-semibold text-slate-700">
                          QPA Coverage
                        </div>
                        <div className="mt-0.5 font-semibold text-slate-900">
                          {formatMetricCoverage(
                            cohortClarity.pufValidQpaCount,
                            cohortClarity.pufSuppressedQpaCount,
                            cohortClarity.pufInvalidQpaCount
                          )}
                        </div>
                      </div>
                      <div className="rounded border border-slate-200 bg-white p-2">
                        <div className="text-[10px] font-semibold text-slate-700">
                          Prevailing Offer Coverage
                        </div>
                        <div className="mt-0.5 font-semibold text-slate-900">
                          {formatMetricCoverage(
                            cohortClarity.pufValidPrevailingOfferCount,
                            cohortClarity.pufSuppressedPrevailingOfferCount,
                            cohortClarity.pufInvalidPrevailingOfferCount
                          )}
                        </div>
                      </div>
                    </div>
                      ) : (
                      <div className="sm:col-span-2 grid gap-2 sm:grid-cols-3">
                        <div className="rounded border border-slate-200 bg-white p-2">
                          <div className="text-[10px] font-semibold text-slate-700">
                            QPA % of Median QPA
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-600">
                            {formatMetricCoverage(
                              cohortClarity.pufValidQpaPctOfMedianCount,
                              cohortClarity.pufSuppressedQpaPctOfMedianCount,
                              cohortClarity.pufInvalidQpaPctOfMedianCount
                            )}
                          </div>
                        </div>
                        <div className="rounded border border-slate-200 bg-white p-2">
                          <div className="text-[10px] font-semibold text-slate-700">
                            Prevailing Offer % of QPA
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-600">
                            {formatMetricCoverage(
                              cohortClarity.pufValidPrevailingOfferPctOfQpaCount,
                              cohortClarity.pufSuppressedPrevailingOfferPctOfQpaCount,
                              cohortClarity.pufInvalidPrevailingOfferPctOfQpaCount
                            )}
                          </div>
                        </div>
                        <div className="rounded border border-slate-200 bg-white p-2">
                          <div className="text-[10px] font-semibold text-slate-700">
                            Provider-Favored Outcomes
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-600">
                            {cohortClarity.pufProviderFavoredCount === null
                              ? "Outcome count not supplied"
                              : `${cohortClarity.pufProviderFavoredCount.toLocaleString()} of ${
                                  cohortClarity.pufMatchingRecordCount === null
                                    ? "an unspecified number of"
                                    : cohortClarity.pufMatchingRecordCount.toLocaleString()
                                } matching records`}
                          </div>
                        </div>
                        <p className="text-[11px] text-slate-600 sm:col-span-3">
                          Dollar Initial Paid, QPA, and offer amounts are not published
                          by this dataset; they are not treated as zero or suppressed.
                        </p>
                      </div>
                      )}
                    {cohortClarity.pufSelectionReason && (
                      <div className="sm:col-span-2 text-slate-600">
                        <strong>
                          {cohortClarity.actualBenchmarkSource === "EXTERNAL_CMS_PUF"
                            ? "Selection Basis:"
                            : "Dataset Retrieval Basis:"}
                        </strong>{" "}
                        {cohortClarity.pufSelectionReason}
                      </div>
                    )}
                    {cohortClarity.pufFallbackApplied &&
                      cohortClarity.pufFallbackReason && (
                        <div className="sm:col-span-2 text-amber-800">
                          <strong>POS Fallback Applied:</strong>{" "}
                          {cohortClarity.pufFallbackReason}
                        </div>
                      )}
                  </dl>
                )}
              </div>

              {/* Neutral External CMS PUF Reliability / Coverage & Limitations Notice */}
              {cohortClarity.hasExternalPufContext &&
                cohortClarity.pufReliabilityStatus === "LOW_SAMPLE" && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-[11px] text-amber-950 space-y-1">
                    <div className="flex items-center gap-1.5 font-semibold">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                      <span>
                        Reference metadata reports a low sample classification
                      </span>
                    </div>
                    {cohortClarity.pufReliabilityExplanation && (
                      <p>{cohortClarity.pufReliabilityExplanation}</p>
                    )}
                  </div>
                )}

              {cohortClarity.hasExternalPufContext &&
                cohortClarity.pufReliabilityStatus !== "LOW_SAMPLE" &&
                (cohortClarity.pufReliabilityExplanation ||
                  cohortClarity.pufLimitations.length > 0 ||
                  cohortClarity.pufBroaderScopeReference) && (
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-700 space-y-1">
                    <div className="flex items-center gap-1.5 font-semibold text-slate-800">
                      <Info className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                      <span>External Reference Sample Coverage &amp; Limitations</span>
                    </div>
                    {cohortClarity.pufReliabilityExplanation && (
                      <p>{cohortClarity.pufReliabilityExplanation}</p>
                    )}
                    {cohortClarity.pufLimitations.length > 0 && (
                      <ul className="list-disc pl-4 space-y-0.5 text-slate-600">
                        {cohortClarity.pufLimitations.map((lim, idx) => (
                          <li key={idx}>{lim}</li>
                        ))}
                      </ul>
                    )}
                    {cohortClarity.pufBroaderScopeReference && (
                      <p className="text-slate-700">
                        <strong>Broader All-POS Reference Context:</strong>{" "}
                        {cohortClarity.pufBroaderScopeReference.note}{" "}
                        {typeof cohortClarity.pufBroaderScopeReference
                          .initial_paid_median === "number" && (
                          <span>
                            (All-POS Initial Paid Median:{" "}
                            {formatMoney(
                              cohortClarity.pufBroaderScopeReference
                                .initial_paid_median,
                              pufCurrency
                            )}
                            )
                          </span>
                        )}
                      </p>
                    )}
                  </div>
                )}

              {cohortClarity.isUsingExternalPuf &&
                cohortClarity.pufSupportsDollarScoring &&
                (cohortClarity.pufInitialPaidMedian !== null ||
                  cohortClarity.pufQpaMedian !== null ||
                  cohortClarity.pufPrevailingOfferMedian !== null) && (
                  <div className="grid grid-cols-1 gap-2 rounded-lg border border-sky-200 bg-sky-50/50 p-2.5 sm:grid-cols-3">
                    <div className="space-y-0.5">
                      <div className="text-[11px] text-slate-500">
                        PUF Initial Paid Median
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufInitialPaidMedian !== null
                          ? formatMoney(
                              cohortClarity.pufInitialPaidMedian,
                              pufCurrency
                            )
                          : "Unavailable"}
                      </div>
                      {cohortClarity.pufValidInitialPaidCount !== null && (
                        <div className="text-[10px] text-slate-600">
                          {formatMetricCoverage(
                            cohortClarity.pufValidInitialPaidCount,
                            cohortClarity.pufSuppressedInitialPaidCount,
                            cohortClarity.pufInvalidInitialPaidCount
                          )}
                          {cohortClarity.pufMatchingRecordCount !== null
                            ? ` (of ${cohortClarity.pufMatchingRecordCount.toLocaleString()} matching)`
                            : ""}
                        </div>
                      )}
                    </div>
                    <div className="space-y-0.5">
                      <div className="text-[11px] text-slate-500">
                        PUF QPA Median
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufQpaMedian !== null
                          ? formatMoney(cohortClarity.pufQpaMedian, pufCurrency)
                          : "Unavailable"}
                      </div>
                      {cohortClarity.pufValidQpaCount !== null && (
                        <div className="text-[10px] text-slate-600">
                          {formatMetricCoverage(
                            cohortClarity.pufValidQpaCount,
                            cohortClarity.pufSuppressedQpaCount,
                            cohortClarity.pufInvalidQpaCount
                          )}
                          {cohortClarity.pufMatchingRecordCount !== null
                            ? ` (of ${cohortClarity.pufMatchingRecordCount.toLocaleString()} matching)`
                            : ""}
                        </div>
                      )}
                    </div>
                    <div className="space-y-0.5">
                      <div className="text-[11px] text-slate-500">
                        PUF Prevailing Offer Median
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufPrevailingOfferMedian !== null
                          ? formatMoney(
                              cohortClarity.pufPrevailingOfferMedian,
                              pufCurrency
                            )
                          : "Unavailable"}
                      </div>
                      {cohortClarity.pufValidPrevailingOfferCount !== null && (
                        <div className="text-[10px] text-slate-600">
                          {formatMetricCoverage(
                            cohortClarity.pufValidPrevailingOfferCount,
                            cohortClarity.pufSuppressedPrevailingOfferCount,
                            cohortClarity.pufInvalidPrevailingOfferCount
                          )}
                          {cohortClarity.pufMatchingRecordCount !== null
                            ? ` (of ${cohortClarity.pufMatchingRecordCount.toLocaleString()} matching)`
                            : ""}
                        </div>
                      )}
                    </div>
                  </div>
                )}

              {cohortClarity.isUsingExternalPuf &&
                !cohortClarity.pufSupportsDollarScoring && (
                  <div className="grid grid-cols-1 gap-2 rounded-lg border border-sky-200 bg-sky-50/50 p-2.5 sm:grid-cols-3">
                    <div>
                      <div className="text-[11px] text-slate-500">
                        QPA % of Median QPA
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufQpaPctOfMedian !== null
                          ? `${(cohortClarity.pufQpaPctOfMedian * 100).toFixed(1)}%`
                          : "Unavailable"}
                      </div>
                      <div className="text-[10px] text-slate-600">
                        {formatMetricCoverage(
                          cohortClarity.pufValidQpaPctOfMedianCount,
                          cohortClarity.pufSuppressedQpaPctOfMedianCount,
                          cohortClarity.pufInvalidQpaPctOfMedianCount
                        )}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">
                        Prevailing Offer % of QPA
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufPrevailingOfferPctOfQpa !== null
                          ? `${(cohortClarity.pufPrevailingOfferPctOfQpa * 100).toFixed(1)}%`
                          : "Unavailable"}
                      </div>
                      <div className="text-[10px] text-slate-600">
                        {formatMetricCoverage(
                          cohortClarity.pufValidPrevailingOfferPctOfQpaCount,
                          cohortClarity.pufSuppressedPrevailingOfferPctOfQpaCount,
                          cohortClarity.pufInvalidPrevailingOfferPctOfQpaCount
                        )}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">
                        Provider Win Rate
                      </div>
                      <div className="font-semibold text-slate-900">
                        {cohortClarity.pufProviderFavoredRate !== null
                          ? `${(cohortClarity.pufProviderFavoredRate * 100).toFixed(1)}%`
                          : "Unavailable"}
                      </div>
                      <div className="text-[10px] text-slate-600">
                        {cohortClarity.pufProviderFavoredCount === null
                          ? "Outcome count not supplied"
                          : `${cohortClarity.pufProviderFavoredCount.toLocaleString()} provider-favored outcomes`}
                      </div>
                    </div>
                  </div>
                )}

              <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
                <div>
                  <div className="font-semibold text-slate-800">Internal MAD Metric Baselines</div>
                  <div className="text-[10px] text-slate-500">Internal historical cohort statistics. Modified Z-scores are not probabilities. CMS PUF evidence is reported separately above.</div>
                </div>
                <MadMetricBaselineTable
                  baselines={anomaly.metric_baselines ?? {}}
                  currency={currency}
                  title="Claim-level metrics"
                />
                {(anomaly.line_results ?? []).map((lineResult) => (
                  <MadMetricBaselineTable
                    key={lineResult.line_number}
                    baselines={lineResult.metric_baselines ?? {}}
                    currency={currency}
                    title={`Service line ${lineResult.line_number}`}
                  />
                ))}
                {Object.values(anomaly.metric_baselines ?? {}).every((baseline) =>
                  baseline.cohort_type === "CMS_PUF_BENCHMARK" ||
                  baseline.decision === "NOT_EVALUATED" ||
                  (baseline.decision !== "ANOMALY" && baseline.decision !== "NO_ANOMALY")
                ) && (anomaly.line_results ?? []).every((lineResult) =>
                  Object.values(lineResult.metric_baselines ?? {}).every((baseline) =>
                    baseline.cohort_type === "CMS_PUF_BENCHMARK" ||
                    baseline.decision === "NOT_EVALUATED" ||
                    (baseline.decision !== "ANOMALY" && baseline.decision !== "NO_ANOMALY")
                  )
                ) && (
                  <div className="text-[11px] text-slate-500">No evaluated internal MAD metrics are available for this result.</div>
                )}
              </div>

              {cohortProvenanceUnits.length > 0 && (
                <div className="space-y-2 rounded-lg border border-indigo-100 bg-indigo-50/40 p-3">
                  <div className="font-semibold text-slate-800">Cohort Reproducibility</div>
                  {cohortProvenanceUnits.map((unit, idx) => {
                    const metricCounts = unit.metric_valid_observation_counts ?? {};
                    const fingerprint = unit.cohort_fingerprint;
                    return (
                      <div key={`${unit.cohort_type ?? "cohort"}-${idx}`} className="space-y-1 text-[11px] text-slate-700">
                        {cohortProvenanceUnits.length > 1 && <div className="font-semibold">Service line {idx + 1}</div>}
                        <div>
                          Selected cohort: {unit.cohort_type ?? unit.selection_method ?? "Not recorded"}
                          {unit.unique_peer_claim_count !== null && unit.unique_peer_claim_count !== undefined
                            ? ` · ${unit.unique_peer_claim_count} unique claims`
                            : " · unique claim count not applicable"}
                          {unit.currency ? ` · ${unit.currency}` : " · currency unavailable"}
                        </div>
                        {unit.peer_financial_evidence_source && (
                          <div>Peer evidence source: {unit.peer_financial_evidence_source}</div>
                        )}
                        {unit.matching_service_line_count !== null && unit.matching_service_line_count !== undefined && (
                          <div>Matching service lines: {unit.matching_service_line_count}</div>
                        )}
                        {Object.keys(metricCounts).length > 0 && (
                          <div>Valid metric observations: {Object.entries(metricCounts).map(([metric, count]) => `${metric} ${count}`).join(" · ")}</div>
                        )}
                        {unit.fallback_reason && <div>Fallback: {unit.fallback_reason}</div>}
                        {unit.cohort_selection_timestamp && (
                          <div>Baseline timestamp: {formatTimestamp(unit.cohort_selection_timestamp)}</div>
                        )}
                        {fingerprint && (
                          <div>Audit fingerprint: <span className="font-mono">{fingerprint.slice(0, 16)}</span></div>
                        )}
                      </div>
                    );
                  })}
                  {Object.keys(anomaly.payment_evidence_provenance ?? {}).length > 0 && (
                    <div className="border-t border-indigo-100 pt-1 text-[11px] text-slate-700">
                      Payment evidence: {String(anomaly.payment_evidence_provenance?.selected_evidence_source ?? "Not recorded")}
                      {anomaly.payment_evidence_provenance?.calculation_reliability
                        ? ` · ${String(anomaly.payment_evidence_provenance?.calculation_reliability)}`
                        : ""}
                    </div>
                  )}
                </div>
              )}

              {/* Per-Line Anomaly Breakdown (distinct from Claim-Level Decision) */}
              {cohortClarity.lineResults.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-semibold text-slate-800">
                    Per-Line Anomaly Assessment ({cohortClarity.evaluatedLineCount}/
                    {cohortClarity.totalLineCount} lines evaluated)
                  </div>
                  <div className="overflow-x-auto rounded-lg border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-[11px]">
                      <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                        <tr>
                          <th className="px-2.5 py-1.5">Line</th>
                          <th className="px-2.5 py-1.5">CPT / POS</th>
                          <th className="px-2.5 py-1.5">Line Paid</th>
                          <th className="px-2.5 py-1.5">Payment Evidence</th>
                          <th className="px-2.5 py-1.5">Status</th>
                          <th className="px-2.5 py-1.5">Score</th>
                          <th className="px-2.5 py-1.5">Cohort / Reason</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {cohortClarity.lineResults.map((lr) => (
                          <tr key={lr.line_number}>
                            <td className="px-2.5 py-1.5 font-medium">
                              #{lr.line_number}
                            </td>
                            <td className="px-2.5 py-1.5">
                              {lr.service_code ?? "—"} / {lr.place_of_service ?? "Any"}
                            </td>
                            <td className="px-2.5 py-1.5">
                              {lr.paid_amount !== null
                                ? formatMoney(lr.paid_amount, currency)
                                : "Not Attributed"}
                            </td>
                            <td className="px-2.5 py-1.5">
                              {String(lr.payment_evidence_provenance?.selected_evidence_source ?? "Not recorded")}
                            </td>
                            <td className="px-2.5 py-1.5">
                              <StatusBadge
                                value={
                                  lr.evaluation_status === "EVALUATED"
                                    ? lr.severity
                                    : "NOT_EVALUATED"
                                }
                              />
                            </td>
                            <td className="px-2.5 py-1.5 font-mono">
                              {lr.evaluation_status === "EVALUATED" &&
                              lr.anomaly_score !== null
                                ? lr.anomaly_score.toFixed(2)
                                : "—"}
                            </td>
                            <td className="px-2.5 py-1.5 text-slate-600">
                              {lr.evaluation_status === "EVALUATED"
                                ? developerMode
                                  ? `${lr.cohort_key} (N=${lr.cohort_size})`
                                  : `${getBusinessStatusMeta(lr.detection_method).label} (N=${lr.cohort_size})`
                                : lr.not_evaluated_reason ??
                                  (developerMode ? lr.cohort_key : "Not Evaluated")}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {!cohortClarity.isEvaluated && (
                <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[11px] text-amber-950">
                  <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                  <div>
                    <div className="font-semibold">
                      Payment Deviation Not Evaluated (
                      {cohortClarity.notEvaluatedReason ?? "Insufficient inputs"})
                    </div>
                    {cohortClarity.missingPaidNotice && (
                      <p className="mt-0.5">{cohortClarity.missingPaidNotice}</p>
                    )}
                  </div>
                </div>
              )}

              {cohortClarity.isEvaluated &&
                (cohortClarity.evaluatedMetrics.length > 0 ||
                  cohortClarity.unevaluatedMetrics.length > 0) && (
                  <div className="rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 text-[11px] text-slate-600">
                    {cohortClarity.evaluatedMetrics.length > 0 && (
                      <div>
                        <strong>Evaluated Metrics:</strong>{" "}
                        {cohortClarity.evaluatedMetrics.join(", ")}
                      </div>
                    )}
                    {cohortClarity.unevaluatedMetrics.length > 0 && (
                      <div className="mt-0.5">
                        <strong>Not Evaluated:</strong>{" "}
                        {cohortClarity.unevaluatedMetrics.join(", ")}
                      </div>
                    )}
                  </div>
                )}

              {cohortClarity.isEvaluated ? (
                anomaly.contributing_factors.length > 0 ? (
                  <div className="space-y-2">
                    <div className="font-semibold text-slate-800">
                      Supporting Evidence
                    </div>
                    {anomaly.contributing_factors.map((factor, idx) => (
                      <div
                        key={`${factor.feature_name}-${idx}`}
                        className="rounded-lg border border-slate-200 bg-slate-50 p-2.5"
                      >
                        <div className="font-semibold text-slate-900">
                          {factor.feature_name.replace(/_/g, " ")} (
                          {factor.direction.toLowerCase().replace(/_/g, " ")})
                        </div>
                        <p className="mt-0.5 text-slate-600">{factor.explanation}</p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-slate-600">
                    {cohortClarity.decisionLabel === "Anomaly Detected"
                      ? "An anomaly was flagged, but no supporting factor details were returned."
                      : "No anomaly was detected by this evaluation. This does not confirm that the payment is correct."}
                  </p>
                )
              ) : null}

              <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-slate-800">
                    Experimental ML Evaluation
                  </div>
                  {mlResults.length > 0 && (
                    <StatusBadge value={mlResults[0].result_status}>
                      {experimentalMlStatusLabel(mlResults[0].result_status)}
                    </StatusBadge>
                  )}
                </div>
                <p className="text-[11px] text-slate-600">
                  Experimental ML is not part of standard production A02 decisions.
                  Its status is separate from the MAD-based anomaly result above.
                </p>
                {mlResults.length === 0 ? (
                  <p className="text-[11px] text-slate-600">
                    No ML result is reported in this analysis version; no ML evaluation
                    is implied.
                  </p>
                ) : (
                  <ul className="space-y-1.5">
                    {mlResults.map((item, index) => (
                      <li
                        key={`${item.scope}-${item.line_number ?? "claim"}-${index}`}
                        className="flex flex-wrap items-center justify-between gap-2 rounded bg-white px-2.5 py-2 text-[11px]"
                      >
                        <span className="text-slate-700">
                          {item.scope === "SERVICE_LINE" && item.line_number
                            ? `Service line ${item.line_number}`
                            : item.scope === "CLAIM"
                            ? "Claim-level"
                            : "Unattributed"}
                        </span>
                        <span className="font-medium text-slate-800">
                          {experimentalMlStatusLabel(item.result_status)}
                          {item.result_status === "EVALUATED" &&
                            item.anomaly_score !== null &&
                            item.anomaly_score !== undefined
                            ? ` · score ${item.anomaly_score.toFixed(2)} (not a probability)`
                            : ""}
                        </span>
                        {developerMode && item.reason && (
                          <span className="w-full text-slate-500">{item.reason}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">
              No anomaly evaluation result is available for this analysis version.
            </p>
          )}
        </section>
      </div>

      {/* G. Warnings and Recommendations */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-base font-bold text-[#16325b]">
              G. Warnings &amp; Analytical Notices
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Organized by financial completeness, remittance reconciliation,
              segmentation limitations, and anomaly benchmark limitations.
            </p>
          </div>
          <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-700">
            {deduplicatedWarningCount} unique item
            {deduplicatedWarningCount === 1 ? "" : "s"}
          </span>
        </div>

        {deduplicatedWarningCount === 0 ? (
          <div className="mt-4 flex items-center gap-2 text-xs text-emerald-700">
            <CheckCircle2 className="h-4 w-4" />
            <span>
              No missing data, remittance, segmentation, or anomaly warnings were
              flagged.
            </span>
          </div>
        ) : (
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {warningGroups.map((group) => (
              <div
                key={group.key}
                className="flex flex-col rounded-lg border border-slate-200 bg-slate-50/60 p-3.5"
              >
                <div className="flex items-start justify-between gap-2 border-b border-slate-200/80 pb-2">
                  <div>
                    <div className="text-xs font-bold text-[#16325b]">
                      {group.code}. {group.title}
                    </div>
                    <p className="mt-0.5 text-[11px] leading-snug text-slate-500">
                      {group.subtitle}
                    </p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      group.items.length > 0
                        ? "bg-amber-100 text-amber-800"
                        : "bg-emerald-100 text-emerald-800"
                    }`}
                  >
                    {group.items.length > 0
                      ? `${group.items.length} notice${group.items.length === 1 ? "" : "s"}`
                      : "Clear"}
                  </span>
                </div>

                {group.items.length === 0 ? (
                  <p className="mt-3 text-xs text-slate-500">
                    No issues reported in this category.
                  </p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {group.items.map((item, idx) => (
                      <li
                        key={item.identity ?? `${group.key}-${idx}`}
                        className="rounded-md border border-slate-200 bg-white p-2.5 text-xs shadow-2xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-start gap-1.5 text-slate-800">
                            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                            <span className="leading-snug">{item.businessSummary}</span>
                          </div>
                        </div>
                        <div className="mt-1.5 flex items-center justify-between gap-2">
                          <StatusBadge value={item.badgeLabel} tone={item.tone}>
                            {item.badgeLabel}
                          </StatusBadge>
                        </div>
                        {(item.evidenceSource || item.affectedMetric || item.financialImpact || item.recommendedAction) && (
                          <dl className="mt-2 space-y-1 border-t border-slate-100 pt-2 text-[11px] text-slate-600">
                            {item.evidenceSource && <div><dt className="inline font-semibold">Evidence: </dt><dd className="inline">{item.evidenceSource}</dd></div>}
                            {item.affectedMetric && <div><dt className="inline font-semibold">Metric: </dt><dd className="inline">{item.affectedMetric}</dd></div>}
                            {item.financialImpact && <div><dt className="inline font-semibold">Impact: </dt><dd className="inline">{item.financialImpact}</dd></div>}
                            {item.recommendedAction && <div><dt className="inline font-semibold">Suggested action: </dt><dd className="inline">{item.recommendedAction}</dd></div>}
                          </dl>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </div>
        )}

        <p className="mt-4 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
          Note: Claim Analysis evaluates financial metrics, consistency, remittance
          reconciliation, and statistical variance. It does not determine Federal IDR
          eligibility or constitute a final underpayment finding.
        </p>
      </section>

      {developerMode && (
        <section className="rounded-xl border border-indigo-200 bg-slate-900 p-5 text-slate-100 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-700 pb-3">
            <div>
              <h3 className="text-sm font-bold text-white">
                Developer &amp; Technical Diagnostics
              </h3>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Internal database identifiers, benchmark cohort keys, release files,
                and snapshot metadata exposed only in Developer Mode.
              </p>
            </div>
            <span className="rounded-full bg-indigo-500/20 px-2.5 py-0.5 text-[10px] font-semibold text-indigo-200">
              Developer Mode Active
            </span>
          </div>

          <dl className="mt-4 grid gap-3 font-mono text-[11px] sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-slate-400">analysis_id</dt>
              <dd className="mt-0.5 break-all text-slate-100">{record.analysis_id}</dd>
            </div>
            <div>
              <dt className="text-slate-400">source_type / source_id</dt>
              <dd className="mt-0.5 break-all text-slate-100">
                {record.source_type} / {record.source_id}
              </dd>
            </div>
            <div>
              <dt className="text-slate-400">dispute_id</dt>
              <dd className="mt-0.5 break-all text-slate-100">
                {record.dispute_id ?? "null"}
              </dd>
            </div>
            <div>
              <dt className="text-slate-400">source_snapshot_hash</dt>
              <dd className="mt-0.5 break-all text-slate-100">
                {record.source_snapshot_hash}
              </dd>
            </div>
            {anomaly && cohortClarity && (
              <>
                <div>
                  <dt className="text-slate-400">actual_benchmark_source</dt>
                  <dd className="mt-0.5 text-slate-100">
                    {cohortClarity.actualBenchmarkSource} ({anomaly.detection_method})
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">cohort_key</dt>
                  <dd className="mt-0.5 break-all text-slate-100">
                    {anomaly.cohort_key}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">external_benchmark_selection</dt>
                  <dd className="mt-0.5 text-slate-100">
                    {cohortClarity.externalBenchmarkSelection ?? "null"}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">
                    evaluation_scope / line_attribution_status
                  </dt>
                  <dd className="mt-0.5 text-slate-100">
                    {cohortClarity.evaluationScope} /{" "}
                    {cohortClarity.lineAttributionStatus}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">model_version</dt>
                  <dd className="mt-0.5 text-slate-100">{anomaly.model_version}</dd>
                </div>
                {cohortClarity.pufDatasetVersion && (
                  <div>
                    <dt className="text-slate-400">puf_dataset_version</dt>
                    <dd className="mt-0.5 text-slate-100">
                      {cohortClarity.pufDatasetVersion}
                    </dd>
                  </div>
                )}
                {cohortClarity.pufSamplingMethodology && (
                  <div>
                    <dt className="text-slate-400">sampling_methodology</dt>
                    <dd className="mt-0.5 text-slate-100">
                      {cohortClarity.pufSamplingMethodology}
                    </dd>
                  </div>
                )}
                {cohortClarity.pufSourceFileNames.length > 0 && (
                  <div className="sm:col-span-2 lg:col-span-3">
                    <dt className="text-slate-400">source_file_names</dt>
                    <dd className="mt-0.5 break-all text-slate-100">
                      {cohortClarity.pufSourceFileNames.join(", ")}
                    </dd>
                  </div>
                )}
                {cohortClarity.pufAlternativeDatasetsAvailable.length > 0 && (
                  <div className="sm:col-span-2 lg:col-span-3">
                    <dt className="text-slate-400">alternative_datasets_available</dt>
                    <dd className="mt-0.5 text-slate-100">
                      {cohortClarity.pufAlternativeDatasetsAvailable.join(", ")}
                    </dd>
                  </div>
                )}
              </>
            )}
          </dl>
        </section>
      )}
    </div>
  );
}
