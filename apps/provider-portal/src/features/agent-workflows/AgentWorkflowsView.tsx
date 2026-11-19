import { useEffect, useState } from "react";
import {
  AgentWorkflowDiagram,
  type WorkflowNodeSpec,
  type WorkflowNodeState,
} from "../../components/workflow/AgentWorkflowDiagram";
import { analysisService } from "../../services/analysisService";
import { claimService } from "../../services/claimService";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeSummaryResponse,
  DisputeClaimResponse,
} from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import { getBusinessStatusMeta } from "../../utils/businessMapping";
import { DEMO_AGENTS } from "../../data/operationsDemo";
import { ErrorBanner } from "../../components/common/ErrorBanner";

function buildWorkflowANodes(
  claim: ClaimIntakeSummaryResponse | null,
  analysis: ClaimAnalysisRecord | null
): WorkflowNodeSpec[] {
  if (!claim) {
    return [
      { id: "sub", label: "Provider claim receipt", caption: "Awaiting source transmission", state: "Pending" },
      { id: "a01", label: "A01 Claim Intake & Validation", caption: "Normalize & screen", state: "Pending" },
      { id: "val", label: "Claim Validation", caption: "Rules & duplicates", state: "Pending" },
      { id: "per", label: "Claim Persistence", caption: "Save staged claim", state: "Pending" },
      { id: "man", label: "Manual A02 Execution", caption: "User click required", state: "Requires User Action" },
      { id: "a02", label: "A02 Claim Analysis", caption: "Financial & anomaly", state: "Pending" },
      { id: "res", label: "Analysis Results", caption: "Review findings", state: "Pending" },
      { id: "his", label: "Analysis History", caption: "Versioned audit log", state: "Pending" },
    ];
  }

  const valState: WorkflowNodeState =
    claim.intake_status === "VALIDATION_FAILED" || claim.intake_status === "REFERENCE_FAILED"
      ? "Failed"
      : claim.intake_status === "DUPLICATE_REVIEW"
        ? "Warning"
        : "Completed";

  const a02State: WorkflowNodeState = !analysis
    ? "Pending"
    : analysis.analysis_status === "COMPLETED"
      ? "Completed"
      : "Failed";

  const manualState: WorkflowNodeState = analysis ? "Completed" : "Requires User Action";

  return [
    { id: "sub", label: "Provider claim receipt", caption: claim.source_claim_id, state: "Completed" },
    { id: "a01", label: "A01 Claim Intake & Validation", caption: claim.source_system, state: "Completed" },
    { id: "val", label: "Claim Validation", caption: getBusinessStatusMeta(claim.intake_status).label, state: valState },
    { id: "per", label: "Claim Persistence", caption: "Staged record saved", state: "Completed" },
    { id: "man", label: "Manual A02 Execution", caption: analysis ? "Triggered by user" : "Click Run Analysis", state: manualState },
    { id: "a02", label: "A02 Claim Analysis", caption: analysis ? `Version ${analysis.analysis_version}` : "Awaiting trigger", state: a02State },
    { id: "res", label: "Analysis Results", caption: analysis ? getBusinessStatusMeta(analysis.analysis_status).label : "Not generated", state: a02State },
    { id: "his", label: "Analysis History", caption: analysis ? "Snapshot stored" : "No snapshots yet", state: analysis ? "Completed" : "Pending" },
  ];
}

function buildWorkflowBNodes(
  claim: DisputeClaimResponse | null,
  analysis: ClaimAnalysisRecord | null
): WorkflowNodeSpec[] {
  if (!claim) {
    return [
      { id: "dsp", label: "Existing Dispute", caption: "Select dispute record", state: "Pending" },
      { id: "add", label: "Add Claim", caption: "Select a registered claim", state: "Pending" },
      { id: "a01", label: "A01 Claim Intake & Validation", caption: "Align & validate", state: "Pending" },
      { id: "per", label: "Canonical Claim Persistence", caption: "Attach to dispute", state: "Pending" },
      { id: "man", label: "Manual A02 Execution", caption: "User click required", state: "Requires User Action" },
      { id: "a02", label: "A02 Claim Analysis", caption: "Financial & CARC audit", state: "Pending" },
      { id: "res", label: "Analysis Results", caption: "Review findings", state: "Pending" },
      { id: "his", label: "Analysis History", caption: "Versioned audit log", state: "Pending" },
    ];
  }

  const a02State: WorkflowNodeState = !analysis
    ? "Pending"
    : analysis.analysis_status === "COMPLETED"
      ? "Completed"
      : "Failed";

  return [
    { id: "dsp", label: "Existing Dispute", caption: "Dispute linked", state: "Completed" },
    { id: "add", label: "Add Claim", caption: claim.claim_number, state: "Completed" },
    { id: "a01", label: "A01 Claim Intake & Validation", caption: "Alignment passed", state: "Completed" },
    { id: "per", label: "Canonical Claim Persistence", caption: "Saved to dispute", state: "Completed" },
    { id: "man", label: "Manual A02 Execution", caption: analysis ? "Triggered by user" : "Click Run Analysis", state: analysis ? "Completed" : "Requires User Action" },
    { id: "a02", label: "A02 Claim Analysis", caption: analysis ? `v${analysis.analysis_version}` : "Awaiting trigger", state: a02State },
    { id: "res", label: "Analysis Results", caption: analysis ? analysis.analysis_status : "Not generated", state: a02State },
    { id: "his", label: "Analysis History", caption: analysis ? "Snapshot stored" : "No snapshots yet", state: analysis ? "Completed" : "Pending" },
  ];
}

