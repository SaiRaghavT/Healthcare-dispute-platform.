import { useCallback, useEffect, useState } from "react";
import { GitCompare, History, Sparkles } from "lucide-react";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { LoadingState } from "../../components/common/LoadingState";
import { StatusBadge } from "../../components/common/StatusBadge";
import { PaginationBar } from "../../components/tables/PaginationBar";
import { analysisService } from "../../services/analysisService";
import { claimService } from "../../services/claimService";
import type {
  ClaimAnalysisHistoryResponse,
  ClaimAnalysisRecord,
  ClaimIntakeSummaryResponse,
  DisputeClaimResponse,
  SourceType,
} from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import {
  getAnomalyCohortClarity,
  resolveAnalysisCurrency,
} from "../../utils/businessMapping";
import {
  formatMoney,
  formatPercent,
  formatTimestamp,
  isValidUuid,
  maskIdentifier,
} from "../../utils/format";
import { AnalysisResultsView } from "../claim-analysis/AnalysisResultsView";

export function AnalysisHistoryView({
  prefillSourceType,
  prefillSourceId,
  prefillRecord,
  pageSize,
  maskSensitiveRefs,
  developerMode = false,
  sessionDisputes,
}: {
  prefillSourceType?: SourceType | null;
  prefillSourceId?: string | null;
  prefillRecord?: ClaimAnalysisRecord | null;
  pageSize: number;
  maskSensitiveRefs: boolean;
  developerMode?: boolean;
  sessionDisputes: SessionDisputeRecord[];
}) {
  const [sourceType, setSourceType] = useState<SourceType>(
    prefillRecord?.source_type ?? prefillSourceType ?? "STAGED"
  );
  const [selectedSourceId, setSelectedSourceId] = useState<string>(
    prefillRecord?.source_id ?? prefillSourceId ?? ""
  );
  const [analysisLookupId, setAnalysisLookupId] = useState<string>(
    prefillRecord?.analysis_id ?? ""
  );

  const [stagedClaims, setStagedClaims] = useState<ClaimIntakeSummaryResponse[]>([]);
  const [stagedClaimsError, setStagedClaimsError] = useState<unknown>(null);
  const canonicalClaims: DisputeClaimResponse[] = sessionDisputes.flatMap(
    (d) => d.claims
  );

  const [offset, setOffset] = useState(0);
  const [history, setHistory] = useState<ClaimAnalysisHistoryResponse | null>(null);
  const [openedSnapshot, setOpenedSnapshot] = useState<ClaimAnalysisRecord | null>(
    prefillRecord ?? null
  );
  const [compareLeftId, setCompareLeftId] = useState<string>("");
  const [compareRightId, setCompareRightId] = useState<string>("");
  const [showCompare, setShowCompare] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    claimService
      .listStagedClaims({ limit: 50, offset: 0 })
      .then((res) => setStagedClaims(res.items))
      .catch(() =>
        setStagedClaimsError(new Error("Claim references could not be loaded."))
      );
  }, []);

  const loadHistory = useCallback(
    async (
      targetType: SourceType,
      targetId: string,
      pageOffset: number,
      preserveOpenedSnapshot = false
    ) => {
      if (!isValidUuid(targetId)) return;
      setLoading(true);
      setError(null);
      try {
        const res =
          targetType === "STAGED"
            ? await analysisService.listStagedHistory(targetId, {
                limit: pageSize,
                offset: pageOffset,
              })
            : await analysisService.listCanonicalHistory(targetId, {
                limit: pageSize,
                offset: pageOffset,
              });
        setHistory(res);
        if (!preserveOpenedSnapshot && pageOffset === 0 && res.items.length > 0) {
          setOpenedSnapshot(res.items[0]);
        }
        if (res.items.length >= 2) {
          setCompareLeftId(res.items[0].analysis_id);
          setCompareRightId(res.items[1].analysis_id);
        }
      } catch (err) {
        setError(err);
        setHistory(null);
      } finally {
        setLoading(false);
      }
    },
    [pageSize]
  );

  useEffect(() => {
    if (prefillRecord) {
      setSourceType(prefillRecord.source_type);
      setSelectedSourceId(prefillRecord.source_id);
      setOpenedSnapshot(prefillRecord);
      setOffset(0);
      void loadHistory(prefillRecord.source_type, prefillRecord.source_id, 0, true);
    } else if (prefillSourceType && prefillSourceId) {
      setSourceType(prefillSourceType);
      setSelectedSourceId(prefillSourceId);
      setOffset(0);
      void loadHistory(prefillSourceType, prefillSourceId, 0, false);
    }
  }, [prefillRecord, prefillSourceType, prefillSourceId, loadHistory]);

  async function handleOpenLatest() {
    if (!isValidUuid(selectedSourceId)) return;
    setLoading(true);
    setError(null);
    try {
      const latest =
        sourceType === "STAGED"
          ? await analysisService.getLatestStagedAnalysis(selectedSourceId)
          : await analysisService.getLatestCanonicalAnalysis(selectedSourceId);
      setOpenedSnapshot(latest);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }

  async function handleOpenSnapshotById(analysisId: string) {
    if (!isValidUuid(analysisId)) return;
    setLoading(true);
    setError(null);
    try {
      // Explicitly retrieves the specific historical snapshot by analysis_id so
      // older versions are preserved verbatim and never overwritten with latest.
      const snapshot = await analysisService.getAnalysisById(analysisId);
      setOpenedSnapshot(snapshot);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }

  const claimRefLookup = new Map<string, string>();
  stagedClaims.forEach((c) => claimRefLookup.set(c.intake_id, c.source_claim_id));
  canonicalClaims.forEach((c) =>
    claimRefLookup.set(c.dispute_claim_id, c.claim_number)
  );

  const leftVersion =
    history?.items.find((i) => i.analysis_id === compareLeftId) ?? null;
  const rightVersion =
    history?.items.find((i) => i.analysis_id === compareRightId) ?? null;
  const leftAnomaly = leftVersion?.anomaly
    ? getAnomalyCohortClarity(leftVersion.anomaly)
    : null;
  const rightAnomaly = rightVersion?.anomaly
    ? getAnomalyCohortClarity(rightVersion.anomaly)
    : null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-[#16325b]">Analysis History</h1>
        <p className="text-sm text-slate-600">
          Inspect historical analysis snapshots, jump to the latest version, and
          compare metrics across analysis versions.
        </p>
      </div>

      {/* Selector Bar */}
      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1 text-xs">
            <button
              type="button"
              onClick={() => {
                setSourceType("STAGED");
                setSelectedSourceId("");
                setHistory(null);
              }}
              className={`rounded-md px-3 py-1 font-semibold ${
                sourceType === "STAGED"
                  ? "bg-[#16325b] text-white"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Staged Claims
            </button>
            <button
              type="button"
              onClick={() => {
                setSourceType("CANONICAL");
                setSelectedSourceId("");
                setHistory(null);
              }}
              className={`rounded-md px-3 py-1 font-semibold ${
                sourceType === "CANONICAL"
                  ? "bg-[#16325b] text-white"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Dispute Claims
            </button>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleOpenSnapshotById(analysisLookupId.trim());
            }}
            className="flex items-center gap-2"
          >
            <input
              type="text"
              value={analysisLookupId}
              onChange={(e) => setAnalysisLookupId(e.target.value)}
              placeholder="Lookup by Analysis Reference..."
              className="w-60 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs focus:border-[#1e4d8c] focus:outline-none"
            />
            <button
              type="submit"
              disabled={!isValidUuid(analysisLookupId) || loading}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
            >
              Open Ref
            </button>
          </form>
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-72 flex-1">
            <label htmlFor="analysis-history-claim-select" className="block text-xs font-medium text-slate-700">
              Select {sourceType === "STAGED" ? "Staged Claim" : "Dispute Claim"}
            </label>
            <select
              id="analysis-history-claim-select"
              value={selectedSourceId}
              onChange={(e) => {
                const nextId = e.target.value;
                setSelectedSourceId(nextId);
                setOffset(0);
                if (nextId) void loadHistory(sourceType, nextId, 0, false);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-[#1e4d8c] focus:outline-none"
            >
              <option value="">
                Choose a{" "}
                {sourceType === "STAGED" ? "staged claim" : "loaded dispute claim"}...
              </option>
              {(sourceType === "STAGED" ? stagedClaims : canonicalClaims).map((c) => {
                const id =
                  "intake_id" in c ? c.intake_id : c.dispute_claim_id;
                const ref =
                  "source_claim_id" in c ? c.source_claim_id : c.claim_number;
                return (
                  <option key={id} value={id}>
                    {ref} ({c.source_system ?? "Claim"})
                  </option>
                );
              })}
            </select>
          </div>

          <button
            type="button"
            disabled={!isValidUuid(selectedSourceId) || loading}
            onClick={() => void handleOpenLatest()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#1e4d8c] bg-blue-50 px-3.5 py-2 text-xs font-semibold text-[#16325b] hover:bg-blue-100 disabled:opacity-40"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Load Latest Version
          </button>

          <button
            type="button"
            disabled={!isValidUuid(selectedSourceId) || loading}
            onClick={() => {
              setOffset(0);
              void loadHistory(sourceType, selectedSourceId, 0, false);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c] disabled:opacity-40"
          >
            <History className="h-3.5 w-3.5" />
            Load History
          </button>
        </div>
      </section>

      <ErrorBanner
        error={stagedClaimsError}
        title="Some claim references could not be loaded"
      />
      <ErrorBanner
        error={error}
        title="Unable to load analysis history"
        developerMode={developerMode}
      />

      {loading && !history && <LoadingState label="Retrieving version history..." />}

      {history && (
        <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Historical Versions ·{" "}
                {claimRefLookup.get(history.source_id) ??
                  maskIdentifier(history.source_id, maskSensitiveRefs)}
              </h2>
              <p className="text-xs text-slate-500">
                Opening an older version displays that exact persisted snapshot.
              </p>
            </div>
            {history.items.length >= 2 && (
              <button
                type="button"
                onClick={() => setShowCompare((prev) => !prev)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <GitCompare className="h-3.5 w-3.5" />
                {showCompare ? "Hide Comparison" : "Compare Versions"}
              </button>
            )}
          </div>

          {history.items.length === 0 ? (
            <EmptyState
              title="No historical analyses found"
              description="This claim has not yet been analyzed. Run Claim Analysis manually to generate Version 1."
            />
          ) : (
            <>
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                    <tr>
                      <th className="px-3 py-2.5">Analysis Version</th>
                      <th className="px-3 py-2.5">Analysis Date</th>
                      <th className="px-3 py-2.5">Execution Status</th>
                      <th className="px-3 py-2.5">Source Type</th>
                      <th className="px-3 py-2.5">Analysis Reference</th>
                      <th className="px-3 py-2.5">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {history.items.map((item) => {
                      const active = openedSnapshot?.analysis_id === item.analysis_id;
                      return (
                        <tr
                          key={item.analysis_id}
                          className={active ? "bg-blue-50/70" : "hover:bg-slate-50"}
                        >
                          <td className="px-3 py-2.5 font-semibold text-slate-900">
                            <div className="flex items-center gap-2">
                              <span>Version {item.analysis_version}</span>
                              {item.is_latest && (
                                <StatusBadge value="LATEST" tone="indigo">
                                  Latest
                                </StatusBadge>
                              )}
                            </div>
                          </td>
                          <td className="px-3 py-2.5 text-slate-600">
                            {formatTimestamp(item.created_at)}
                          </td>
                          <td className="px-3 py-2.5">
                            <StatusBadge value={item.analysis_status} />
                          </td>
                          <td className="px-3 py-2.5">
                            <StatusBadge value={item.source_type} />
                          </td>
                          <td className="px-3 py-2.5 font-mono text-[11px] text-slate-700">
                            {maskIdentifier(item.analysis_id, maskSensitiveRefs)}
                          </td>
                          <td className="px-3 py-2.5">
                            <button
                              type="button"
                              onClick={() =>
                                void handleOpenSnapshotById(item.analysis_id)
                              }
                              className="font-semibold text-[#1e4d8c] hover:underline"
                            >
                              {active ? "Viewing" : "Open Version"}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <PaginationBar
                total={history.total}
                limit={pageSize}
                offset={offset}
                loading={loading}
                onPageChange={(next) => {
                  setOffset(next);
                  void loadHistory(history.source_type, history.source_id, next, true);
                }}
              />
            </>
          )}

          {/* Optional Side-by-Side Version Comparison */}
          {showCompare && history.items.length >= 2 && (
            <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <span className="font-semibold text-slate-900">
                  Compare Snapshots:
                </span>
                <select
                  value={compareLeftId}
                  onChange={(e) => setCompareLeftId(e.target.value)}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1"
                >
                  {history.items.map((i) => (
                    <option key={i.analysis_id} value={i.analysis_id}>
                      Version {i.analysis_version} ({formatTimestamp(i.created_at)})
                    </option>
                  ))}
                </select>
                <span className="text-slate-500">vs.</span>
                <select
                  value={compareRightId}
                  onChange={(e) => setCompareRightId(e.target.value)}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1"
                >
                  {history.items.map((i) => (
                    <option key={i.analysis_id} value={i.analysis_id}>
                      Version {i.analysis_version} ({formatTimestamp(i.created_at)})
                    </option>
                  ))}
                </select>
              </div>

              {leftVersion && rightVersion && (
                <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                      <tr>
                        <th className="px-3 py-2">Metric</th>
                        <th className="px-3 py-2">
                          Version {leftVersion.analysis_version}
                        </th>
                        <th className="px-3 py-2">
                          Version {rightVersion.analysis_version}
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      <tr>
                        <td className="px-3 py-2 font-medium">Execution Status</td>
                        <td className="px-3 py-2">
                          <StatusBadge value={leftVersion.analysis_status} />
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge value={rightVersion.analysis_status} />
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium">Effective Billed</td>
                        <td className="px-3 py-2">
                          {formatMoney(
                            leftVersion.financial?.billed_amount_effective,
                            resolveAnalysisCurrency(leftVersion).currency
                          )}
                        </td>
                        <td className="px-3 py-2">
                          {formatMoney(
                            rightVersion.financial?.billed_amount_effective,
                            resolveAnalysisCurrency(rightVersion).currency
                          )}
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium">Payment Ratio (Billed)</td>
                        <td className="px-3 py-2">
                          {formatPercent(leftVersion.financial?.payment_ratio_billed)}
                        </td>
                        <td className="px-3 py-2">
                          {formatPercent(rightVersion.financial?.payment_ratio_billed)}
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium">Remittance Status</td>
                        <td className="px-3 py-2">
                          <StatusBadge value={leftVersion.remittance?.status} />
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge value={rightVersion.remittance?.status} />
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium">Assigned Segment</td>
                        <td className="px-3 py-2">
                          <StatusBadge
                            value={leftVersion.segmentation?.assigned_segment}
                          />
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge
                            value={rightVersion.segmentation?.assigned_segment}
                          />
                        </td>
                      </tr>
                      <tr>
                        <td className="px-3 py-2 font-medium">Anomaly Evaluation</td>
                        <td className="px-3 py-2">
                          {leftAnomaly ? (
                            <>
                              <StatusBadge
                                value={
                                  leftAnomaly.isEvaluated
                                    ? "EVALUATED"
                                    : "NOT_EVALUATED"
                                }
                              />
                              <div className="mt-1 text-[11px] text-slate-600">
                                {leftAnomaly.decisionLabel}
                              </div>
                            </>
                          ) : (
                            "Unavailable"
                          )}
                        </td>
                        <td className="px-3 py-2">
                          {rightAnomaly ? (
                            <>
                              <StatusBadge
                                value={
                                  rightAnomaly.isEvaluated
                                    ? "EVALUATED"
                                    : "NOT_EVALUATED"
                                }
                              />
                              <div className="mt-1 text-[11px] text-slate-600">
                                {rightAnomaly.decisionLabel}
                              </div>
                            </>
                          ) : (
                            "Unavailable"
                          )}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {openedSnapshot && (
        <AnalysisResultsView
          record={openedSnapshot}
          claimReferenceLabel={claimRefLookup.get(openedSnapshot.source_id)}
          maskSensitiveRefs={maskSensitiveRefs}
          developerMode={developerMode}
        />
      )}
    </div>
  );
}
