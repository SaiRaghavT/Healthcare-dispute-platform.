import { useState } from "react";
import { Activity, FilePlus2, Info, Search } from "lucide-react";
import { DEMO_DISPUTES } from "../../data/operationsDemo";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { LoadingState } from "../../components/common/LoadingState";
import { StatusBadge } from "../../components/common/StatusBadge";
import { PaginationBar } from "../../components/tables/PaginationBar";
import { disputeService } from "../../services/disputeService";
import type { DisputeClaimResponse, SourceType } from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import {
  formatDate,
  formatMoney,
  formatTimestamp,
  isValidUuid,
  maskIdentifier,
} from "../../utils/format";

export function DisputesView({
  pageSize,
  maskSensitiveRefs,
  sessionDisputes,
  onDisputeLoaded,
  onOpenDemoWorkspace,
  onAddClaimToDispute,
  onOpenClaimDetail,
  onRunAnalysis,
}: {
  pageSize: number;
  maskSensitiveRefs: boolean;
  sessionDisputes: SessionDisputeRecord[];
  onDisputeLoaded: (disputeId: string, claims: DisputeClaimResponse[]) => void;
  onOpenDemoWorkspace: (disputeId: string) => void;
  onAddClaimToDispute: (disputeId: string) => void;
  onOpenClaimDetail: (
    sourceType: SourceType,
    sourceId: string,
    disputeId?: string
  ) => void;
  onRunAnalysis: (sourceType: SourceType, sourceId: string) => void;
}) {
  const [disputeInput, setDisputeInput] = useState(
    sessionDisputes[0]?.disputeId ?? ""
  );
  const [activeDisputeId, setActiveDisputeId] = useState<string | null>(
    sessionDisputes[0]?.disputeId ?? null
  );
  const [claims, setClaims] = useState<DisputeClaimResponse[]>(
    sessionDisputes[0]?.claims ?? []
  );
  const [total, setTotal] = useState(sessionDisputes[0]?.claims.length ?? 0);
  const [offset, setOffset] = useState(0);
  const [selectedClaim, setSelectedClaim] = useState<DisputeClaimResponse | null>(
    null
  );
  const [loading, setLoading] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<unknown>(null);
  const [queueSearch, setQueueSearch] = useState("");
  const [queueStatus, setQueueStatus] = useState("All statuses");

  const visibleDemoDisputes = DEMO_DISPUTES.filter((dispute) =>
    (queueStatus === "All statuses" || dispute.status === queueStatus) &&
    `${dispute.reference} ${dispute.payer} ${dispute.owner} ${dispute.service}`.toLowerCase().includes(queueSearch.toLowerCase())
  );

  async function fetchDispute(disputeId: string, pageOffset: number) {
    setLoading(true);
    setApiError(null);
    try {
      const res = await disputeService.listDisputeClaims(disputeId, {
        limit: pageSize,
        offset: pageOffset,
      });
      setActiveDisputeId(disputeId);
      setClaims(res.items);
      setTotal(res.total);
      setSelectedClaim(null);
      onDisputeLoaded(disputeId, res.items);
    } catch (err) {
      setApiError(err);
    } finally {
      setLoading(false);
    }
  }

  async function handleLookup(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    const trimmed = disputeInput.trim();
    if (!isValidUuid(trimmed)) {
      setFormError("Please enter a valid Dispute Reference identifier.");
      return;
    }
    setOffset(0);
    await fetchDispute(trimmed, 0);
  }

  async function handleInspectClaim(claim: DisputeClaimResponse) {
    setApiError(null);
    try {
      const detail = await disputeService.getDisputeClaim(
        claim.dispute_id,
        claim.dispute_claim_id
      );
      setSelectedClaim(detail);
    } catch (err) {
      setApiError(err);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[#16325b]">
            Dispute queue
          </h1>
          <p className="text-sm text-slate-600">
            Prioritize dispute work and open persisted claims when you have a dispute reference.
          </p>
        </div>

        {activeDisputeId && (
          <button
            type="button"
            onClick={() => onAddClaimToDispute(activeDisputeId)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c]"
          >
            <FilePlus2 className="h-4 w-4" />
            Link Registered Claim
          </button>
        )}
      </div>

      <section className="surface overflow-hidden">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div><h2 className="text-sm font-semibold text-slate-900">Operational dispute queue</h2><p className="mt-1 text-xs text-slate-500">Search and filter sample work items. These rows are illustrative and are not connected to persisted disputes.</p></div>
          <span className="rounded-full bg-amber-50 px-2.5 py-1 text-[10px] font-semibold text-amber-900">DEMO DATA</span>
        </div>
        <div className="flex flex-wrap gap-2 p-4">
          <label className="relative min-w-52 flex-1"><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input aria-label="Search sample disputes" value={queueSearch} onChange={(event) => setQueueSearch(event.target.value)} placeholder="Search reference, payer, owner" className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-xs"/></label>
          <label className="sr-only" htmlFor="demo-dispute-status">Filter sample disputes by status</label><select id="demo-dispute-status" value={queueStatus} onChange={(event) => setQueueStatus(event.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs"><option>All statuses</option>{[...new Set(DEMO_DISPUTES.map((item) => item.status))].map((status) => <option key={status}>{status}</option>)}</select>
        </div>
        <div className="overflow-x-auto px-4 pb-4"><table className="w-full min-w-[760px] text-left text-xs"><thead className="border-b border-slate-200 text-[10px] uppercase tracking-wide text-slate-500"><tr>{["Dispute reference", "Payer", "Claims", "Disputed amount", "Status", "Deadline", "Priority", "Owner", ""].map((label) => <th key={label || "action"} className="px-3 py-3">{label}</th>)}</tr></thead><tbody>{visibleDemoDisputes.map((dispute) => <tr key={dispute.id} className="table-row border-b border-slate-100"><td className="px-3 py-3 font-semibold text-slate-900">{dispute.reference}</td><td className="px-3 py-3 text-slate-700">{dispute.payer}</td><td className="px-3 py-3">{dispute.claimCount}</td><td className="px-3 py-3 font-semibold tabular-nums">{formatMoney(dispute.disputedAmount, "USD")}</td><td className="px-3 py-3"><StatusBadge value={dispute.status}/></td><td className="px-3 py-3">{dispute.dueLabel}</td><td className="px-3 py-3"><span className={dispute.priority === "High" ? "font-semibold text-rose-700" : "text-slate-600"}>{dispute.priority}</span></td><td className="px-3 py-3">{dispute.owner}</td><td className="px-3 py-3"><button type="button" onClick={() => onOpenDemoWorkspace(dispute.id)} className="whitespace-nowrap font-semibold text-blue-800 hover:underline">Open workspace</button></td></tr>)}</tbody></table>{visibleDemoDisputes.length === 0 && <div className="py-8 text-center text-xs text-slate-500">No sample disputes match your filters.</div>}</div>
      </section>

      <details className="surface p-4">
        <summary className="cursor-pointer text-xs font-semibold text-slate-800">Retrieve persisted dispute claims by reference</summary>
      {/* Explicit Backend Capability Notice */}
      <div className="flex items-start gap-2.5 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-xs text-sky-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
        <div>
          <strong>Current Platform Capability Note:</strong> The backend does not yet
          provide a global dispute directory or dispute-header metadata endpoint
          (dispute status and dispute creation dates live on the dispute record itself).
          Enter a Dispute Reference below to retrieve its persisted canonical claims.
        </div>
      </div>

      {/* Dispute Search */}
      <form
        onSubmit={handleLookup}
        className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
      >
        <div className="min-w-72 flex-1">
          <label className="block text-xs font-medium text-slate-700">
            Dispute Reference
          </label>
          <input
            type="text"
            value={disputeInput}
            onChange={(e) => setDisputeInput(e.target.value)}
            placeholder="Enter dispute reference..."
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-[#1e4d8c] focus:outline-none"
          />
        </div>
        <button
          type="submit"
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-2 text-sm font-semibold text-white hover:bg-[#1e4d8c] disabled:opacity-50"
        >
          <Search className="h-4 w-4" />
          {loading ? "Loading..." : "Open Dispute"}
        </button>
      </form>

      {sessionDisputes.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-medium text-slate-500">Recent in session:</span>
          {sessionDisputes.map((d) => (
            <button
              key={d.disputeId}
              type="button"
              onClick={() => {
                setDisputeInput(d.disputeId);
                setOffset(0);
                void fetchDispute(d.disputeId, 0);
              }}
              className={`rounded-lg border px-2.5 py-1 font-medium ${
                activeDisputeId === d.disputeId
                  ? "border-[#1e4d8c] bg-blue-50 text-[#16325b]"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {maskIdentifier(d.disputeId, maskSensitiveRefs)} ({d.claims.length}{" "}
              claims)
            </button>
          ))}
        </div>
      )}

      {formError && <ErrorBanner error={formError} title="Invalid Dispute Reference" />}
      <ErrorBanner error={apiError} title="Unable to retrieve dispute claims" />

      {loading ? (
        <LoadingState label="Retrieving dispute claims..." />
      ) : !activeDisputeId ? (
        <EmptyState
          title="No dispute selected"
          description="Enter a Dispute Reference above to inspect associated claims and trigger manual analysis."
        />
      ) : (
        <div className="space-y-4">
          {/* Active Dispute Summary Bar */}
          <div className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4 text-xs shadow-xs sm:grid-cols-4">
            <div>
              <div className="text-slate-500">Dispute Reference</div>
              <div className="mt-1 font-semibold text-slate-900">
                {maskIdentifier(activeDisputeId, maskSensitiveRefs)}
              </div>
            </div>
            <div>
              <div className="text-slate-500">Associated Claims</div>
              <div className="mt-1 text-base font-bold text-slate-900">{total}</div>
            </div>
            <div>
              <div className="text-slate-500">Dispute Status</div>
              <div className="mt-1 text-slate-600">
                Not exposed by backend claims API
              </div>
            </div>
            <div>
              <div className="text-slate-500">Latest Claim Timestamp</div>
              <div className="mt-1 text-slate-800">
                {claims[0]?.created_at ? formatTimestamp(claims[0].created_at) : "—"}
              </div>
            </div>
          </div>

          {claims.length === 0 ? (
            <EmptyState
              title="No canonical claims linked to this dispute"
              description="Open Claims Explorer to link an internally registered claim."
              action={
                <button
                  type="button"
                  onClick={() => onAddClaimToDispute(activeDisputeId)}
                  className="rounded-lg bg-[#16325b] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c]"
                >
                  Link Registered Claim
                </button>
              }
            />
          ) : (
            <div className="grid gap-5 xl:grid-cols-12">
              <div className="space-y-3 xl:col-span-7">
                <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-xs">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                      <tr>
                        <th className="px-3 py-2.5">Claim Reference</th>
                        <th className="px-3 py-2.5">Status</th>
                        <th className="px-3 py-2.5">Billed</th>
                        <th className="px-3 py-2.5">Paid</th>
                        <th className="px-3 py-2.5">Created</th>
                        <th className="px-3 py-2.5">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {claims.map((claim) => {
                        const isSelected =
                          selectedClaim?.dispute_claim_id === claim.dispute_claim_id;
                        return (
                          <tr
                            key={claim.dispute_claim_id}
                            onClick={() => void handleInspectClaim(claim)}
                            className={`cursor-pointer ${
                              isSelected ? "bg-blue-50/70" : "hover:bg-slate-50"
                            }`}
                          >
                            <td className="px-3 py-2.5 font-semibold text-slate-900">
                              {claim.claim_number}
                              <div className="text-[11px] font-normal text-slate-500">
                                {claim.lines.length} service line(s)
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              <StatusBadge value={claim.claim_status ?? "PERSISTED"} />
                            </td>
                            <td className="px-3 py-2.5 font-medium">
                              {formatMoney(claim.billed_amount, claim.currency)}
                            </td>
                            <td className="px-3 py-2.5">
                              {formatMoney(claim.paid_amount, claim.currency)}
                            </td>
                            <td className="px-3 py-2.5 text-slate-600">
                              {formatDate(claim.created_at)}
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="flex gap-2">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onOpenClaimDetail(
                                      "CANONICAL",
                                      claim.dispute_claim_id,
                                      claim.dispute_id
                                    );
                                  }}
                                  className="font-semibold text-[#1e4d8c] hover:underline"
                                >
                                  Details
                                </button>
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onRunAnalysis("CANONICAL", claim.dispute_claim_id);
                                  }}
                                  className="font-medium text-slate-600 hover:underline"
                                >
                                  Analyze
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <PaginationBar
                  total={total}
                  limit={pageSize}
                  offset={offset}
                  loading={loading}
                  onPageChange={(next) => {
                    setOffset(next);
                    void fetchDispute(activeDisputeId, next);
                  }}
                />
              </div>

              <div className="xl:col-span-5">
                <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
                  {!selectedClaim ? (
                    <p className="py-10 text-center text-slate-500">
                      Click any claim row to preview its service lines and actions.
                    </p>
                  ) : (
                    <div className="space-y-4">
                      <div className="flex items-start justify-between border-b border-slate-100 pb-3">
                        <div>
                          <div className="text-slate-500">Claim Reference</div>
                          <div className="text-sm font-bold text-slate-900">
                            {selectedClaim.claim_number}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            onRunAnalysis(
                              "CANONICAL",
                              selectedClaim.dispute_claim_id
                            )
                          }
                          className="inline-flex items-center gap-1 rounded-lg bg-[#16325b] px-3 py-1.5 font-semibold text-white hover:bg-[#1e4d8c]"
                        >
                          <Activity className="h-3.5 w-3.5" />
                          Run Analysis
                        </button>
                      </div>

                      <div className="overflow-x-auto rounded-lg border border-slate-200">
                        <table className="min-w-full divide-y divide-slate-200">
                          <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                            <tr>
                              <th className="px-2.5 py-1.5">Line</th>
                              <th className="px-2.5 py-1.5">Procedure</th>
                              <th className="px-2.5 py-1.5">POS</th>
                              <th className="px-2.5 py-1.5">Billed</th>
                              <th className="px-2.5 py-1.5">Paid</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100">
                            {selectedClaim.lines.map((line) => (
                              <tr key={line.line_item_id}>
                                <td className="px-2.5 py-1.5">#{line.line_number}</td>
                                <td className="px-2.5 py-1.5 font-medium">
                                  {line.service_code ?? "—"}
                                </td>
                                <td className="px-2.5 py-1.5">
                                  {line.place_of_service ?? "—"}
                                </td>
                                <td className="px-2.5 py-1.5">
                                  {formatMoney(
                                    line.billed_amount,
                                    line.currency ?? selectedClaim.currency
                                  )}
                                </td>
                                <td className="px-2.5 py-1.5">
                                  {formatMoney(
                                    line.paid_amount,
                                    line.currency ?? selectedClaim.currency
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
      </details>
    </div>
  );
}

