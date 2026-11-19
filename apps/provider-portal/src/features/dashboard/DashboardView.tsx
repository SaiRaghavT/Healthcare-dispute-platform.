import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowRight,
  FilePlus2,
  Files,
  Info,
  RefreshCw,
  Scale,
} from "lucide-react";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { LoadingState } from "../../components/common/LoadingState";
import { MetricCard } from "../../components/common/MetricCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { DEMO_ACTIVITY, DEMO_PAYER_METRICS, DEMO_RECOVERY_TREND } from "../../data/operationsDemo";
import { analysisService } from "../../services/analysisService";
import { claimIntakeMonitorService } from "../../services/claimIntakeMonitorService";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeSummaryResponse,
} from "../../types/providerPreidr";
import type { NavSection, SessionDisputeRecord } from "../../types/ui";
import {
  formatDate,
  formatMoney,
  formatTimestamp,
  maskIdentifier,
} from "../../utils/format";

const VALIDATED_STATUSES = new Set([
  "VALIDATED",
  "READY_FOR_REVIEW",
  "READY_TO_LINK",
  "LINKED",
]);
const ATTENTION_STATUSES = new Set([
  "VALIDATION_FAILED",
  "REFERENCE_FAILED",
  "DUPLICATE_REVIEW",
]);

