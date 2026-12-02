import React, { useCallback, useEffect, useState } from "react";

function humanize(value) {
  return value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
}

function money(value, currency) {
  if (value == null) return "Unavailable";
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return String(value);
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(value);
}

function extractRemittanceCodes(remittance) {
  const carc = new Set();
  const rarc = new Set();
  const collect = (items = []) => items.forEach((item) => {
    if (item?.carc) carc.add(item.group_code ? `${item.group_code}-${item.carc}` : String(item.carc));
    (item?.rarc_codes || []).forEach((code) => code && rarc.add(String(code)));
    if (item?.rarc) rarc.add(String(item.rarc));
  });
  collect(remittance?.claim_level_adjustments);
  (remittance?.service_lines || []).forEach((line) => collect(line.adjustments));
  return { carc: [...carc], rarc: [...rarc] };
}

export default function ClaimVariance({ claim, analysis, activeRemittance, currency, request, onGoToStage1 }) {
  const analysisId = analysis?.analysis_id || claim.analysis_id;
  const disputeId = claim.dispute_id;
  const [candidates, setCandidates] = useState(null);
  const [canonicalBenchmarks, setCanonicalBenchmarks] = useState(null);
  const [underpayment, setUnderpayment] = useState(null);
  const [carcResult, setCarcResult] = useState(null);
  const [docId, setDocId] = useState("");
  const [serviceCode, setServiceCode] = useState("");
  const [expectedAmount, setExpectedAmount] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState(() => new Date().toISOString().slice(0, 10));
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const loadAll = useCallback(async (signal) => {
    try {
      const benchRes = await request(`/contract-pricing/canonical-claims/${claim.canonical_claim_id}/benchmarks`, { signal });
      if (!signal?.aborted) {
        setCanonicalBenchmarks(benchRes);
        if (benchRes?.documents?.length) setDocId((prev) => prev || benchRes.documents[0].document_id);
        if (benchRes?.service_codes?.length) setServiceCode((prev) => prev || benchRes.service_codes[0]);
      }
    } catch {
      if (!signal?.aborted) setCanonicalBenchmarks({ verified_benchmarks: [], documents: [], service_codes: [] });
    }
    if (disputeId) {
      try {
        const res = await request(`/contract-pricing/candidates?dispute_id=${disputeId}`, { signal });
        if (!signal?.aborted) setCandidates(res.candidates || []);
      } catch (err) {
        if (!signal?.aborted && !String(err.message).includes("404")) setCandidates([]);
      }
    }
    if (analysisId) {
      try {
        const res = await request(`/canonical-analysis/${analysisId}/underpayment/latest`, { signal });
        if (!signal?.aborted) setUnderpayment(res);
      } catch {
        if (!signal?.aborted) setUnderpayment(null);
      }
    }
    try {
      const res = await request(`/carc-rarc/claims/${claim.canonical_claim_id}/latest`, { signal });
      if (!signal?.aborted) setCarcResult(res?.result || res);
    } catch {
      if (!signal?.aborted) setCarcResult(null);
    }
  }, [analysisId, claim.canonical_claim_id, disputeId, request]);

  useEffect(() => {
    const controller = new AbortController();
    loadAll(controller.signal);
    return () => controller.abort();
  }, [loadAll]);

  async function runAction(name, operation) {
    setBusy(name);
    setError("");
    try {
      await operation();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  }

  const verifiedCandidates = (candidates || []).filter((c) => c.review_status === "VERIFIED");
  const pendingCandidates = (candidates || []).filter((c) => c.review_status === "PENDING_REVIEW");
  const verifiedBenchmarks = canonicalBenchmarks?.verified_benchmarks || [];
  const claimDocs = canonicalBenchmarks?.documents || [];
  const hasVerified = verifiedBenchmarks.length > 0 || verifiedCandidates.length > 0;
  const remCodes = extractRemittanceCodes(activeRemittance);
  const a03Currency = underpayment?.currency || currency;
  const a04Codes = carcResult?.claim_level_codes || [];

  return <>
    {error && <p className="error" role="alert">{error}</p>}

    <section className="queue-panel claim-panel" aria-label="Contract and pricing benchmark">
      <div className="claim-panel-heading">
        <div className="claim-panel-title-group">
          <h2>Contract &amp; pricing benchmark (A11)</h2>
          {hasVerified && <span className="claim-badge completed">Verified</span>}
        </div>
      </div>

      {verifiedBenchmarks.length > 0 && (
        <div className="queue-table" tabIndex={0} role="region" aria-label="Verified contract benchmarks">
          <table>
            <thead><tr><th scope="col">Service code</th><th scope="col">Expected allowed</th><th scope="col">Effective</th><th scope="col">Source</th></tr></thead>
            <tbody>{verifiedBenchmarks.map((b) => <tr key={`${b.benchmark_id}-${b.benchmark_version}`}>
              <th scope="row">{b.service_code}</th>
              <td>{money(b.expected_allowed_amount, b.currency || currency)}</td>
              <td>{b.effective_from}</td>
              <td>{humanize(b.source_type)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      )}

      {disputeId && candidates && candidates.length > 0 && (
        <div className="queue-table" tabIndex={0} role="region" aria-label="Pricing candidates">
          <table>
            <thead><tr><th scope="col">Service code</th><th scope="col">Rate</th><th scope="col">Effective</th><th scope="col">Status</th><th scope="col">Actions</th></tr></thead>
            <tbody>{candidates.map((c) => <tr key={c.candidate_id}>
              <th scope="row">{c.service_code || "All"}</th>
              <td>{money(c.contracted_rate ?? c.benchmark_amount, c.currency || currency)}</td>
              <td>{c.effective_from || "Unspecified"}</td>
              <td>{humanize(c.review_status)}</td>
              <td>{c.review_status === "PENDING_REVIEW" ? <>
                <button className="primary-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("verify-" + c.candidate_id, async () => {
                  await request("/contract-pricing/benchmarks/verify", {
                    method: "POST",
                    body: {
                      dispute_id: disputeId,
                      candidate_id: c.candidate_id,
                      source_type: c.source_type || "CONTRACT",
                      payer_identifier: c.payer_identifier || claim.payer_organization_id,
                      provider_identifier: claim.provider_organization_id,
                      payer_wide_applicability_confirmed: Boolean(c.payer_wide_applicability_confirmed),
                      service_code: c.service_code || "GENERAL",
                      modifiers: c.modifiers || [],
                      effective_from: c.effective_from || new Date().toISOString().slice(0, 10),
                    },
                  });
                  await loadAll();
                })}>Verify benchmark</button>
                <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("reject-" + c.candidate_id, async () => {
                  await request(`/contract-pricing/candidates/${c.candidate_id}/reject?dispute_id=${disputeId}`, { method: "POST" });
                  await loadAll();
                })}>Reject</button>
              </> : "—"}</td>
            </tr>)}</tbody>
          </table>
        </div>
      )}

      {claimDocs.length > 0 ? (
        <form className="claim-action-form" onSubmit={(event) => {
          event.preventDefault();
          runAction("verify-canonical", async () => {
            await request(`/contract-pricing/canonical-claims/${claim.canonical_claim_id}/benchmarks/verify`, {
              method: "POST",
              body: {
                source_document_id: docId,
                service_code: serviceCode.trim(),
                expected_allowed_amount: expectedAmount.trim(),
                effective_from: effectiveFrom,
              },
            });
            setExpectedAmount("");
            await loadAll();
          });
        }}>
          <label htmlFor="a11-doc">Source contract document</label>
          <select id="a11-doc" value={docId} onChange={(e) => setDocId(e.target.value)} disabled={Boolean(busy)}>
            {claimDocs.map((d) => <option key={d.document_id} value={d.document_id}>{d.document_name} ({humanize(d.document_type)})</option>)}
          </select>
          <label htmlFor="a11-code">Service code</label>
          <input id="a11-code" value={serviceCode} onChange={(e) => setServiceCode(e.target.value)} placeholder="e.g. 99214" required disabled={Boolean(busy)} />
          <label htmlFor="a11-rate">Contracted allowed amount ({currency || "USD"})</label>
          <input id="a11-rate" type="number" step="0.01" min="0.01" value={expectedAmount} onChange={(e) => setExpectedAmount(e.target.value)} placeholder="e.g. 1200.00" required disabled={Boolean(busy)} />
          <label htmlFor="a11-date">Effective from</label>
          <input id="a11-date" type="date" value={effectiveFrom} onChange={(e) => setEffectiveFrom(e.target.value)} required disabled={Boolean(busy)} />
          <button className="primary-action" type="submit" disabled={Boolean(busy) || !docId || !serviceCode.trim() || !expectedAmount.trim()}>
            {busy === "verify-canonical" ? "Verifying..." : "Verify contract benchmark"}
          </button>
        </form>
      ) : !hasVerified && (
        <p className="analysis-result-note">
          Upload a contract or fee-schedule document in Stage 1 (Documents) to verify a benchmark directly on this claim{disputeId ? ", or review dispute candidates above" : ""}.
        </p>
      )}
      {pendingCandidates.length > 0 && <p className="analysis-result-note">{pendingCandidates.length} dispute candidate(s) awaiting human verification.</p>}
    </section>

    <section className="queue-panel claim-panel" aria-label="Underpayment detection">
      <div className="claim-panel-heading">
        <div className="claim-panel-title-group">
          <h2>Underpayment detection (A03)</h2>
          {underpayment && <span className="claim-badge completed">{humanize(underpayment.assessment_status)}</span>}
        </div>
        {analysisId ? (
          <button className="primary-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("a03", async () => {
            const res = await request(`/canonical-analysis/${analysisId}/underpayment`, {
              method: "POST",
              body: {},
            });
            setUnderpayment(res);
          })}>{busy === "a03" ? "Running check..." : underpayment ? "Re-run underpayment check" : "Run underpayment check"}</button>
        ) : (
          <button type="button" onClick={onGoToStage1}>Go to Claim &amp; Analysis</button>
        )}
      </div>
      {!analysisId ? (
        <p className="analysis-result-note">Run Claim Analysis (A02) in Stage 1 first before running underpayment detection.</p>
      ) : !underpayment ? (
        <p className="analysis-result-note">Click <strong>Run underpayment check</strong> to compare the saved A02 result against verified contract benchmarks.</p>
      ) : (
        <div className="analysis-result">
          <ul className="analysis-checklist">
            <li>
              <span className="analysis-check-icon is-ok" aria-hidden="true">✓</span>
              <span>Status: <strong>{humanize(underpayment.assessment_status)}</strong> · Version {underpayment.assessment_version}</span>
            </li>
            <li>
              <span className={`analysis-check-icon ${Number(underpayment.total_potential_underpayment) > 0 ? "is-warn" : "is-ok"}`} aria-hidden="true">{Number(underpayment.total_potential_underpayment) > 0 ? "!" : "✓"}</span>
              <span>Total potential underpayment: <strong>{money(underpayment.total_potential_underpayment ?? 0, a03Currency)}</strong></span>
            </li>
            {underpayment.summary && <li>
              <span className="analysis-check-icon is-info" aria-hidden="true">•</span>
              <span>{underpayment.summary}</span>
            </li>}
          </ul>
          {underpayment.findings?.length > 0 && (
            <div className="queue-table" tabIndex={0} role="region" aria-label="Underpayment findings">
              <table>
                <thead><tr><th scope="col">Line</th><th scope="col">Finding</th><th scope="col">Expected</th><th scope="col">Actual paid</th><th scope="col">Variance</th></tr></thead>
                <tbody>{underpayment.findings.map((f) => <tr key={f.finding_id}>
                  <th scope="row">{f.line_number ?? "Claim"}</th>
                  <td><strong>{humanize(f.finding_type)}</strong><p className="finding-note">{f.explanation}</p></td>
                  <td>{money(f.expected_allowed_amount, f.currency || a03Currency)}</td>
                  <td>{money(f.actual_paid_amount, f.currency || a03Currency)}</td>
                  <td>{money(f.potential_underpayment_amount, f.currency || a03Currency)}</td>
                </tr>)}</tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>

    <section className="queue-panel claim-panel" aria-label="CARC and RARC interpretation">
      <div className="claim-panel-heading">
        <div className="claim-panel-title-group">
          <h2>Adjustment &amp; denial context (A04)</h2>
          {carcResult && <span className="claim-badge completed">{humanize(carcResult.assessment_status)}</span>}
        </div>
        <button className="primary-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("a04", async () => {
          const fin = analysis?.financial;
          const res = await request(`/carc-rarc/claims/${claim.canonical_claim_id}`, {
            method: "POST",
            body: {
              claim_id: claim.canonical_claim_id,
              carc_codes: remCodes.carc,
              rarc_codes: remCodes.rarc,
              billed_amount: fin?.billed_amount_effective ?? null,
              allowed_amount: fin?.allowed_amount_effective ?? null,
              paid_amount: fin?.paid_amount_effective ?? null,
            },
          });
          setCarcResult(res);
        })}>{busy === "a04" ? "Interpreting..." : carcResult ? "Re-interpret codes" : "Interpret CARC/RARC"}</button>
      </div>
      {!carcResult ? (
        <p className="analysis-result-note">
          {remCodes.carc.length || remCodes.rarc.length
            ? `Found ${remCodes.carc.length} CARC and ${remCodes.rarc.length} RARC code(s) on the active remittance. Click Interpret CARC/RARC to explain them.`
            : "Click Interpret CARC/RARC to analyze any adjustment or denial codes for this claim."}
        </p>
      ) : a04Codes.length === 0 ? (
        <p className="analysis-result-note">No CARC or RARC adjustment codes were reported for interpretation.</p>
      ) : (
        <div className="queue-table" tabIndex={0} role="region" aria-label="CARC and RARC interpretations">
          <table>
            <thead><tr><th scope="col">Code</th><th scope="col">Category</th><th scope="col">Meaning</th><th scope="col">Recommended action</th></tr></thead>
            <tbody>{a04Codes.map((item, idx) => <tr key={`${item.code_type}-${item.code}-${idx}`}>
              <th scope="row">{item.code_type} {item.code}</th>
              <td>{humanize(item.denial_category)}</td>
              <td>{item.plain_language_meaning}</td>
              <td>{item.actionable_next_step}</td>
            </tr>)}</tbody>
          </table>
        </div>
      )}
    </section>
  </>;
}
