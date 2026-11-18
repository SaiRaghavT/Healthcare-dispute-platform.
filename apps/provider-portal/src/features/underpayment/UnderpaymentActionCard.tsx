import { useState } from "react";
import {
  History,
  Lock,
  Loader2,
  Play,
  Scale,
  ShieldCheck,
} from "lucide-react";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { Modal } from "../../components/common/Modal";
import { StatusBadge } from "../../components/common/StatusBadge";
import type {
  ClaimAnalysisRecord,
  UnderpaymentAssessmentDetailResponse,
} from "../../types/providerPreidr";
import { formatMoney, formatTimestamp, maskIdentifier } from "../../utils/format";

export interface UnderpaymentActionCardProps {
  analysis: ClaimAnalysisRecord | null;
  latestAssessment: UnderpaymentAssessmentDetailResponse | null;
  loading?: boolean;
  executing?: boolean;
  canExecute?: boolean;
  canView?: boolean;
  maskSensitiveRefs?: boolean;
  developerMode?: boolean;
  onExecute: () => Promise<void> | void;
  onViewAssessment?: (assessment: UnderpaymentAssessmentDetailResponse) => void;
  onOpenHistory?: () => void;
  error?: unknown;
  onClearError?: () => void;
}

export function UnderpaymentActionCard({
  analysis,
  latestAssessment,
  loading = false,
  executing = false,
  canExecute = true,
  canView = true,
  maskSensitiveRefs = true,
  developerMode = false,
  onExecute,
  onViewAssessment,
  onOpenHistory,
  error = null,
  onClearError,
}: UnderpaymentActionCardProps) {
  const [confirmOpen, setConfirmOpen] = useState(false);

  const isA02Completed = analysis !== null && analysis.analysis_status === "COMPLETED";
  const a02Version = analysis?.analysis_version ?? null;
  const analysisId = analysis?.analysis_id ?? "";

  function handleRequestExecute() {
    if (!isA02Completed || executing || !canExecute) return;
    setConfirmOpen(true);
  }

  async function handleConfirmExecute() {
    setConfirmOpen(false);
    await onExecute();
  }

  return (
    <section
      aria-label="Underpayment Detection (A03)"
      className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#16325b]/10 text-[#16325b]">
            <Scale className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-[#16325b]">
              Underpayment Detection (A03)
            </h3>
            <p className="text-xs text-slate-500">
              Contractual benchmark verification & payment variance detection
            </p>
          </div>
        </div>

        <div>
          {!isA02Completed ? (
            <StatusBadge value="NOT_APPLICABLE" tone="slate">
              A02 Required
            </StatusBadge>
          ) : latestAssessment ? (
            <StatusBadge
              value={latestAssessment.assessment_status}
              tone={
                latestAssessment.assessment_status === "COMPLETED"
                  ? "emerald"
                  : latestAssessment.assessment_status === "PARTIAL"
                    ? "amber"
                    : "rose"
              }
            >
              {`Assessment v${latestAssessment.assessment_version} · ${latestAssessment.assessment_status}`}
            </StatusBadge>
          ) : (
            <StatusBadge value="READY" tone="sky">
              Eligible for A03
            </StatusBadge>
          )}
        </div>
      </div>

      {/* Main Body */}
      <div className="mt-4 space-y-4">
        {!isA02Completed ? (
          <div className="space-y-4">
            <div className="flex items-start gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
              <Lock className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
              <div>
                <div className="font-semibold text-slate-900">
                  A03 Assessment Unavailable
                </div>
                <p className="mt-1 leading-relaxed">
                  {analysis?.analysis_status === "FAILED"
                    ? `Latest Claim Analysis (A02 v${analysis.analysis_version}) failed. A03 requires an authoritative COMPLETED analysis snapshot.`
                    : "A03 evaluates potential underpayment strictly against a persisted, completed Claim Analysis (A02). Run Claim Analysis first to enable underpayment detection."}
                </p>
              </div>
            </div>
            <div className="flex justify-end">
              <button
                type="button"
                disabled={true}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-300 px-4 py-1.5 text-xs font-semibold text-slate-600 cursor-not-allowed opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                Assess Underpayment (A03)
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-4 text-xs">
            {/* Snapshot provenance info */}
            <div className="grid gap-3 rounded-lg border border-slate-100 bg-slate-50/70 p-3 sm:grid-cols-3">
              <div>
                <span className="text-slate-500">Target A02 Analysis</span>
                <div className="font-semibold text-slate-900">
                  Version {a02Version}{" "}
                  <span className="font-normal text-slate-500">
                    ({developerMode ? maskIdentifier(analysisId, maskSensitiveRefs) : "Verified Snapshot"})
                  </span>
                </div>
              </div>
              <div>
                <span className="text-slate-500">Snapshot Integrity</span>
                <div className="flex items-center gap-1 font-mono text-[11px] text-emerald-800">
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                  <span>
                    {analysis?.source_snapshot_hash
                      ? `${analysis.source_snapshot_hash.slice(0, 12)}…`
                      : "Verified"}
                  </span>
                </div>
              </div>
              <div>
                <span className="text-slate-500">A02 Created At</span>
                <div className="text-slate-700">
                  {analysis?.created_at ? formatTimestamp(analysis.created_at) : "—"}
                </div>
              </div>
            </div>

            {/* Assessment State Summary if existing */}
            {latestAssessment ? (
              <div className="rounded-lg border border-emerald-100 bg-emerald-50/30 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="text-slate-500">Potential Contractual Underpayment</span>
                    <div className="text-base font-bold text-slate-900">
                      {formatMoney(
                        latestAssessment.total_potential_underpayment,
                        latestAssessment.currency
                      )}
                    </div>
                  </div>
                  <div className="text-right">
                    <span className="text-slate-500">Findings Detected</span>
                    <div className="font-semibold text-slate-900">
                      {latestAssessment.findings.length} line finding(s)
                    </div>
                  </div>
                </div>

                {latestAssessment.summary && (
                  <p className="mt-2.5 text-slate-600 leading-relaxed border-t border-emerald-100/60 pt-2">
                    {latestAssessment.summary}
                  </p>
                )}
              </div>
            ) : (
              <p className="text-slate-600 leading-relaxed">
                No underpayment assessment has been executed for analysis snapshot{" "}
                <strong>v{a02Version}</strong> yet. Running assessment will resolve
                verified contractual benchmarks and compare actual allowed and paid amounts
                to detect potential underpayments.
              </p>
            )}

            {/* Action Buttons */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
              <div className="text-[11px] text-slate-500">
                {!canExecute ? (
                  <span className="text-amber-700 font-medium">
                    Your active role lacks the <code>underpayment:execute</code> permission.
                  </span>
                ) : (
                  <span>
                    Assessment is deterministic, immutable, and caller-authenticated.
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {latestAssessment && onOpenHistory && canView && (
                  <button
                    type="button"
                    onClick={onOpenHistory}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <History className="h-3.5 w-3.5 text-slate-500" />
                    Assessment History
                  </button>
                )}

                {latestAssessment && onViewAssessment && canView && (
                  <button
                    type="button"
                    onClick={() => onViewAssessment(latestAssessment)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#1e4d8c] bg-blue-50 px-3.5 py-1.5 text-xs font-semibold text-[#1e4d8c] hover:bg-blue-100"
                  >
                    View Latest Results
                  </button>
                )}

                <button
                  type="button"
                  disabled={!isA02Completed || executing || !canExecute || loading}
                  title={!canExecute ? "underpayment:execute permission required" : undefined}
                  onClick={handleRequestExecute}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#1e4d8c] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {executing ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Evaluating Underpayments...
                    </>
                  ) : (
                    <>
                      <Play className="h-3.5 w-3.5" />
                      {latestAssessment ? "Re-Assess Underpayment" : "Assess Underpayment (A03)"}
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Error banner if execution failed */}
        <ErrorBanner
          error={error}
          title="Underpayment Assessment Failed"
          developerMode={developerMode}
          onRetry={onClearError}
        />
      </div>

      {/* Confirmation Modal */}
      <Modal
        open={confirmOpen}
        title="Confirm Underpayment Detection Execution"
        onClose={() => setConfirmOpen(false)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setConfirmOpen(false)}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void handleConfirmExecute()}
              className="rounded-lg bg-[#16325b] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#1e4d8c]"
            >
              Confirm & Assess
            </button>
          </>
        }
      >
        <div className="space-y-3 text-xs leading-relaxed text-slate-600">
          <p>
            You are about to execute <strong>Agent A03 Underpayment Detection</strong> for{" "}
            <strong className="text-slate-900">
              Claim Analysis version {a02Version}
            </strong>{" "}
            ({developerMode ? maskIdentifier(analysisId, maskSensitiveRefs) : "persisted snapshot"}).
          </p>
          <ul className="list-disc pl-4 space-y-1 text-slate-700">
            <li>Resolves authoritative contractual benchmarks from the database repository.</li>
            <li>Calculates line-level payment variances and potential underpayments using exact Decimal math.</li>
            <li>Persists an immutable assessment version with full tenant audit logging.</li>
            <li>Does <strong>NOT</strong> assess Federal IDR eligibility (owned by Agent A05).</li>
          </ul>
        </div>
      </Modal>
    </section>
  );
}
