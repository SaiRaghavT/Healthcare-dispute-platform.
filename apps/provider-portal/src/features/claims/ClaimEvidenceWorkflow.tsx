import { useEffect, useState } from "react";
import { canonicalClaimService, type CanonicalAnalysisRecord } from "../../services/canonicalClaimService";
import { underpaymentService } from "../../services/underpaymentService";
import type { UnderpaymentAssessmentDetailResponse } from "../../types/providerPreidr";
import { formatMoney, isValidUuid } from "../../utils/format";
import { UnderpaymentAssessmentView } from "../underpayment/UnderpaymentAssessmentView";

const control = "rounded-md border border-slate-300 px-3 py-2 text-sm disabled:opacity-50";

export function ClaimEvidenceWorkflow({
  provider, claimId, ready, canAssociate, canAnalyze, canViewAnalysis, canAssess, canViewAssessment, onAssociated,
}: {
  provider: string | null | undefined;
  claimId?: string;
  ready: boolean;
  canAssociate: boolean;
  canAnalyze: boolean;
  canViewAnalysis: boolean;
  canAssess: boolean;
  canViewAssessment: boolean;
  onAssociated: () => void;
}) {
  const [adjudicationId, setAdjudicationId] = useState("");
  const [analyses, setAnalyses] = useState<CanonicalAnalysisRecord[]>();
  const [analysisId, setAnalysisId] = useState("");
  const [assessment, setAssessment] = useState<UnderpaymentAssessmentDetailResponse | null>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const selectedAnalysis = analyses?.find((item) => item.analysis_id === analysisId) ?? analyses?.[0];

  useEffect(() => {
    if (!provider || !claimId || !canViewAnalysis) return;
    let cancelled = false;
    canonicalClaimService.history(provider, claimId).then(
      (value) => { if (!cancelled) setAnalyses((current) => current ?? value.items); },
      (cause: unknown) => { if (!cancelled) setError(cause instanceof Error ? cause.message : "Unable to load A02 history."); },
    );
    return () => { cancelled = true; };
  }, [provider, claimId, canViewAnalysis]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The operation failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="my-4 space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4" aria-label="Claim workflow">
      <h3 className="font-semibold text-[#16325b]">Claim workflow</h3>
      <ol className="grid gap-3 lg:grid-cols-2">
        <li className="rounded border bg-white p-3">
          <h4 className="font-semibold">A01 · Claim intake</h4>
          <p>{claimId ? "Internally registered" : "Claim received · Internal registration pending"}</p>
        </li>
        <li className="space-y-2 rounded border bg-white p-3">
          <h4 className="font-semibold">Document intake · Payer ERA/835</h4>
          <p>{ready ? "Accepted payer remittance linked." : "Waiting for accepted payer remittance from the remittance integration."}</p>
          {provider && claimId && canAssociate && <form className="space-y-2" onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await canonicalClaimService.associateRemittance(provider, claimId, adjudicationId.trim());
              onAssociated();
            });
          }}>
            <label className="block">Stored adjudication record ID
              <input className={control + " mt-1 block w-full"} value={adjudicationId} onChange={(event) => setAdjudicationId(event.target.value)} />
            </label>
            <button className={control} disabled={busy || !isValidUuid(adjudicationId.trim())}>Associate payer remittance</button>
          </form>}
        </li>
        <li className="space-y-2 rounded border bg-white p-3">
          <h4 className="font-semibold">A02 · Claim analysis</h4>
          <p>{ready ? "Ready to run with accepted payer evidence." : "Requires internal registration and accepted payer remittance."}</p>
          {provider && claimId && canAnalyze && (
            <button className={control} disabled={busy || !ready} onClick={() => void run(async () => {
              const result = await canonicalClaimService.analyze(provider, claimId);
              setAnalyses((current) => [result, ...(current ?? []).filter((item) => item.analysis_id !== result.analysis_id)]);
              setAnalysisId(result.analysis_id);
              setAssessment(undefined);
              setNotice("A02 analysis saved.");
            })}>Run A02 analysis</button>
          )}
          {selectedAnalysis && <label className="block">A02 snapshot
            <select className={control + " ml-2"} value={selectedAnalysis.analysis_id} disabled={busy} onChange={(event) => {
              setAnalysisId(event.target.value);
              setAssessment(undefined);
            }}>
              {analyses?.map((item) => <option key={item.analysis_id} value={item.analysis_id}>Version {item.analysis_version} · {item.analysis_status ?? "Status unavailable"}</option>)}
            </select>
          </label>}
          {selectedAnalysis?.financial && <p>Allowed {formatMoney(selectedAnalysis.financial.allowed_amount_effective, selectedAnalysis.financial.currency)} · Paid {formatMoney(selectedAnalysis.financial.paid_amount_effective, selectedAnalysis.financial.currency)}</p>}
        </li>
        <li className="space-y-2 rounded border bg-white p-3">
          <h4 className="font-semibold">A03 · Underpayment assessment</h4>
          <p>{selectedAnalysis?.analysis_status === "COMPLETED" ? `Uses A02 version ${selectedAnalysis.analysis_version}.` : "Requires a completed A02 snapshot."}</p>
          {selectedAnalysis?.analysis_status === "COMPLETED" && canAssess &&
            <button className={control} disabled={busy} onClick={() => void run(async () => {
              setAssessment(await underpaymentService.executeIndependentAssessment(selectedAnalysis.analysis_id));
            })}>Run A03 assessment</button>}
          {selectedAnalysis && canViewAssessment &&
            <button className={control} disabled={busy} onClick={() => void run(async () => {
              const history = await underpaymentService.independentHistory(selectedAnalysis.analysis_id);
              setAssessment(history.items[0] ?? null);
            })}>View latest A03 assessment</button>}
          {assessment === null && <p>No saved A03 assessment for this snapshot.</p>}
        </li>
      </ol>
      {busy && <p role="status">Working…</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      {assessment && <UnderpaymentAssessmentView assessment={assessment} />}
    </section>
  );
}
