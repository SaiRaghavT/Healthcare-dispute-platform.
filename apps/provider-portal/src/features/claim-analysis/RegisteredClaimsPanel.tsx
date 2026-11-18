import { useEffect, useState } from "react";
import { canonicalClaimService, type CanonicalClaimRecord, type CanonicalAnalysisRecord } from "../../services/canonicalClaimService";
import { claimIntakeMonitorService } from "../../services/claimIntakeMonitorService";
import { formatMoney } from "../../utils/format";
import { underpaymentService } from "../../services/underpaymentService";
import { UnderpaymentAssessmentView } from "../underpayment/UnderpaymentAssessmentView";
import type { UnderpaymentAssessmentDetailResponse } from "../../types/providerPreidr";

export function RegisteredClaimsPanel() {
  const [provider, setProvider] = useState("");
  const [claims, setClaims] = useState<CanonicalClaimRecord[]>([]);
  const [selected, setSelected] = useState("");
  const [result, setResult] = useState<CanonicalAnalysisRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [remittance, setRemittance] = useState("");
  const [notice, setNotice] = useState("");
  const [assessment, setAssessment] = useState<UnderpaymentAssessmentDetailResponse | null>(null);
  const [history, setHistory] = useState<UnderpaymentAssessmentDetailResponse[]>([]);
  const [analyses, setAnalyses] = useState<CanonicalAnalysisRecord[]>([]);
  const [dispute, setDispute] = useState("");
  const [linkReason, setLinkReason] = useState("");
  const [readiness, setReadiness] = useState<{ claimId: string; ready: boolean }>();
  const [readinessRefresh, setReadinessRefresh] = useState(0);
  const selectedClaim = claims.find((claim) => claim.canonical_claim_id === selected);

  useEffect(() => {
    if (!selectedClaim) return;
    let cancelled = false;
    setReadiness(undefined);
    claimIntakeMonitorService.detail(selectedClaim.intake_id).then(
      (detail) => { if (!cancelled) setReadiness({ claimId: selectedClaim.canonical_claim_id, ready: detail.a02_ready }); },
      (cause: unknown) => { if (!cancelled) setError(cause instanceof Error ? cause.message : "A02 readiness could not be loaded."); },
    );
    return () => { cancelled = true; };
  }, [selectedClaim, readinessRefresh]);

  const canRun = readiness?.claimId === selected && readiness.ready;
  async function linkDispute() {
    setBusy(true); setError(""); setNotice("");
    try {
      await canonicalClaimService.linkDispute(provider.trim(), selected, dispute.trim(), linkReason.trim());
      setNotice("Explicit dispute linkage recorded. Independent claims and A02 snapshots are preserved.");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Dispute linkage failed."); }
    finally { setBusy(false); }
  }
  async function associate() {
    setBusy(true); setError(""); setNotice("");
    try {
      await canonicalClaimService.associateRemittance(provider.trim(), selected, remittance.trim());
      setReadinessRefresh((value) => value + 1);
      setResult(null); setAssessment(null); setHistory([]); setAnalyses([]);
      setNotice("Remittance association recorded. Run A02 explicitly to capture the accepted evidence in a new snapshot.");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Association failed."); }
    finally { setBusy(false); }
  }
  async function underpayment(readHistory = false) {
    if (!result) return;
    setBusy(true); setError("");
    try {
      if (readHistory) setHistory((await underpaymentService.independentHistory(result.analysis_id)).items);
      else setAssessment(await underpaymentService.executeIndependentAssessment(result.analysis_id));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Underpayment assessment failed."); }
    finally { setBusy(false); }
  }
  async function loadAnalyses() {
    setBusy(true); setError("");
    try { setAnalyses((await canonicalClaimService.history(provider.trim(), selected)).items); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Analysis history failed."); }
    finally { setBusy(false); }
  }
  async function action(run: boolean) {
    setBusy(true); setError(""); setNotice(""); setAssessment(null); setHistory([]); setAnalyses([]);
    try {
      if (run) setResult(await canonicalClaimService.analyze(provider.trim(), selected));
      else { const rows = await canonicalClaimService.list(provider.trim()); setClaims(rows.items); setSelected(""); setResult(null); }
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Canonical claim request failed."); }
    finally { setBusy(false); }
  }
  return <section className="space-y-3 rounded-xl border border-blue-200 bg-blue-50 p-5" aria-label="Registered canonical claim analysis">
    <h2 className="font-semibold">Registered canonical claims</h2>
    <p className="text-sm">Analyze registered claims with accepted payer remittance.</p>
    <label className="block text-sm">Provider organization ID
      <input className="ml-2 rounded border p-2" value={provider} disabled={busy} onChange={event => { setProvider(event.target.value); setClaims([]); setSelected(""); setResult(null); setAssessment(null); setHistory([]); setAnalyses([]); setNotice(""); setRemittance(""); }} />
    </label>
    <button type="button" onClick={() => void action(false)} disabled={busy || !provider.trim()} className="rounded border bg-white px-3 py-2 disabled:opacity-50">Load registered claims</button>
    {claims.length > 0 && <>
      <label className="block text-sm">Registered claim
        <select disabled={busy} className="ml-2 rounded border p-2" value={selected} onChange={event => { setSelected(event.target.value); setResult(null); setAssessment(null); setHistory([]); setAnalyses([]); setNotice(""); setRemittance(""); }}>
          <option value="">Select a registered claim</option>
          {claims.map(claim => <option key={claim.canonical_claim_id} value={claim.canonical_claim_id}>{claim.source_claim_id} — {claim.source_system} · registration {claim.registration_version ?? 1}{claim.resource_version ? ` · source ${claim.resource_version}` : ""}</option>)}
        </select>
      </label>
      <button type="button" onClick={() => void action(true)} disabled={busy || !canRun} className="rounded bg-blue-800 px-3 py-2 text-white disabled:opacity-50">Run A02 on registered claim</button>
      {selected && readiness?.claimId === selected && !readiness.ready && <p className="text-sm">Awaiting accepted payer remittance.</p>}
      <button type="button" onClick={() => void loadAnalyses()} disabled={busy || !selected} className="rounded border bg-white px-3 py-2">Load A02 snapshot history</button>
      {analyses.map(row => <button type="button" disabled={busy} key={row.analysis_id} onClick={() => { setResult(row); setAssessment(null); setHistory([]); }} className="block rounded border bg-white p-2">Select A02 version {row.analysis_version}</button>)}
      <label className="block text-sm">Accepted adjudication record ID
        <input value={remittance} disabled={busy} onChange={event => setRemittance(event.target.value)} className="ml-2 rounded border p-2" />
      </label>
      <p className="text-sm">Associate an existing ERA record after reviewing its provider, payer and claim identity. The server validates stored evidence; no payment amounts are entered here.</p>
      <button type="button" disabled={busy || !selected || !remittance.trim()} onClick={() => { if (window.confirm("Associate this stored adjudication with the selected registered claim?")) void associate(); }} className="rounded border bg-white px-3 py-2">Review and associate remittance</button>
      <details className="rounded border bg-white p-3 text-sm">
        <summary>Optional later dispute linkage</summary>
        <p>A01, A02 and A03 do not require this step. An authorized reviewer can link a registered claim to an existing dispute for the same provider and payer.</p>
        <label className="block">Existing dispute ID<input value={dispute} disabled={busy} onChange={event => setDispute(event.target.value)} className="ml-2 rounded border p-2" /></label>
        <label className="block">Linkage reason<input value={linkReason} maxLength={2000} disabled={busy} onChange={event => setLinkReason(event.target.value)} className="ml-2 rounded border p-2" /></label>
        <button type="button" disabled={busy || !selected || !dispute.trim() || !linkReason.trim()} onClick={() => { if (window.confirm("Authorize this claim-to-dispute linkage? This decision is audited.")) void linkDispute(); }} className="rounded border px-3 py-2">Authorize dispute linkage</button>
      </details>
    </>}
    {error && <p role="alert" className="text-red-800">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {result && <div role="status" className="space-y-1 rounded border bg-white p-3 text-sm">
      <p>Persisted A02 analysis version {result.analysis_version}</p>
      <p className="break-all">Analysis ID: {result.analysis_id}</p>
      <p className="break-all">Snapshot hash: {result.source_snapshot_hash}</p>
      <p>Billed: {formatMoney(result.financial.billed_amount_effective, result.financial.currency)}</p>
      <p>Allowed: {formatMoney(result.financial.allowed_amount_effective, result.financial.currency)}</p>
      <p>Paid: {formatMoney(result.financial.paid_amount_effective, result.financial.currency)}</p>
      <p>Consistency: {result.consistency.status}</p>
      {result.limitations.map(item => <p key={item}>{item}</p>)}
      <button type="button" disabled={busy} onClick={() => void underpayment()} className="rounded bg-blue-800 px-3 py-2 text-white">Run A03 on this exact A02 snapshot</button>
      <button type="button" disabled={busy} onClick={() => void underpayment(true)} className="rounded border px-3 py-2">Load A03 assessment history</button>
    </div>}
    {assessment && <UnderpaymentAssessmentView assessment={assessment} />}
    {history.map(row => <button type="button" key={row.assessment_id} onClick={() => setAssessment(row)} className="block rounded border bg-white p-2">View A03 assessment version {row.assessment_version}</button>)}
  </section>;
}