export function DashboardView({
  maskSensitiveRefs,
  sessionDisputes,
  onNavigate,
  onOpenClaim,
  onOpenAnalysisRecord,
  onOpenDispute,
}: {
  maskSensitiveRefs: boolean;
  sessionDisputes: SessionDisputeRecord[];
  onNavigate: (section: NavSection) => void;
  onOpenClaim: (intakeId: string) => void;
  onOpenAnalysisRecord: (record: ClaimAnalysisRecord) => void;
  onOpenDispute: (disputeId: string) => void;
}) {
  const [totalStaged, setTotalStaged] = useState<number | null>(null);
  const [recentClaims, setRecentClaims] = useState<ClaimIntakeSummaryResponse[]>([]);
  const [analysesByIntake, setAnalysesByIntake] = useState<
    Record<string, ClaimAnalysisRecord>
  >({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [analysisLookupErrorCount, setAnalysisLookupErrorCount] = useState(0);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError(null);
    setAnalysisLookupErrorCount(0);
    try {
      const list = await claimIntakeMonitorService.list(25, 0);
      setTotalStaged(list.total);
      setRecentClaims(list.items);

      const latestChecks = await Promise.allSettled(
        list.items.map((claim) => analysisService.getLatestStagedAnalysis(claim.intake_id))
      );

      const map: Record<string, ClaimAnalysisRecord> = {};
      latestChecks.forEach((res) => {
        if (res.status === "fulfilled" && res.value) {
          map[res.value.source_id] = res.value;
        }
      });
      setAnalysisLookupErrorCount(
        latestChecks.filter((res) => {
          if (res.status === "fulfilled") return false;
          const reason: unknown = res.reason;
          return !(
            reason &&
            typeof reason === "object" &&
            "status" in reason &&
            reason.status === 404
          );
        }).length
      );
      setAnalysesByIntake(map);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  const claimsReceived = recentClaims.filter((c) => c.intake_status === "RECEIVED").length;
  const claimsValidated = recentClaims.filter((c) =>
    VALIDATED_STATUSES.has(c.intake_status)
  ).length;
  const claimsAttention = recentClaims.filter((c) =>
    ATTENTION_STATUSES.has(c.intake_status)
  ).length;

  const recentAnalyses = Object.values(analysesByIntake).sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
  );
  const analysesCompleted = recentAnalyses.filter(
    (a) => a.analysis_status === "COMPLETED"
  ).length;

  const claimRefById = new Map(
    recentClaims.map((c) => [c.intake_id, c.source_claim_id])
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[#16325b]">
            Claims & Dispute Operations Overview
          </h1>
          <p className="text-sm text-slate-600">
            Monitor incoming claims, validation readiness, and manual underpayment
            analysis activity.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadDashboard()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh Data
        </button>
      </div>

      <ErrorBanner
        error={error}
        title="Unable to load operations summary"
        onRetry={() => void loadDashboard()}
      />
      <ErrorBanner
        error={
          analysisLookupErrorCount > 0
            ? new Error(
                `${analysisLookupErrorCount} latest A02 result lookup(s) failed. Check access and refresh. Unavailable results are not treated as claims with no analysis.`
              )
            : null
        }
        title="Some latest A02 results are unavailable"
        onRetry={() => void loadDashboard()}
      />

      {/* KPI Cards */}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label="Total Claims (Staged)"
          value={totalStaged ?? "—"}
          hint="Live count across submitted claims"
          accent="navy"
        />
        <MetricCard
          label="Received · current page"
          value={claimsReceived}
          hint={`In current ${recentClaims.length} loaded claims`}
        />
        <MetricCard
          label="Validated · current page"
          value={claimsValidated}
          hint="Ready for review or dispute link"
          accent="emerald"
        />
        <MetricCard
          label="Needs attention · current page"
          value={claimsAttention}
          hint="Corrections, references, or duplicates"
          accent="amber"
        />
        <MetricCard
          label="Loaded disputes"
          value={sessionDisputes.length > 0 ? sessionDisputes.length : "Unavailable"}
          hint={
            sessionDisputes.length > 0
              ? "Loaded in this session (no global index)"
              : "No global disputes list endpoint yet"
          }
          unavailable={sessionDisputes.length === 0}
        />
      </div>

      <section className="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
        <div className="surface min-w-0 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-slate-900">Recovery trend</h2><p className="mt-1 text-xs text-slate-500">Illustrative sample values · USD thousands · not a live recovery forecast</p></div>
            <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-semibold text-amber-900">DEMO DATA</span>
          </div>
          <div className="mt-4 overflow-hidden">
            <svg role="img" aria-label="Illustrative monthly recovery trend from June to November" viewBox="0 0 600 180" className="h-44 w-full" preserveAspectRatio="none">
              {[30, 70, 110, 150].map((y) => <line key={y} x1="35" x2="590" y1={y} y2={y} stroke="#e7edf4" strokeDasharray="4 5" />)}
              <polyline fill="none" stroke="#245b96" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" points={DEMO_RECOVERY_TREND.map((point, index) => `${55 + index * 105},${150 - (point.amount - 30) * 2.5}`).join(" ")} />
              {DEMO_RECOVERY_TREND.map((point, index) => <g key={point.month}><circle cx={55 + index * 105} cy={150 - (point.amount - 30) * 2.5} r="4.5" fill="white" stroke="#245b96" strokeWidth="2.5"/><text x={55 + index * 105} y="174" textAnchor="middle" fill="#64748b" fontSize="11">{point.month}</text></g>)}
            </svg>
          </div>
        </div>
        <div className="surface min-w-0 p-5">
          <div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="text-sm font-semibold text-slate-900">Payer performance</h2><p className="mt-1 text-xs text-slate-500">Sample resolution rate and volume</p></div><span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-semibold text-amber-900">DEMO DATA</span></div>
          <div className="mt-4 space-y-4">{DEMO_PAYER_METRICS.map((payer) => <div key={payer.payer}><div className="mb-1.5 flex justify-between gap-2 text-xs"><span className="font-medium text-slate-700">{payer.payer}</span><span className="tabular-nums text-slate-500">{payer.rate}% · {payer.volume} cases</span></div><div className="h-2 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full" style={{ width: `${payer.rate}%`, backgroundColor: payer.color }} /></div></div>)}</div>
        </div>
      </section>

      <section className="surface flex flex-wrap items-center justify-between gap-4 p-4 sm:px-5">
        <div className="min-w-0"><h2 className="text-sm font-semibold text-slate-900">Financial recovery and deadlines</h2><p className="mt-1 max-w-3xl text-xs leading-relaxed text-slate-600">A global potential recovery total and upcoming deadline count are not available from the connected API. Review A03 per claim for persisted, benchmark-based findings; sample trend values above are not a recovery estimate.</p></div>
        <div className="flex flex-wrap gap-2"><button onClick={() => onNavigate("claims-list")} className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">Review claims</button><button onClick={() => onNavigate("deadlines")} className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">Open deadline center</button></div>
      </section>

      <section className="surface p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">Workflow overview</h2><p className="mt-1 text-xs text-slate-500">Human controlled handoffs; later stages are not automatically run.</p></div><button onClick={() => onNavigate("workflows")} className="text-xs font-semibold text-blue-800 hover:underline">Agent workflows <ArrowRight className="inline h-3.5 w-3.5"/></button></div>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">{[["01", "Intake & validation", "A01 · implemented"], ["02", "Claim analysis", `${analysesCompleted} completed in current view`], ["03", "Underpayment review", "Explicit assessment · persisted A02"], ["04", "Dispute operations", "Evidence · negotiation · readiness"]].map(([number, title, detail], index) => <div key={number} className="flex items-start gap-3 rounded-xl border border-slate-200 p-3"><span className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg text-[11px] font-bold ${index < 2 ? "bg-blue-50 text-blue-800" : "bg-slate-100 text-slate-600"}`}>{number}</span><div><div className="text-xs font-semibold text-slate-800">{title}</div><div className="mt-1 text-[11px] text-slate-500">{detail}</div></div></div>)}</div>
      </section>

      <section className="surface p-5">
        <div className="mb-3 flex items-center justify-between"><div><h2 className="text-sm font-semibold text-slate-900">Recent activity</h2><p className="mt-1 text-xs text-slate-500">Illustrative events · not connected to a live audit feed</p></div><span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-semibold text-amber-900">DEMO DATA</span></div>
        <ul className="divide-y divide-slate-100">{DEMO_ACTIVITY.map((activity) => <li key={activity.id} className="flex flex-wrap justify-between gap-2 py-3"><span><span className="block text-xs font-semibold text-slate-800">{activity.title}</span><span className="mt-1 block text-[11px] text-slate-500">{activity.detail}</span></span><span className="text-[11px] text-slate-500">{activity.when}</span></li>)}</ul>
      </section>

      {/* Quick Actions */}
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Quick Actions
        </h2>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <button
            type="button"
            onClick={() => onNavigate("claims-list")}
            className="flex items-center justify-between rounded-lg border border-[#1e4d8c]/20 bg-blue-50/50 px-4 py-3 text-left transition hover:bg-blue-50"
          >
            <div>
              <div className="text-xs font-semibold text-[#16325b]">
                Open Claims Explorer
              </div>
              <div className="text-[11px] text-slate-600">
                Guided claim or dispute intake
              </div>
            </div>
            <FilePlus2 className="h-4 w-4 text-[#1e4d8c]" />
          </button>

          <button
            type="button"
            onClick={() => onNavigate("claims-list")}
            className="flex items-center justify-between rounded-lg border border-slate-200 bg-white px-4 py-3 text-left transition hover:bg-slate-50"
          >
            <div>
              <div className="text-xs font-semibold text-slate-900">View Claims</div>
              <div className="text-[11px] text-slate-600">
                Filter, inspect & validate claims
              </div>
            </div>
            <Files className="h-4 w-4 text-slate-500" />
          </button>

          <button
            type="button"
            onClick={() => onNavigate("disputes")}
            className="flex items-center justify-between rounded-lg border border-slate-200 bg-white px-4 py-3 text-left transition hover:bg-slate-50"
          >
            <div>
              <div className="text-xs font-semibold text-slate-900">
                View Disputes
              </div>
              <div className="text-[11px] text-slate-600">
                Inspect dispute claim packages
              </div>
            </div>
            <Scale className="h-4 w-4 text-slate-500" />
          </button>

          <button
            type="button"
            onClick={() => onNavigate("analysis-run")}
            className="flex items-center justify-between rounded-lg border border-slate-200 bg-white px-4 py-3 text-left transition hover:bg-slate-50"
          >
            <div>
              <div className="text-xs font-semibold text-slate-900">
                View Analysis Results
              </div>
              <div className="text-[11px] text-slate-600">
                Run or review claim financials
              </div>
            </div>
            <Activity className="h-4 w-4 text-slate-500" />
          </button>
        </div>
      </section>

      {/* A. Recent Claims */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Recent Claims</h2>
            <p className="text-xs text-slate-500">
              Latest staged claims submitted for validation and review.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("claims-list")}
            className="inline-flex items-center gap-1 text-xs font-semibold text-[#1e4d8c] hover:underline"
          >
            View All Claims
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        {loading && recentClaims.length === 0 ? (
          <LoadingState label="Loading recent claims..." />
        ) : recentClaims.length === 0 ? (
          <EmptyState
            title="No claims submitted yet"
            description="Browse received records in Claims Explorer."
          />
        ) : (
          <div className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-xs">
              <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                <tr>
                  <th className="px-3 py-2.5">Claim Reference</th>
                  <th className="px-3 py-2.5">Patient Ref</th>
                  <th className="px-3 py-2.5">Provider</th>
                  <th className="px-3 py-2.5">Payer</th>
                  <th className="px-3 py-2.5">Date of Service</th>
                  <th className="px-3 py-2.5">Billed Amount</th>
                  <th className="px-3 py-2.5">Claim Status</th>
                  <th className="px-3 py-2.5">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {recentClaims.slice(0, 8).map((claim) => (
                  <tr key={claim.intake_id} className="hover:bg-slate-50/80">
                    <td className="px-3 py-2.5 font-semibold text-slate-900">
                      {claim.source_claim_id}
                      <div className="text-[11px] font-normal text-slate-500">
                        {claim.source_system}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">
                      {maskIdentifier(claim.patient_id, maskSensitiveRefs)}
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">
                      {maskIdentifier(
                        claim.provider_organization_id,
                        maskSensitiveRefs
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">
                      {maskIdentifier(claim.payer_organization_id, maskSensitiveRefs)}
                    </td>
                    <td className="px-3 py-2.5 text-slate-700">
                      {formatDate(claim.date_of_service)}
                    </td>
                    <td className="px-3 py-2.5 font-medium text-slate-900">
                      {formatMoney(claim.billed_amount, claim.currency)}
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge value={claim.intake_status} />
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-3">
                        <button
                          type="button"
                          onClick={() => onOpenClaim(claim.intake_id)}
                          className="font-semibold text-[#1e4d8c] hover:underline"
                        >
                          View claim
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* B. Recent Disputes & C. Recent Analysis Activity */}
      <div className="grid gap-6 xl:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Recent Disputes
            </h2>
            <button
              type="button"
              onClick={() => onNavigate("disputes")}
              className="text-xs font-semibold text-[#1e4d8c] hover:underline"
            >
              Open Disputes
            </button>
          </div>

          {sessionDisputes.length === 0 ? (
            <div className="flex items-start gap-2.5 rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
              <div>
                <div className="font-semibold text-slate-800">
                  Global Dispute List Not Available
                </div>
                <p className="mt-1">
                  The platform does not expose a global dispute listing service yet.
                  Open a dispute in the <strong>Disputes</strong> tab to review its
                  associated claims here without fabricated data.
                </p>
              </div>
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Dispute Reference</th>
                    <th className="px-3 py-2">Claims</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Last Loaded</th>
                    <th className="px-3 py-2">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {sessionDisputes.map((d) => (
                    <tr key={d.disputeId} className="hover:bg-slate-50">
                      <td className="px-3 py-2 font-medium text-slate-900">
                        {maskIdentifier(d.disputeId, maskSensitiveRefs)}
                      </td>
                      <td className="px-3 py-2">{d.claims.length}</td>
                      <td className="px-3 py-2">
                        <StatusBadge value="ACTIVE_DISPUTE" tone="indigo">
                          Loaded
                        </StatusBadge>
                      </td>
                      <td className="px-3 py-2 text-slate-600">
                        {formatTimestamp(d.lastLoadedAt)}
                      </td>
                      <td className="px-3 py-2">
                        <button
                          type="button"
                          onClick={() => onOpenDispute(d.disputeId)}
                          className="font-semibold text-[#1e4d8c] hover:underline"
                        >
                          View Claims
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Recent Analysis Activity
            </h2>
            <button
              type="button"
              onClick={() => onNavigate("analysis-history")}
              className="text-xs font-semibold text-[#1e4d8c] hover:underline"
            >
              Analysis History
            </button>
          </div>

          {loading && recentAnalyses.length === 0 ? (
            <LoadingState label="Checking recent analyses..." />
          ) : recentAnalyses.length === 0 ? (
            <EmptyState
              title="No completed analyses yet"
              description="Analyses execute only when explicitly requested in Claim Analysis."
            />
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Claim Reference</th>
                    <th className="px-3 py-2">Analysis Date</th>
                    <th className="px-3 py-2">Pipeline Status</th>
                    <th className="px-3 py-2">Version</th>
                    <th className="px-3 py-2">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {recentAnalyses.slice(0, 8).map((analysis) => (
                    <tr key={analysis.analysis_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2 font-medium text-slate-900">
                        {claimRefById.get(analysis.source_id) ??
                          maskIdentifier(analysis.source_id, maskSensitiveRefs)}
                      </td>
                      <td className="px-3 py-2 text-slate-600">
                        {formatTimestamp(analysis.created_at)}
                      </td>
                      <td className="px-3 py-2">
                        <StatusBadge value={analysis.analysis_status} />
                      </td>
                      <td className="px-3 py-2 font-medium text-slate-700">
                        Version {analysis.analysis_version}
                      </td>
                      <td className="px-3 py-2">
                        <button
                          type="button"
                          onClick={() => onOpenAnalysisRecord(analysis)}
                          className="font-semibold text-[#1e4d8c] hover:underline"
                        >
                          View Results
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