export function AgentWorkflowsView({
  sessionDisputes,
}: {
  sessionDisputes: SessionDisputeRecord[];
}) {
  const [stagedClaims, setStagedClaims] = useState<ClaimIntakeSummaryResponse[]>([]);
  const [selectedStagedId, setSelectedStagedId] = useState("");
  const [stagedAnalysis, setStagedAnalysis] = useState<ClaimAnalysisRecord | null>(
    null
  );

  const canonicalClaims = sessionDisputes.flatMap((d) => d.claims);
  const [selectedCanonId, setSelectedCanonId] = useState("");
  const [canonAnalysis, setCanonAnalysis] = useState<ClaimAnalysisRecord | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);

  useEffect(() => {
    claimService
      .listStagedClaims({ limit: 25, offset: 0 })
      .then((res) => {
        setStagedClaims(res.items);
        if (res.items.length > 0) {
          setSelectedStagedId(res.items[0].intake_id);
        }
      })
      .catch((error: unknown) => setLoadError(error));
  }, []);

  useEffect(() => {
    if (!selectedStagedId) {
      setStagedAnalysis(null);
      return;
    }
    analysisService
      .getLatestStagedAnalysis(selectedStagedId)
      .then((rec) => setStagedAnalysis(rec))
      .catch((error: unknown) => {
        setStagedAnalysis(null);
        if (!(error && typeof error === "object" && "status" in error && error.status === 404)) setLoadError(error);
      });
  }, [selectedStagedId]);

  useEffect(() => {
    if (!selectedCanonId) {
      setCanonAnalysis(null);
      return;
    }
    analysisService
      .getLatestCanonicalAnalysis(selectedCanonId)
      .then((rec) => setCanonAnalysis(rec))
      .catch((error: unknown) => {
        setCanonAnalysis(null);
        if (!(error && typeof error === "object" && "status" in error && error.status === 404)) setLoadError(error);
      });
  }, [selectedCanonId]);

  const activeStagedClaim =
    stagedClaims.find((c) => c.intake_id === selectedStagedId) ?? null;
  const activeCanonClaim =
    canonicalClaims.find((c) => c.dispute_claim_id === selectedCanonId) ?? null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-[#16325b]">Agent Workflows</h1>
        <p className="text-sm text-slate-600">
          Inspect live progress across Claim Intake and Existing Dispute workflows. A02
          Claim Analysis requires explicit user initiation and never auto-runs after
          intake.
        </p>
      </div>

      <ErrorBanner error={loadError} title="Workflow state could not be loaded" />
      <section className="surface overflow-hidden">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4"><div><h2 className="text-sm font-semibold text-slate-900">Agent directory</h2><p className="mt-1 text-xs text-slate-500">Responsibilities and contracts; state labels describe implementation coverage, not current execution telemetry.</p></div><span className="rounded-full bg-slate-100 px-2.5 py-1 text-[10px] font-semibold text-slate-700">CAPABILITY CATALOG</span></div>
        <div className="grid gap-3 p-4 md:grid-cols-2 xl:grid-cols-3">{DEMO_AGENTS.map((agent) => <article key={agent.id} className="rounded-xl border border-slate-200 p-4"><div className="flex items-start justify-between gap-2"><div><span className="font-mono text-[10px] font-bold text-blue-800">{agent.id}</span><h3 className="mt-1 text-sm font-semibold text-slate-900">{agent.name}</h3></div><span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${agent.state === "Implemented" ? "bg-emerald-50 text-emerald-800" : "bg-slate-100 text-slate-600"}`}>{agent.state}</span></div><p className="mt-2 text-xs leading-relaxed text-slate-600">{agent.detail}</p><dl className="mt-3 grid grid-cols-2 gap-2 border-t border-slate-100 pt-3 text-[11px]"><div><dt className="text-slate-400">Input</dt><dd className="mt-0.5 font-medium text-slate-700">{agent.input}</dd></div><div><dt className="text-slate-400">Output</dt><dd className="mt-0.5 font-medium text-slate-700">{agent.output}</dd></div></dl></article>)}</div>
      </section>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs">
          <label className="font-semibold text-slate-800">
            Track Staged Claim State:
          </label>
          <select
            value={selectedStagedId}
            onChange={(e) => setSelectedStagedId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5"
          >
            <option value="">Pipeline Template (No claim selected)</option>
            {stagedClaims.map((c) => (
              <option key={c.intake_id} value={c.intake_id}>
                {c.source_claim_id} ({getBusinessStatusMeta(c.intake_status).label})
              </option>
            ))}
          </select>
        </div>

        <AgentWorkflowDiagram
          title="Workflow A — New Claim"
          subtitle="Independent pre-dispute intake followed by manual A02 analysis."
          nodes={buildWorkflowANodes(activeStagedClaim, stagedAnalysis)}
        />
      </div>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs">
          <label className="font-semibold text-slate-800">
            Track Existing Dispute Claim State:
          </label>
          <select
            value={selectedCanonId}
            onChange={(e) => setSelectedCanonId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5"
          >
            <option value="">
              {canonicalClaims.length === 0
                ? "Pipeline Template (Load a dispute in Disputes to inspect live claim state)"
                : "Pipeline Template (No dispute claim selected)"}
            </option>
            {canonicalClaims.map((c) => (
              <option key={c.dispute_claim_id} value={c.dispute_claim_id}>
                {c.claim_number}
              </option>
            ))}
          </select>
        </div>

        <AgentWorkflowDiagram
          title="Workflow B — Existing Dispute"
          subtitle="Direct dispute-linked intake followed by manual A02 analysis."
          nodes={buildWorkflowBNodes(activeCanonClaim, canonAnalysis)}
        />
      </div>
    </div>
  );
}

