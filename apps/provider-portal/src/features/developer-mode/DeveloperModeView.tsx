import { useState } from "react";
import { Code2, Search, ShieldAlert } from "lucide-react";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { JsonViewer } from "../../components/common/JsonViewer";
import { StatusBadge } from "../../components/common/StatusBadge";
import { analysisService } from "../../services/analysisService";
import { getApiBaseUrlLabel } from "../../services/api/client";
import { claimIntakeMonitorService } from "../../services/claimIntakeMonitorService";
import type { DevTraceEntry } from "../../types/ui";
import { formatTimestamp, isValidUuid } from "../../utils/format";
import type { AuthUser } from "../../auth/authState";

export function DeveloperModeView({ user }: { user: AuthUser }) {
  const hasDeveloperPermission = user.permissions.includes("user:manage") || user.permissions.includes("role:assign");
  const [section, setSection] = useState<"A01" | "A02">("A01");

  const [a01IntakeId, setA01IntakeId] = useState("");
  const [a01Response, setA01Response] = useState<unknown>(null);
  const [a01Loading, setA01Loading] = useState(false);
  const [a01Error, setA01Error] = useState<unknown>(null);

  // A02 raw testing
  const [a02IntakeId, setA02IntakeId] = useState("");
  const [a02DisputeClaimId, setA02DisputeClaimId] = useState("");
  const [a02AnalysisId, setA02AnalysisId] = useState("");
  const [a02Response, setA02Response] = useState<unknown>(null);
  const [a02Loading, setA02Loading] = useState(false);
  const [a02Error, setA02Error] = useState<unknown>(null);

  const [traces, setTraces] = useState<DevTraceEntry[]>([]);

  if (!hasDeveloperPermission) {
    return <section className="surface mx-auto max-w-2xl p-6"><div className="flex items-start gap-3"><ShieldAlert className="h-5 w-5 shrink-0 text-amber-700"/><div><h1 className="text-lg font-semibold text-slate-900">Developer access restricted</h1><p className="mt-2 text-sm leading-relaxed text-slate-600">Technical diagnostics and raw request tools require the user management or role assignment permission. Access is also enforced by the backend for protected API operations.</p></div></div></section>;
  }

  function appendTrace(entry: Omit<DevTraceEntry, "id" | "timestamp">) {
    setTraces((prev) => [
      {
        ...entry,
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        timestamp: new Date().toISOString(),
      },
      ...prev.slice(0, 14),
    ]);
  }

  async function handleInspectA01() {
    const intakeId = a01IntakeId.trim();
    if (!isValidUuid(intakeId)) {
      setA01Error(new Error("Enter a valid intake UUID."));
      return;
    }
    setA01Error(null);
    setA01Response(null);
    setA01Loading(true);
    const started = performance.now();
    const trace = {
      agent: "A01 Claim Intake" as const,
      action: "GET /claim-intake-monitor/{intake_id}",
      inputSource: "STAGED" as const,
      sourceRef: intakeId,
    };
    try {
      setA01Response(await claimIntakeMonitorService.detail(intakeId));
      appendTrace({ ...trace, status: "SUCCESS", durationMs: Math.round(performance.now() - started), summary: "Received claim retrieved" });
    } catch (error) {
      setA01Error(error);
      appendTrace({ ...trace, status: "ERROR", durationMs: Math.round(performance.now() - started), summary: "Retrieval failed" });
    } finally {
      setA01Loading(false);
    }
  }

  async function runA02Call(
    actionLabel: string,
    sourceKind: "STAGED" | "CANONICAL",
    sourceRef: string,
    fn: () => Promise<unknown>
  ) {
    setA02Error(null);
    setA02Loading(true);
    const started = performance.now();
    try {
      const res = await fn();
      const durationMs = Math.round(performance.now() - started);
      setA02Response(res);
      if (
        res &&
        typeof res === "object" &&
        "analysis_id" in res &&
        typeof (res as { analysis_id?: unknown }).analysis_id === "string"
      ) {
        const rec = res as {
          analysis_id: string;
          analysis_status?: string;
          analysis_version?: number;
        };
        setA02AnalysisId(rec.analysis_id);
        appendTrace({
          agent: "A02 Claim Analysis",
          action: actionLabel,
          inputSource: sourceKind,
          sourceRef,
          status: "SUCCESS",
          durationMs,
          summary: `analysis_id=${rec.analysis_id} status=${rec.analysis_status ?? "OK"} v${rec.analysis_version ?? "?"}`,
        });
      } else {
        appendTrace({
          agent: "A02 Claim Analysis",
          action: actionLabel,
          inputSource: sourceKind,
          sourceRef,
          status: "SUCCESS",
          durationMs,
          summary: "Retrieval succeeded",
        });
      }
    } catch (err) {
      const durationMs = Math.round(performance.now() - started);
      setA02Error(err);
      appendTrace({
        agent: "A02 Claim Analysis",
        action: actionLabel,
        inputSource: sourceKind,
        sourceRef,
        status: "ERROR",
        durationMs,
        summary: "Request failed",
        errorDetail: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setA02Loading(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div>
            <h1 className="text-base font-bold text-amber-950">
              Developer Mode · Internal A01 & A02 Diagnostics
            </h1>
            <p className="text-xs text-amber-900">
              Calls the same backend APIs ({getApiBaseUrlLabel()}). Raw payloads and
              technical UUIDs are isolated here and hidden from Business Mode.
            </p>
          </div>
        </div>

        <div className="inline-flex rounded-lg border border-amber-300 bg-white p-1 text-xs">
          <button
            type="button"
            onClick={() => setSection("A01")}
            className={`rounded-md px-3 py-1 font-semibold ${section === "A01"
                ? "bg-slate-900 text-white"
                : "text-slate-700 hover:bg-slate-100"
              }`}
          >
            A01 Intake Inspection
          </button>
          <button
            type="button"
            onClick={() => setSection("A02")}
            className={`rounded-md px-3 py-1 font-semibold ${section === "A02"
                ? "bg-slate-900 text-white"
                : "text-slate-700 hover:bg-slate-100"
              }`}
          >
            A02 Execution & Retrieval
          </button>
        </div>
      </div>

      {section === "A01" ? (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Code2 className="h-4 w-4 text-slate-600" />
            Inspect a received claim
          </h2>
          <label className="block text-xs font-medium text-slate-700">
            Intake ID
            <input
              value={a01IntakeId}
              onChange={(event) => setA01IntakeId(event.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono"
            />
          </label>
          <ErrorBanner error={a01Error} title="A01 API Error" showHttpCode />
          <button
            type="button"
            disabled={a01Loading}
            onClick={() => void handleInspectA01()}
            className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
          >
            {a01Loading ? "Loading..." : "Inspect intake"}
          </button>
          {a01Response !== null && (
            <JsonViewer
              title="Raw A01 API Response"
              data={a01Response}
              defaultOpen
            />
          )}
        </div>
      ) : (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="grid gap-4 lg:grid-cols-3">
            {/* Staged A02 */}
            <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs">
              <div className="font-semibold text-slate-900">Staged (intake_id)</div>
              <input
                type="text"
                value={a02IntakeId}
                onChange={(e) => setA02IntakeId(e.target.value)}
                placeholder="intake_id UUID"
                className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
              />
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  disabled={!isValidUuid(a02IntakeId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "POST /claim-intakes/{id}/analysis",
                      "STAGED",
                      a02IntakeId.trim(),
                      () => analysisService.runStagedAnalysis(a02IntakeId.trim())
                    )
                  }
                  className="rounded bg-[#16325b] px-2.5 py-1 font-semibold text-white disabled:opacity-40"
                >
                  POST Run
                </button>
                <button
                  type="button"
                  disabled={!isValidUuid(a02IntakeId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "GET /claim-intakes/{id}/analysis/latest",
                      "STAGED",
                      a02IntakeId.trim(),
                      () =>
                        analysisService.getLatestStagedAnalysis(a02IntakeId.trim())
                    )
                  }
                  className="rounded border border-slate-300 px-2.5 py-1 font-medium disabled:opacity-40"
                >
                  GET Latest
                </button>
                <button
                  type="button"
                  disabled={!isValidUuid(a02IntakeId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "GET /claim-intakes/{id}/analysis/history",
                      "STAGED",
                      a02IntakeId.trim(),
                      () => analysisService.listStagedHistory(a02IntakeId.trim())
                    )
                  }
                  className="rounded border border-slate-300 px-2.5 py-1 font-medium disabled:opacity-40"
                >
                  GET History
                </button>
              </div>
            </div>

            {/* Canonical A02 */}
            <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs">
              <div className="font-semibold text-slate-900">
                Canonical (dispute_claim_id)
              </div>
              <input
                type="text"
                value={a02DisputeClaimId}
                onChange={(e) => setA02DisputeClaimId(e.target.value)}
                placeholder="dispute_claim_id UUID"
                className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
              />
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  disabled={!isValidUuid(a02DisputeClaimId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "POST /dispute-claims/{id}/analysis",
                      "CANONICAL",
                      a02DisputeClaimId.trim(),
                      () =>
                        analysisService.runCanonicalAnalysis(
                          a02DisputeClaimId.trim()
                        )
                    )
                  }
                  className="rounded bg-[#16325b] px-2.5 py-1 font-semibold text-white disabled:opacity-40"
                >
                  POST Run
                </button>
                <button
                  type="button"
                  disabled={!isValidUuid(a02DisputeClaimId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "GET /dispute-claims/{id}/analysis/latest",
                      "CANONICAL",
                      a02DisputeClaimId.trim(),
                      () =>
                        analysisService.getLatestCanonicalAnalysis(
                          a02DisputeClaimId.trim()
                        )
                    )
                  }
                  className="rounded border border-slate-300 px-2.5 py-1 font-medium disabled:opacity-40"
                >
                  GET Latest
                </button>
                <button
                  type="button"
                  disabled={!isValidUuid(a02DisputeClaimId) || a02Loading}
                  onClick={() =>
                    void runA02Call(
                      "GET /dispute-claims/{id}/analysis/history",
                      "CANONICAL",
                      a02DisputeClaimId.trim(),
                      () =>
                        analysisService.listCanonicalHistory(
                          a02DisputeClaimId.trim()
                        )
                    )
                  }
                  className="rounded border border-slate-300 px-2.5 py-1 font-medium disabled:opacity-40"
                >
                  GET History
                </button>
              </div>
            </div>

            {/* By Analysis ID */}
            <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-xs">
              <div className="font-semibold text-slate-900">
                Analysis Lookup (analysis_id)
              </div>
              <input
                type="text"
                value={a02AnalysisId}
                onChange={(e) => setA02AnalysisId(e.target.value)}
                placeholder="analysis_id UUID"
                className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs"
              />
              <button
                type="button"
                disabled={!isValidUuid(a02AnalysisId) || a02Loading}
                onClick={() =>
                  void runA02Call(
                    "GET /analysis/{analysis_id}",
                    "STAGED",
                    a02AnalysisId.trim(),
                    () => analysisService.getAnalysisById(a02AnalysisId.trim())
                  )
                }
                className="inline-flex items-center gap-1 rounded bg-slate-900 px-3 py-1 font-semibold text-white disabled:opacity-40"
              >
                <Search className="h-3 w-3" />
                GET By Analysis ID
              </button>
            </div>
          </div>

          <ErrorBanner error={a02Error} title="A02 API Error" showHttpCode />

          {a02Response !== null && (
            <JsonViewer
              title="Raw A02 API Response"
              data={a02Response}
              defaultOpen
            />
          )}
        </div>
      )}

      {/* Session Developer Execution Diagnostics */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="mb-3 text-sm font-semibold text-slate-900">
          In-Session Developer Execution Trace
        </h2>
        {traces.length === 0 ? (
          <p className="text-xs text-slate-500">
            Execute an A01 or A02 call in Developer Mode to record actual request
            diagnostics, client-measured round-trip duration, and responses.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-xs">
              <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                <tr>
                  <th className="px-3 py-2">Agent</th>
                  <th className="px-3 py-2">Endpoint / Action</th>
                  <th className="px-3 py-2">Input Source</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Client Duration</th>
                  <th className="px-3 py-2">Output / Error Summary</th>
                  <th className="px-3 py-2">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {traces.map((t) => (
                  <tr key={t.id}>
                    <td className="px-3 py-2 font-semibold text-slate-900">
                      {t.agent}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px]">{t.action}</td>
                    <td className="px-3 py-2 font-mono text-[11px]">
                      {t.inputSource} ({t.sourceRef})
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge
                        value={t.status}
                        tone={t.status === "SUCCESS" ? "emerald" : "rose"}
                      >
                        {t.status}
                      </StatusBadge>
                    </td>
                    <td className="px-3 py-2 font-mono">{t.durationMs} ms</td>
                    <td className="px-3 py-2">
                      {t.errorDetail ? (
                        <span className="text-rose-700">{t.errorDetail}</span>
                      ) : (
                        t.summary
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-600">
                      {formatTimestamp(t.timestamp)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

