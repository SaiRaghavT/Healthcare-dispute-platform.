import {
  ChevronDown,
  ChevronRight,
  Info,
  Scale,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
import { MetricCard } from "../../components/common/MetricCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import type {
  UnderpaymentAssessmentDetailResponse,
} from "../../types/providerPreidr";
import { formatMoney, formatTimestamp, maskIdentifier } from "../../utils/format";

export interface UnderpaymentAssessmentViewProps {
  assessment: UnderpaymentAssessmentDetailResponse;
  maskSensitiveRefs?: boolean;
  developerMode?: boolean;
  onOpenHistory?: () => void;
}

export function UnderpaymentAssessmentView({
  assessment,
  maskSensitiveRefs = true,
  developerMode = false,
  onOpenHistory,
}: UnderpaymentAssessmentViewProps) {
  const [expandedFindings, setExpandedFindings] = useState<Record<string, boolean>>({});

  const toggleFinding = (id: string) => {
    setExpandedFindings((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const findings = assessment.findings ?? [];
  const currency = assessment.currency ?? "USD";
  const potentialUnderpaymentCount =
    assessment.finding_counts?.POTENTIAL_UNDERPAYMENT ??
    findings.filter((f) => f.finding_type === "POTENTIAL_UNDERPAYMENT").length;
  const varianceCount =
    assessment.finding_counts?.PAYMENT_VARIANCE ??
    findings.filter((f) => f.finding_type === "PAYMENT_VARIANCE").length;
  const insufficientCount =
    assessment.finding_counts?.INSUFFICIENT_EVIDENCE ??
    findings.filter((f) => f.finding_type === "INSUFFICIENT_EVIDENCE").length;

  return (
    <div className="space-y-5" aria-label="Underpayment Assessment Results">
      {/* SECTION A: Assessment Overview */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#16325b] text-white">
              <Scale className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h3 className="text-base font-bold text-[#16325b]">
                  Underpayment Assessment v{assessment.assessment_version}
                </h3>
                {assessment.is_latest && (
                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-emerald-800">
                    Latest Version
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-500">
                Assessed at {formatTimestamp(assessment.assessed_at || assessment.created_at)}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <StatusBadge
              value={assessment.assessment_status}
              tone={
                assessment.assessment_status === "COMPLETED"
                  ? "emerald"
                  : assessment.assessment_status === "PARTIAL"
                    ? "amber"
                    : "rose"
              }
            />
            {onOpenHistory && (
              <button
                type="button"
                onClick={onOpenHistory}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Version History
              </button>
            )}
          </div>
        </div>

        <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs">
          <div>
            <dt className="text-slate-500">Assessment ID</dt>
            <dd className="font-mono text-slate-800">
              {developerMode ? maskIdentifier(assessment.assessment_id, maskSensitiveRefs) : "Verified Assessment"}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Source A02 Analysis</dt>
            <dd className="font-semibold text-slate-900">
              Version {assessment.analysis_version}{" "}
              <span className="font-mono text-slate-500 font-normal">
                ({developerMode ? maskIdentifier(assessment.analysis_id, maskSensitiveRefs) : "Snapshot Ref"})
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Source Snapshot Integrity</dt>
            <dd className="flex items-center gap-1 font-mono text-[11px] text-emerald-800">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
              <span>
                {assessment.source_snapshot_hash
                  ? `${assessment.source_snapshot_hash.slice(0, 12)}…`
                  : "Verified Digest"}
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Federal IDR Scope</dt>
            <dd className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-600">
              <Info className="h-3.5 w-3.5 text-slate-400" />
              <span>Not Assessed (Owned by A05)</span>
            </dd>
          </div>
        </dl>

        {assessment.summary && (
          <div className="mt-4 rounded-lg border border-blue-100 bg-blue-50/50 p-3.5 text-xs text-slate-700 leading-relaxed">
            <span className="font-semibold text-[#16325b]">Summary: </span>
            {assessment.summary}
          </div>
        )}
      </section>

      {/* SECTION B: Financial Summary Metrics */}
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          label="Total Potential Underpayment"
          value={formatMoney(assessment.total_potential_underpayment, currency)}
          hint="Net contractual allowed minus paid"
          accent="navy"
        />
        <MetricCard
          label="Contractual Underpayments"
          value={potentialUnderpaymentCount}
          hint="Line items below benchmark rate"
          accent="rose"
        />
        <MetricCard
          label="Payment Variances"
          value={varianceCount}
          hint="Allowed vs paid discrepancies"
          accent="amber"
        />
        <MetricCard
          label="Insufficient Evidence"
          value={insufficientCount}
          hint="Lines lacking verified rate"
        />
      </section>

      {/* SECTION C: Line-Level Findings Table */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h4 className="text-sm font-bold text-[#16325b]">
              Underpayment Findings by Service Line
            </h4>
            <p className="text-xs text-slate-500">
              Deterministic line-by-line comparison against contractual benchmarks
            </p>
          </div>
          <span className="text-xs font-semibold text-slate-600">
            {findings.length} total finding(s)
          </span>
        </div>

        {findings.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500">
            No line-level underpayment findings recorded in this assessment.
          </div>
        ) : (
          <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-xs">
              <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                <tr>
                  <th className="px-3 py-2.5">Line</th>
                  <th className="px-3 py-2.5">Finding Category</th>
                  <th className="px-3 py-2.5">Confidence</th>
                  <th className="px-3 py-2.5 text-right">Contract Allowed</th>
                  <th className="px-3 py-2.5 text-right">Actual Allowed</th>
                  <th className="px-3 py-2.5 text-right">Actual Paid</th>
                  <th className="px-3 py-2.5 text-right font-bold text-slate-900">
                    Potential Underpayment
                  </th>
                  <th className="px-3 py-2.5 text-center">Review</th>
                  <th className="px-2 py-2.5 w-8"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {findings.map((finding) => {
                  const key = finding.finding_id;
                  const isExpanded = Boolean(expandedFindings[key]);
                  const fCurr = finding.currency ?? currency;
                  const hasUnderpayment =
                    finding.potential_underpayment_amount !== null &&
                    finding.potential_underpayment_amount !== undefined &&
                    Number(finding.potential_underpayment_amount) > 0;

                  return (
                    <tr
                      key={key}
                      className={`hover:bg-slate-50/80 transition-colors ${isExpanded ? "bg-slate-50/50" : ""
                        }`}
                    >
                      <td className="px-3 py-2.5 font-semibold text-slate-900">
                        {finding.line_number !== null ? `#${finding.line_number}` : "Claim"}
                      </td>
                      <td className="px-3 py-2.5">
                        <StatusBadge
                          value={finding.finding_type}
                          tone={
                            finding.finding_type === "POTENTIAL_UNDERPAYMENT"
                              ? "rose"
                              : finding.finding_type === "PAYMENT_VARIANCE"
                                ? "amber"
                                : "slate"
                          }
                        />
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold ${finding.evidence_confidence === "HIGH"
                              ? "bg-emerald-100 text-emerald-800"
                              : finding.evidence_confidence === "MEDIUM"
                                ? "bg-amber-100 text-amber-800"
                                : "bg-slate-100 text-slate-700"
                            }`}
                        >
                          {finding.evidence_confidence}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-slate-700">
                        {formatMoney(finding.expected_allowed_amount, fCurr)}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-slate-700">
                        {formatMoney(finding.actual_allowed_amount, fCurr)}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono text-slate-700">
                        {formatMoney(finding.actual_paid_amount, fCurr)}
                      </td>
                      <td
                        className={`px-3 py-2.5 text-right font-mono font-bold ${hasUnderpayment ? "text-rose-700" : "text-slate-800"
                          }`}
                      >
                        {formatMoney(finding.potential_underpayment_amount, fCurr)}
                      </td>
                      <td className="px-3 py-2.5 text-center">
                        {finding.requires_human_review ? (
                          <span className="inline-block rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                            Required
                          </span>
                        ) : (
                          <span className="inline-block rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                            Auto
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-2.5 text-center">
                        <button
                          type="button"
                          onClick={() => toggleFinding(key)}
                          className="text-slate-400 hover:text-slate-600"
                          aria-label={isExpanded ? "Collapse finding details" : "Expand finding details"}
                        >
                          {isExpanded ? (
                            <ChevronDown className="h-4 w-4" />
                          ) : (
                            <ChevronRight className="h-4 w-4" />
                          )}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {/* Expanded Finding Detail Explanations */}
        {findings.some((f) => expandedFindings[f.finding_id]) && (
          <div className="mt-3 space-y-2">
            {findings
              .filter((f) => expandedFindings[f.finding_id])
              .map((f) => (
                <div
                  key={`detail-${f.finding_id}`}
                  className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                >
                  <div className="flex items-center justify-between font-semibold text-slate-900">
                    <span>
                      Line {f.line_number ?? "Claim"} Finding Detail: {f.finding_type}
                    </span>
                    {f.benchmark_id && (
                      <span className="font-mono text-[11px] text-slate-500 font-normal">
                        Benchmark: {developerMode ? maskIdentifier(f.benchmark_id, maskSensitiveRefs) : "Verified Rate"}{" "}
                        (v{f.benchmark_version})
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-slate-700 leading-relaxed">{f.explanation}</p>
                </div>
              ))}
          </div>
        )}
      </section>

      {/* SECTION D & E: Reference Signals & Benchmarks Disclaimer */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-center gap-2 border-b border-slate-100 pb-3">
          <Info className="h-4 w-4 text-[#16325b]" />
          <h4 className="text-sm font-bold text-[#16325b]">
            Contractual Benchmarks vs Reference Signals
          </h4>
        </div>

        <div className="mt-3 space-y-3 text-xs text-slate-600 leading-relaxed">
          <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-amber-950">
            <strong>Mandatory Evidence Distinction:</strong>
            <p className="mt-0.5">
              Contractual underpayment findings are derived strictly from verified provider-payer
              contract benchmarks. Contextual reference averages (such as CMS Federal IDR PUF
              percentiles or peer averages) provide external comparative visibility only.
              Reference averages do not independently establish legal underpayment or contractual liability.
            </p>
          </div>

          {assessment.reference_signals && assessment.reference_signals.length > 0 && (
            <div>
              <div className="font-semibold text-slate-800 mb-1.5">
                Contextual Reference Signals ({assessment.reference_signals.length})
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {assessment.reference_signals.map((sig, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-slate-200 bg-slate-50 p-2.5"
                  >
                    <div className="font-semibold text-slate-800">
                      {String(sig.reference_type ?? "Reference Signal")}
                    </div>
                    <div className="text-[11px] text-slate-600 mt-1">
                      {String(sig.source_description ?? sig.description ?? "Reference source")}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {assessment.limitations && assessment.limitations.length > 0 && (
            <div>
              <div className="font-semibold text-slate-800 mb-1">
                Assessment Limitations & Notices
              </div>
              <ul className="list-disc pl-4 space-y-0.5 text-slate-600">
                {assessment.limitations.map((lim, idx) => (
                  <li key={idx}>{lim}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </section>

      {/* SECTION F: Legal & Non-Guaranteed Disclaimer */}
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-[11px] text-slate-500 leading-relaxed space-y-2">
        <div>
          <strong className="text-slate-700">Legal &amp; Operational Notice:</strong> Agent A03 detects contractual and payment variances against verified benchmarks. It does NOT assess or determine eligibility for Federal Independent Dispute Resolution (IDR) under the No Surprises Act. Federal IDR eligibility is evaluated independently by Agent A05.
        </div>
        <div>
          <strong>Important Operational Note:</strong> Potential underpayment calculations reflect
          contractual rate variances detected against adjudicated claim data. They represent an
          actionable analytical basis for provider review and informal dispute resolution; this
          does not guarantee recovery.
        </div>
      </div>
    </div>
  );
}
