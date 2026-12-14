import React, { useEffect, useMemo, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
const shortDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

function money(value, currency = "USD") {
  const num = Number(value);
  if (!Number.isFinite(num)) return "Unavailable";
  return /^[A-Z]{3}$/.test(currency || "")
    ? new Intl.NumberFormat("en-US", { style: "currency", currency, currencyDisplay: "code" }).format(num)
    : String(value);
}

function findClaimBatch(assessments, claimId) {
  const withClaim = (assessments || []).filter((item) =>
    item.proposed_batches?.some((batch) => batch.status === "ELIGIBLE" && batch.claim_ids?.includes(claimId))
  );
  const preferred = withClaim.find((item) => item.human_review_status === "APPROVED") || withClaim[0] || null;
  if (!preferred) return null;
  const batch = preferred.proposed_batches.find((item) => item.status === "ELIGIBLE" && item.claim_ids?.includes(claimId));
  return batch ? { assessment: preferred, batch, approved: preferred.human_review_status === "APPROVED" } : null;
}

export default function ClaimFinancialConsolidation({ claim, analysis, organizationId, request }) {
  const [scope, setScope] = useState("auto");
  const [batchContext, setBatchContext] = useState(null);
  const [claimLabels, setClaimLabels] = useState({});
  const [intakeIds, setIntakeIds] = useState({});
  const [claimInputs, setClaimInputs] = useState([]);
  const [adminFee, setAdminFee] = useState("15.00");
  const [arbCost, setArbCost] = useState("200.00");
  const [saved, setSaved] = useState(null);
  const [freshness, setFreshness] = useState(null);
  const [selectedPct, setSelectedPct] = useState(75);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const currentId = claim.canonical_claim_id;
  const currentLabel = formatClaimId(claim.external_claim_id || claim.source_claim_id) || currentId;
  const currency = analysis?.financial?.currency || "USD";

  // Discover eligible/approved batch membership and claim labels
  useEffect(() => {
    if (!organizationId || !currentId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    Promise.all([
      request("/batching", { signal }).catch(() => []),
      request(`/registered-claims?provider_organization_id=${encodeURIComponent(organizationId)}&limit=100&remittance_first=true`, { signal }).catch(() => ({ items: [] })),
    ]).then(([history, registered]) => {
      if (signal.aborted) return;
      const labels = { [currentId]: currentLabel };
      const intakes = claim.intake_id ? { [currentId]: claim.intake_id } : {};
      (registered?.items || []).forEach((item) => {
        labels[item.canonical_claim_id] = formatClaimId(item.external_claim_id || item.source_claim_id) || item.canonical_claim_id;
        if (item.intake_id) intakes[item.canonical_claim_id] = item.intake_id;
      });
      setClaimLabels(labels);
      setIntakeIds(intakes);
      const found = findClaimBatch(history, currentId);
      setBatchContext(found);
      setScope((prev) => (prev === "auto" ? (found ? "batch" : "single") : prev));
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [currentId, currentLabel, organizationId, request]);

  const activeScope = scope === "auto" ? (batchContext ? "batch" : "single") : scope;
  const targetClaimIds = useMemo(() => (
    activeScope === "batch" && batchContext?.batch?.claim_ids?.length
      ? batchContext.batch.claim_ids
      : [currentId]
  ), [activeScope, batchContext, currentId]);

  // Load latest A02 and A03 inputs for all claims in the selected scope
  useEffect(() => {
    if (!organizationId || targetClaimIds.length === 0) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");

    async function loadClaimInput(cid) {
      const claimAnalysis = cid === currentId && analysis?.analysis_id
        ? analysis
        : await request(`/organizations/${encodeURIComponent(organizationId)}/canonical-claims/${cid}/analysis/history`, { signal })
            .then((data) => data?.items?.[0] || null)
            .catch(() => null);
      const analysisId = claimAnalysis?.analysis_id || (cid === currentId ? claim.analysis_id : null);
      const intakeId = intakeIds[cid] || (cid === currentId ? claim.intake_id : null);
      const [underpayment, detail] = await Promise.all([
        analysisId
          ? request(`/canonical-analysis/${analysisId}/underpayment/history`, { signal })
              .then((data) => {
                const items = data?.items || [];
                return items.find((item) => item.is_latest) || items[0] || null;
              })
              .catch(() => null)
          : Promise.resolve(null),
        intakeId
          ? request(`/claim-intake-monitor/${intakeId}`, { signal }).catch(() => null)
          : Promise.resolve(null),
      ]);
      return { claim_id: cid, analysis: claimAnalysis, analysisId, underpayment, serviceLines: detail?.source_claim?.lines || [] };
    }

    Promise.all(targetClaimIds.map(loadClaimInput))
      .then((results) => {
        if (!signal.aborted) setClaimInputs(results);
      })
      .catch((failure) => {
        if (!signal.aborted) setError(failure.message);
      })
      .finally(() => {
        if (!signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [targetClaimIds, organizationId, currentId, analysis, claim.analysis_id, claim.intake_id, intakeIds, request]);

  const storageKey = activeScope === "batch" && batchContext?.batch?.proposed_batch_id
    ? `preidr:a12:batch:${batchContext.batch.proposed_batch_id}`
    : `preidr:a12:claim:${currentId}`;

  useEffect(() => {
    setSaved(null);
    setFreshness(null);
    const raw = sessionStorage.getItem(storageKey);
    if (!raw) return;
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch {
      return;
    }
    if (!parsed?.consolidation_id || !parsed?.version) return;
    const controller = new AbortController();
    Promise.all([
      request(`/financial-analysis/runs/${parsed.consolidation_id}/versions/${parsed.version}`, { signal: controller.signal }),
      request(`/financial-analysis/runs/${parsed.consolidation_id}/versions/${parsed.version}/freshness`, { signal: controller.signal }).catch(() => null),
    ])
      .then(([data, fresh]) => {
        if (!controller.signal.aborted) {
          setSaved(data);
          setFreshness(fresh);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) sessionStorage.removeItem(storageKey);
      });
    return () => controller.abort();
  }, [storageKey, request]);

  const ready = claimInputs.length > 0 && claimInputs.every((item) => Boolean(
    item.analysisId
    && item.analysis?.analysis_version
    && item.analysis?.source_snapshot_hash
    && item.underpayment?.assessment_id
    && item.underpayment?.assessment_version
    && item.underpayment?.assessment_status === "COMPLETED"
  ));

  const incompleteItems = claimInputs.filter((item) => !(
    item.analysisId
    && item.analysis?.analysis_version
    && item.analysis?.source_snapshot_hash
    && item.underpayment?.assessment_id
    && item.underpayment?.assessment_version
    && item.underpayment?.assessment_status === "COMPLETED"
  ));

  async function runConsolidation(event) {
    event.preventDefault();
    if (busy || !ready) return;
    setBusy(true);
    setError("");
    setFreshness(null);
    const body = {
      claims: claimInputs.map((item) => ({
        claim_id: item.claim_id,
        analysis_id: item.analysisId,
        analysis_version: item.analysis.analysis_version,
        source_snapshot_hash: item.analysis.source_snapshot_hash,
        assessment_id: item.underpayment.assessment_id,
        assessment_version: item.underpayment.assessment_version,
      })),
      currency,
      administrative_fees: adminFee.trim() || "0",
      arbitration_costs: arbCost.trim() || "0",
      recovery_fractions: {
        conservative: "0.50",
        expected: "0.75",
        full: "1.00",
      },
    };
    try {
      const path = saved
        ? `/financial-analysis/runs/${saved.consolidation_id}/versions`
        : "/financial-analysis/runs";
      const payload = saved ? { ...body, expected_version: saved.version } : body;
      const result = await request(path, { method: "POST", body: payload });
      setSaved(result);
      if (result?.consolidation_id && result?.version) {
        sessionStorage.setItem(storageKey, JSON.stringify({
          consolidation_id: result.consolidation_id,
          version: result.version,
        }));
      }
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function checkFreshness() {
    if (busy || !saved) return;
    setBusy(true);
    setError("");
    try {
      const status = await request(`/financial-analysis/runs/${saved.consolidation_id}/versions/${saved.version}/freshness`);
      setFreshness(status);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const res = saved?.result;
  const liveAdmin = Number(adminFee);
  const liveArb = Number(arbCost);
  const savedFees = res ? Number(res.administrative_fees) + Number(res.arbitration_costs) : 0;
  const liveFees = (Number.isFinite(liveAdmin) ? liveAdmin : 0) + (Number.isFinite(liveArb) ? liveArb : 0);
  const feesModified = Boolean(res) && Math.abs(liveFees - savedFees) > 0.005;
  const totalExposure = Number(res?.total_underpayment_exposure || 0);
  const totalPaid = Number(res?.total_paid || 0);
  const totalBilled = Number(res?.total_billed_exposure || 0);
  const effectiveFees = feesModified ? liveFees : savedFees;
  const effectiveNetFull = Math.max(0, totalExposure - effectiveFees);
  const scenarioEntries = Object.entries(res?.scenario_projections || {});
  const activeScenarioEntry = scenarioEntries.find(([, item]) => Math.round(Number(item.recovery_fraction) * 100) === selectedPct);
  const activeScenarioName = activeScenarioEntry?.[0] || "custom";
  const activeScenarioPct = selectedPct;
  const activeScenarioGross = activeScenarioEntry
    ? Number(activeScenarioEntry[1].gross_projected_recovery || 0)
    : (totalExposure * selectedPct) / 100;
  const activeScenarioNet = activeScenarioEntry && !feesModified
    ? Number(activeScenarioEntry[1].net_projected_recovery || 0)
    : Math.max(0, activeScenarioGross - effectiveFees);
  const claimCount = res?.claims?.length || 1;
  const batchFeeSavings = claimCount > 1 ? effectiveFees * (claimCount - 1) : 0;
  const feeRatioPct = totalExposure > 0 ? Math.min(999, (effectiveFees / totalExposure) * 100) : 0;
  const breakEvenPct = totalExposure > 0 ? Math.min(100, (effectiveFees / totalExposure) * 100) : 0;
  const barDenominator = Math.max(totalPaid + totalExposure, totalBilled, 1);

  return <section className="queue-panel claim-panel batching-panel" aria-labelledby="consolidation-heading">
    <div className="claim-panel-heading">
      <div>
        <h2 id="consolidation-heading">Consolidated Financials</h2>
        <p className="evidence-subtitle">Aggregate exposure, shared IDR fees, and net projected recovery across conservative, expected, and full outcomes.</p>
      </div>
      {saved && <div className="evidence-banner-actions">
        <span className="evidence-status-pill">v{saved.version}</span>
        {freshness && <span className="evidence-status-pill" data-freshness={freshness.status}>
          {freshness.status === "CURRENT" ? "Current" : "Stale"}
        </span>}
      </div>}
    </div>

    {batchContext && <div className="evidence-banner cf-batch-banner" data-batch-review={batchContext.approved ? "APPROVED" : "PENDING"}>
      <div className="evidence-banner-top">
        <div>
          <strong>{batchContext.approved ? "Approved batch" : "Eligible batch"} · {batchContext.batch.claim_ids.length} claims</strong>
          <span className="evidence-banner-meta">
            {batchContext.batch.claim_ids.map((id) => claimLabels[id] || id).join(", ")}
          </span>
        </div>
        <div className="cf-segmented" role="group" aria-label="Consolidation scope">
          <button type="button" className={activeScope === "batch" ? "is-active" : ""}
            aria-pressed={activeScope === "batch"}
            disabled={busy} onClick={() => setScope("batch")}>
            Whole batch ({batchContext.batch.claim_ids.length})
          </button>
          <button type="button" className={activeScope === "single" ? "is-active" : ""}
            aria-pressed={activeScope === "single"}
            disabled={busy} onClick={() => setScope("single")}>
            {currentLabel} only
          </button>
        </div>
      </div>
    </div>}

    {loading && <p role="status">Loading upstream A02/A03 financial inputs…</p>}
    {error && <p className="error" role="alert">{error}</p>}

    {!loading && !ready && <div className="evidence-callout">
      <strong>Complete upstream Claim Analysis (A02) and Payment Variance (A03) to consolidate</strong>
      <ul>
        {incompleteItems.map((item) => {
          const name = claimLabels[item.claim_id] || item.claim_id;
          const status = item.underpayment?.assessment_status;
          return <li key={item.claim_id}>
            <strong>{name}</strong>: {item.underpayment?.assessment_id && status !== "COMPLETED"
              ? `Payment Variance (A03) is ${label(status)} — resolve contract rates and re-run underpayment check.`
              : "Run Claim Analysis (A02) and Payment Variance (A03)."}
          </li>;
        })}
      </ul>
    </div>}

    {ready && <form className="consolidation-form" onSubmit={runConsolidation}>
      <label>
        <span>Administrative fee ({currency})</span>
        <input type="number" min="0" step="0.01" value={adminFee} disabled={busy}
          onChange={(event) => setAdminFee(event.target.value)} required />
      </label>
      <label>
        <span>Arbitration entity cost ({currency})</span>
        <input type="number" min="0" step="0.01" value={arbCost} disabled={busy}
          onChange={(event) => setArbCost(event.target.value)} required />
      </label>
      {(busy || !saved || feesModified || freshness?.status === "STALE") && (
        <button type="submit" className="primary-action" disabled={busy}>
          {busy
            ? "Calculating…"
            : !saved
              ? (activeScope === "batch" ? `Calculate batch financials (${targetClaimIds.length} claims)` : "Calculate consolidated financials")
              : "Save new version"}
        </button>
      )}
    </form>}

    {freshness?.issues?.length > 0 && <div className="evidence-callout">
      <strong>Upstream changes detected</strong>
      <ul>{freshness.issues.map((issue, idx) => <li key={idx}>{issue.detail}</li>)}</ul>
    </div>}

    {res && <div className="batching-results cf-dashboard">
      {feesModified && (
        <div className="evidence-callout" role="status">
          Previewing unsaved fee change ({money(liveFees, res.currency)} total fees) — click <strong>Save new version</strong> to persist.
        </div>
      )}

      <dl className="claim-kpis">
        <div className="cf-kpi-final">
          <dt>Projected net recovery ({label(activeScenarioName)} {activeScenarioPct}%) <span className="cf-formula">(exposure × {activeScenarioPct}%) − fees</span></dt>
          <dd>{money(activeScenarioNet, res.currency)}</dd>
          <span className="cf-formula">{money(activeScenarioGross, res.currency)} gross − {money(effectiveFees, res.currency)} fees</span>
        </div>
        <div>
          <dt>Underpayment exposure <span className="cf-formula">sum(contract − allowed)</span></dt>
          <dd>{money(res.total_underpayment_exposure, res.currency)}</dd>
          {res.claims?.length > 1 && (
            <span className="cf-formula">{res.claims.map((c) => money(c.potential_underpayment, res.currency)).join(" + ")}</span>
          )}
        </div>
        <div data-tone="ok">
          <dt>Minimum to cover fees <span className="cf-formula">fees ÷ exposure</span></dt>
          <dd>{breakEvenPct.toFixed(1)}%</dd>
          <span className="cf-formula">{money(effectiveFees, res.currency)} ÷ {money(totalExposure, res.currency)}</span>
        </div>
        {batchFeeSavings > 0 && (
          <div data-tone="ok">
            <dt>Batch fee savings <span className="cf-formula">(claims − 1) × fees</span></dt>
            <dd>{money(batchFeeSavings, res.currency)}</dd>
            <span className="cf-formula">({claimCount} − 1) × {money(effectiveFees, res.currency)}</span>
          </div>
        )}
      </dl>

      <article className="batching-card">
        <div className="batching-card-head">
          <div>
            <h3>Recovery breakdown</h3>
            <span className="cf-formula">net = (exposure × selected %) − fees</span>
          </div>
          <small className="evidence-banner-meta">Billed {money(res.total_billed_exposure, res.currency)} · Allowed {money(res.total_allowed, res.currency)}</small>
        </div>
        <dl className="era-payment-rows">
          {[
            { key: "paid", title: "Payer paid", amount: totalPaid, cls: "era-paid", calc: null },
            { key: "net", title: `Net recovery (${label(activeScenarioName)} ${activeScenarioPct}%)`, amount: activeScenarioNet, cls: "era-billed", calc: `${money(activeScenarioGross, res.currency)} gross − ${money(effectiveFees, res.currency)} fees` },
            { key: "fees", title: "IDR fees", amount: effectiveFees, cls: "era-allowed", calc: `${money(feesModified ? liveAdmin : res.administrative_fees, res.currency)} admin + ${money(feesModified ? liveArb : res.arbitration_costs, res.currency)} arbitration` },
          ].map((item) => (
            <div key={item.key} className="era-payment-row">
              <dt>{item.title}{item.calc && <span className="cf-formula">{item.calc}</span>}</dt>
              <dd>{money(item.amount, res.currency)}</dd>
              <div className="era-payment-track" role="img" aria-label={`${item.title}: ${money(item.amount, res.currency)}`}>
                <span className={item.cls} style={{ width: `${Math.min(100, (item.amount / barDenominator) * 100)}%` }} />
              </div>
            </div>
          ))}
        </dl>
      </article>

      <article className="batching-card">
        <div className="batching-card-head">
          <div>
            <h3>Recovery scenarios</h3>
            <span className="cf-formula">(exposure × scenario %) − shared fees</span>
          </div>
          <small className="evidence-banner-meta">Click a scenario to update the breakdown above</small>
        </div>
        <div className="cf-scenario-grid">
          {scenarioEntries.map(([name, item]) => {
            const pct = Math.round(Number(item.recovery_fraction) * 100);
            const gross = Number(item.gross_projected_recovery || 0);
            const net = feesModified ? Math.max(0, gross - effectiveFees) : Number(item.net_projected_recovery || 0);
            const isSelected = pct === selectedPct;
            return <button key={name} type="button"
              className={`cf-scenario-card ${isSelected ? "is-featured" : ""}`}
              aria-pressed={isSelected}
              onClick={() => setSelectedPct(pct)}>
              <div className="cf-scenario-top">
                <strong>{label(name)}</strong>
                <span className="evidence-status-pill">{pct}%</span>
              </div>
              <div className="cf-scenario-net">{money(net, res.currency)}</div>
              <span className="cf-formula">({money(totalExposure, res.currency)} × {pct}% = {money(gross, res.currency)}) − {money(effectiveFees, res.currency)}</span>
            </button>;
          })}
        </div>
      </article>

      {res.claims?.length > 0 && <article className="batching-card">
        <div className="batching-card-head">
          <div>
            <h3>Claim contribution ({res.claims.length})</h3>
            <span className="cf-formula">contract = allowed + underpayment · share = claim ÷ total exposure</span>
          </div>
          <small className="evidence-banner-meta">Total {money(totalExposure, res.currency)} underpayment</small>
        </div>

        <div className="cf-claims-grid">
          {res.claims.map((entry) => {
            const underpay = Number(entry.potential_underpayment || 0);
            const sharePct = totalExposure > 0 ? (underpay / totalExposure) * 100 : 0;
            const contractAmt = Number(entry.allowed || 0) + underpay;
            return <div key={entry.reference.claim_id} className="cf-claim-card">
              <div className="cf-claim-row-top">
                <div className="cf-claim-title">
                  <strong>{claimLabels[entry.reference.claim_id] || entry.reference.claim_id}</strong>
                  <span className="evidence-status-pill">{sharePct.toFixed(0)}%</span>
                </div>
                <strong className="cf-claim-amount">{money(underpay, res.currency)}</strong>
              </div>

              <dl className="cf-ledger">
                <div><dt>Billed</dt><dd>{money(entry.billed, res.currency)}</dd></div>
                <div><dt>Payer paid</dt><dd>{money(entry.paid, res.currency)}</dd></div>
                <div>
                  <dt>Contract − Allowed <span className="cf-formula">{money(contractAmt, res.currency)} − {money(entry.allowed, res.currency)}</span></dt>
                  <dd>{money(underpay, res.currency)}</dd>
                </div>
              </dl>

              {entry.underpayment_lines?.length > 0 && <details className="cf-service-details">
                <summary>
                  <span>Service lines</span>
                  <span className="evidence-status-pill">{entry.underpayment_lines.length}</span>
                </summary>
                <ul className="cf-service-lines">
                  {entry.underpayment_lines.map((line) => {
                    const meta = claimInputs
                      .find((item) => item.claim_id === entry.reference.claim_id)
                      ?.serviceLines?.find((sl) => sl.line_number === line.line_number);
                    const desc = meta?.service_description?.trim() || meta?.product_or_service?.selected?.display?.trim();
                    return <li key={line.finding_id} className="cf-service-line">
                      <div className="cf-service-line-main">
                        <div className="cf-service-line-head">
                          {meta?.service_code && <span className="cf-code-pill">{meta.service_code}</span>}
                          <strong>{desc || `Line ${line.line_number}`}</strong>
                        </div>
                        <span className="cf-formula">Line {line.line_number} · Benchmark v{line.benchmark_version}</span>
                      </div>
                      <strong className="cf-service-line-amount">{money(line.potential_underpayment, res.currency)}</strong>
                    </li>;
                  })}
                </ul>
              </details>}
            </div>;
          })}
        </div>
      </article>}

      <small className="evidence-banner-meta">Saved {shortDate.format(new Date(saved.created_at))}</small>
    </div>}
  </section>;
}
