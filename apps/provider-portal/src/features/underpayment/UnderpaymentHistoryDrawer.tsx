import { useEffect, useState } from "react";
import { Check, History, Loader2, X } from "lucide-react";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { StatusBadge } from "../../components/common/StatusBadge";
import type { UnderpaymentAssessmentDetailResponse } from "../../types/providerPreidr";
import { formatMoney, formatTimestamp, maskIdentifier } from "../../utils/format";

export interface UnderpaymentHistoryDrawerProps {
  open: boolean;
  onClose: () => void;
  analysisId?: string;
  analysisVersion?: number;
  currentAssessmentId?: string | null;
  items?: UnderpaymentAssessmentDetailResponse[];
  fetchHistory?: (analysisId: string) => Promise<{ items?: UnderpaymentAssessmentDetailResponse[] }>;
  onSelectAssessment: (assessment: UnderpaymentAssessmentDetailResponse) => void;
  maskSensitiveRefs?: boolean;
  developerMode?: boolean;
}

export function UnderpaymentHistoryDrawer({
  open,
  onClose,
  analysisId,
  analysisVersion,
  currentAssessmentId,
  items: propsItems,
  fetchHistory,
  onSelectAssessment,
  maskSensitiveRefs = true,
  developerMode = false,
}: UnderpaymentHistoryDrawerProps) {
  const [internalItems, setInternalItems] = useState<UnderpaymentAssessmentDetailResponse[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const items = propsItems ?? internalItems;

  useEffect(() => {
    if (!open || !analysisId || propsItems || !fetchHistory) return;

    let active = true;
    setLoading(true);
    setError(null);

    fetchHistory(analysisId)
      .then((res) => {
        if (active) {
          setInternalItems(res.items ?? []);
        }
      })
      .catch((err) => {
        if (active) setError(err);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [open, analysisId, propsItems, fetchHistory]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Underpayment Assessment Version History"
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-xs"
    >
      <div className="flex h-full w-full max-w-md flex-col bg-white shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-[#16325b]" />
            <div>
              <h3 className="text-sm font-bold text-[#16325b]">
                Assessment History
              </h3>
              <p className="text-[11px] text-slate-500">
                {analysisVersion ? `Analysis Snapshot v${analysisVersion} · ` : ""}
                {developerMode ? maskIdentifier(analysisId, maskSensitiveRefs) : "Immutable Timeline"}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Close assessment history"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-5 space-y-3">
          {loading && (
            <div className="flex items-center justify-center py-12 text-xs text-slate-500">
              <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#1e4d8c]" />
              Loading assessment versions...
            </div>
          )}

          <ErrorBanner
            error={error}
            title="Unable to load assessment history"
            onRetry={() => {
              if (analysisId && fetchHistory) {
                setLoading(true);
                setError(null);
                fetchHistory(analysisId)
                  .then((res) => setInternalItems(res.items ?? []))
                  .catch((err) => setError(err))
                  .finally(() => setLoading(false));
              }
            }}
          />

          {!loading && !error && items.length === 0 && (
            <EmptyState
              title="No assessments recorded"
              description="No historical underpayment assessments have been executed for this analysis snapshot."
            />
          )}

          {!loading &&
            items.map((item) => {
              const isCurrent = item.assessment_id === currentAssessmentId;
              const isLatest = item.is_latest;

              return (
                <div
                  key={item.assessment_id}
                  className={`rounded-xl border p-4 text-xs transition-colors ${isCurrent
                      ? "border-[#1e4d8c] bg-blue-50/40 ring-1 ring-[#1e4d8c]"
                      : "border-slate-200 bg-white hover:border-slate-300"
                    }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 font-bold text-slate-900">
                      <span>Version {item.assessment_version}</span>
                      {isLatest && (
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wider text-emerald-800">
                          Latest
                        </span>
                      )}
                    </div>
                    <StatusBadge
                      value={item.assessment_status}
                      tone={
                        item.assessment_status === "COMPLETED"
                          ? "emerald"
                          : item.assessment_status === "PARTIAL"
                            ? "amber"
                            : "rose"
                      }
                    />
                  </div>

                  <dl className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
                    <div>
                      <dt className="text-slate-500">Total Underpayment</dt>
                      <dd className="font-bold text-slate-900">
                        {formatMoney(item.total_potential_underpayment, item.currency)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-500">Findings Count</dt>
                      <dd className="font-medium text-slate-800">
                        {item.findings?.length ?? 0} finding(s)
                      </dd>
                    </div>
                    <div className="col-span-2">
                      <dt className="text-slate-500">Timestamp</dt>
                      <dd className="text-slate-600">
                        {formatTimestamp(item.created_at)}
                      </dd>
                    </div>
                  </dl>

                  <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5">
                    {isCurrent ? (
                      <span className="inline-flex items-center gap-1 font-semibold text-[#1e4d8c] text-[11px]">
                        <Check className="h-3.5 w-3.5" />
                        Currently Viewing
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          onSelectAssessment(item);
                          onClose();
                        }}
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        Inspect Version {item.assessment_version}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
        </div>
      </div>
    </div>
  );
}
