import React, { useEffect, useState } from "react";

const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
const shortDateTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });
const recoveryPercent = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 2 });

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

export default function ClaimNegotiationStrategy({ claim, analysis, organizationId, payer, request }) {
  const [scenario, setScenario] = useState("expected");
  const [winProb, setWinProb] = useState("0.65");
  const [proposedSettlement, setProposedSettlement] = useState("");
  const [openingFraction, setOpeningFraction] = useState("1.00");
  const [targetFraction, setTargetFraction] = useState("0.85");
  const [useCustomCosts, setUseCustomCosts] = useState(false);
  const [costSuccess, setCostSuccess] = useState("");
  const [costFail, setCostFail] = useState("");

  const [upstream, setUpstream] = useState({ a12: null, a05: null, a06: null, a04: null, a10: null, a14: null });
  const [saved, setSaved] = useState(null);
  const [confidential, setConfidential] = useState(null);
  const [showFloor, setShowFloor] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [batchId, setBatchId] = useState(null);
  const currentId = claim.canonical_claim_id;
  const payerId = claim.payer_organization_id;
  const disputeId = claim.linked_dispute_id;
  const currency = analysis?.financial?.currency || "USD";
  const strategyKey = batchId ? `preidr:a13:batch:${batchId}` : (currentId ? `preidr:a13:${currentId}` : null);

  const buildFreshA12 = async (existingA12, signal, targetBatch = null) => {
    const targetIds = targetBatch?.claim_ids?.length ? targetBatch.claim_ids : [currentId];
    const claimsPayload = (await Promise.all(targetIds.map(async (cid) => {
      const claimAnalysis = cid === currentId && analysis?.analysis_id
        ? analysis
        : await request(`/organizations/${encodeURIComponent(organizationId)}/canonical-claims/${cid}/analysis/history`, { signal })
            .then((data) => data?.items?.[0] || null)
            .catch(() => null);
      const analysisId = claimAnalysis?.analysis_id || (cid === currentId ? claim.analysis_id : null);
      if (!analysisId || !claimAnalysis?.analysis_version || !claimAnalysis?.source_snapshot_hash) return null;
      const underpayment = await request(`/canonical-analysis/${analysisId}/underpayment/history`, { signal })
        .then((data) => {
          const items = data?.items || [];
          return items.find((item) => item.is_latest && item.assessment_status === "COMPLETED")
            || items.find((item) => item.assessment_status === "COMPLETED")
            || null;
        })
        .catch(() => null);
      if (!underpayment?.assessment_id || !underpayment?.assessment_version) return null;
      return {
        claim_id: cid,
        analysis_id: analysisId,
        analysis_version: claimAnalysis.analysis_version,
        source_snapshot_hash: claimAnalysis.source_snapshot_hash,
        assessment_id: underpayment.assessment_id,
        assessment_version: underpayment.assessment_version,
      };
    }))).filter(Boolean);
    if (claimsPayload.length !== targetIds.length) return null;
    const fresh = await request("/financial-analysis/runs", {
      method: "POST",
      signal,
      body: {
        claims: claimsPayload,
        currency,
        administrative_fees: existingA12?.result?.administrative_fees ?? "15.00",
        arbitration_costs: existingA12?.result?.arbitration_costs ?? "200.00",
        recovery_fractions: {
          conservative: "0.50",
          expected: "0.75",
          full: "1.00",
        },
      },
    });
    if (fresh?.consolidation_id && fresh?.version) {
      const a12StorageKey = targetBatch?.proposed_batch_id
        ? `preidr:a12:batch:${targetBatch.proposed_batch_id}`
        : `preidr:a12:claim:${currentId}`;
      sessionStorage.setItem(a12StorageKey, JSON.stringify({
        consolidation_id: fresh.consolidation_id,
        version: fresh.version,
      }));
    }
    return fresh;
  };

  useEffect(() => {
    if (!currentId || !organizationId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");

    let a14Ref = null;
    try {
      const rawA14 = payerId ? sessionStorage.getItem(`preidr:a14:${organizationId}:${payerId}`) : null;
      if (rawA14) a14Ref = JSON.parse(rawA14);
    } catch {
      a14Ref = null;
    }

    const loadCurrentA12 = async () => {
      const batchHistory = await request("/batching", { signal }).catch(() => []);
      const foundBatch = findClaimBatch(batchHistory, currentId)?.batch || null;
      if (!signal.aborted) setBatchId(foundBatch?.proposed_batch_id || null);

      const a12Key = foundBatch?.proposed_batch_id
        ? `preidr:a12:batch:${foundBatch.proposed_batch_id}`
        : `preidr:a12:claim:${currentId}`;
      let a12Ref = null;
      try {
        const rawA12 = sessionStorage.getItem(a12Key);
        if (rawA12) a12Ref = JSON.parse(rawA12);
      } catch {
        a12Ref = null;
      }

      if (a12Ref?.consolidation_id && a12Ref?.version) {
        const [a12Data, freshness] = await Promise.all([
          request(`/financial-analysis/runs/${a12Ref.consolidation_id}/versions/${a12Ref.version}`, { signal }).catch(() => null),
          request(`/financial-analysis/runs/${a12Ref.consolidation_id}/versions/${a12Ref.version}/freshness`, { signal }).catch(() => null),
        ]);
        if (a12Data && freshness?.status === "CURRENT") return a12Data;
        const refreshed = await buildFreshA12(a12Data, signal, foundBatch).catch(() => null);
        return refreshed || a12Data;
      }
      return buildFreshA12(null, signal, foundBatch).catch(() => null);
    };

    loadCurrentA12().then(async (a12) => {
      if (signal.aborted) return;
      const anchorClaimId = a12?.result?.claims?.[0]?.reference?.claim_id || currentId;
      const [a05, a06, a04, a10] = await Promise.all([
        request(`/federal-idr/canonical-claims/${anchorClaimId}/latest`, { signal }).catch(() => null),
        request(`/deadline-intelligence/claims/${anchorClaimId}/assessments?limit=1`, { signal }).then((list) => list?.[0] || null).catch(() => null),
        request(`/carc-rarc/canonical-claims/${anchorClaimId}/latest`, { signal }).catch(() => null),
        request(`/evidence-readiness/canonical-claims/${anchorClaimId}/latest`, { signal }).catch(() => null),
      ]);
      if (signal.aborted) return;
      setUpstream({ a12, a05, a06, a04, a10, a14: a14Ref });
      if (a12?.result?.total_underpayment_exposure && !proposedSettlement) {
        const expectedGross = a12.result.scenario_projections?.expected?.gross_projected_recovery;
        const rawVal = Number(expectedGross || a12.result.total_underpayment_exposure);
        setProposedSettlement(Number.isFinite(rawVal) ? rawVal.toFixed(2) : String(expectedGross || a12.result.total_underpayment_exposure));
      }
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });

    return () => controller.abort();
  }, [currentId, organizationId, payerId, request]);

  useEffect(() => {
    setSaved(null);
    setConfidential(null);
    if (!strategyKey) return;
    const raw = sessionStorage.getItem(strategyKey);
    if (!raw) return;
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch {
      return;
    }
    if (!parsed?.strategy_id || !parsed?.version) return;
    const controller = new AbortController();
    request(`/negotiation-strategy/runs/${parsed.strategy_id}/versions/${parsed.version}`, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setSaved(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) sessionStorage.removeItem(strategyKey);
      });
    return () => controller.abort();
  }, [strategyKey, request]);

  const missingPrereqs = [];
  if (!upstream.a12?.consolidation_id) missingPrereqs.push("Single-claim Consolidated Financials (A12 — run 'This claim only')");
  if (!upstream.a05?.determination_id) missingPrereqs.push("Federal IDR Eligibility (A05)");
  if (!upstream.a06?.assessment_id) missingPrereqs.push("Deadline Intelligence (A06)");
  const ready = missingPrereqs.length === 0;
  const recoveryScenarios = Object.entries(upstream.a12?.result?.scenario_projections || {});
  const selectedScenario = recoveryScenarios.some(([key]) => key === scenario) ? scenario : recoveryScenarios[0]?.[0] || "";

  async function runStrategy(event) {
    event.preventDefault();
    if (busy || !ready) return;
    setBusy(true);
    setError("");
    setConfidential(null);
    const postStrategy = async (a12Target, includeA04 = true) => {
      const body = {
        dispute_id: disputeId || null,
        consolidation_id: a12Target.consolidation_id,
        consolidation_version: a12Target.version,
        eligibility_determination_id: upstream.a05.determination_id,
        deadline_assessment_id: upstream.a06.assessment_id,
        alternative_scenario: selectedScenario,
        alternative_success_probability: winProb.trim() || "0.65",
        currency,
        proposed_settlement: proposedSettlement.trim() || "0",
        alternative_outcome_costs: useCustomCosts ? {
          if_successful: costSuccess.trim() || "0",
          if_unsuccessful: costFail.trim() || "0",
        } : {
          if_successful: String(a12Target?.result?.administrative_fees ?? (costSuccess.trim() || "15.00")),
          if_unsuccessful: String(
            a12Target?.result?.administrative_fees !== undefined || a12Target?.result?.arbitration_costs !== undefined
              ? (Number(a12Target.result.administrative_fees || 0) + Number(a12Target.result.arbitration_costs || 0)).toFixed(2)
              : (costFail.trim() || "215.00")
          ),
        },
        opening_fraction: openingFraction.trim() || "1.00",
        target_fraction: targetFraction.trim() || "0.85",
        a04_assessment_id: includeA04 ? (upstream.a04?.assessment_id || null) : null,
        a10_assessment_id: upstream.a10?.assessment_id || null,
        a14_profile: upstream.a14?.profile_id && upstream.a14?.version
          ? { profile_id: upstream.a14.profile_id, version: upstream.a14.version }
          : null,
      };
      const path = saved
        ? `/negotiation-strategy/runs/${saved.strategy_id}/versions`
        : "/negotiation-strategy/runs";
      const payload = saved ? { ...body, expected_version: saved.version } : body;
      return request(path, { method: "POST", body: payload });
    };

    try {
      let result;
      try {
        result = await postStrategy(upstream.a12, true);
      } catch (firstFailure) {
        const msg = firstFailure.message || "";
        if (/stale/i.test(msg) && /A12/i.test(msg)) {
          const batchHistory = await request("/batching").catch(() => []);
          const foundBatch = findClaimBatch(batchHistory, currentId)?.batch || null;
          const freshA12 = await buildFreshA12(upstream.a12, undefined, foundBatch);
          if (!freshA12) throw firstFailure;
          setUpstream((prev) => ({ ...prev, a12: freshA12 }));
          result = await postStrategy(freshA12, true);
        } else if (/A04/i.test(msg)) {
          result = await postStrategy(upstream.a12, false);
        } else {
          throw firstFailure;
        }
      }
      setSaved(result);
      if (strategyKey && result?.strategy_id && result?.version) {
        sessionStorage.setItem(strategyKey, JSON.stringify({
          strategy_id: result.strategy_id,
          version: result.version,
        }));
      }
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function toggleConfidentialFloor() {
    if (!saved) return;
    if (showFloor) {
      setShowFloor(false);
      return;
    }
    if (!confidential || confidential.version !== saved.version) {
      setBusy(true);
      setError("");
      try {
        const data = await request(`/negotiation-strategy/runs/${saved.strategy_id}/versions/${saved.version}/confidential`);
        setConfidential(data);
        setShowFloor(true);
      } catch (failure) {
        setError(failure.message);
      } finally {
        setBusy(false);
      }
    } else {
      setShowFloor(true);
    }
  }

  return <div className="batching-panel ns-panel">
    <section className="queue-panel claim-panel batching-panel" aria-labelledby="batna-heading">
      <div className="claim-panel-heading">
        <div>
          <h2 id="batna-heading">BATNA &amp; Negotiation Strategy</h2>
          <p className="evidence-subtitle">Opening offer, expected Federal IDR outcome, and confidential settlement floor.</p>
        </div>
        {saved && <div className="evidence-banner-actions">
          <span className="evidence-status-pill">v{saved.version}</span>
          <button type="button" className="text-action" disabled={busy} onClick={toggleConfidentialFloor}>
            {showFloor ? "Hide confidential floor" : "Reveal confidential floor"}
          </button>
        </div>}
      </div>

      {loading && <p role="status">Loading upstream A12, A05, A06, and A14 inputs…</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {!loading && !ready && <div className="evidence-callout">
        <strong>Prerequisites required before running Strategy &amp; BATNA (A13)</strong>
        <ul>
          {missingPrereqs.map((item) => <li key={item}>{item}</li>)}
        </ul>
      </div>}

      {ready && <form className="consolidation-form" onSubmit={runStrategy}>
        <label>
          <span>Estimated IDR win chance</span>
          <select value={winProb} disabled={busy} onChange={(e) => setWinProb(e.target.value)}>
            <option value="0.40">Very low (40%)</option>
            <option value="0.50">Low (50%)</option>
            <option value="0.65">Baseline (65%)</option>
            <option value="0.80">Strong (80%)</option>
            <option value="0.90">Very strong (90%)</option>
          </select>
        </label>
        <button type="submit" className="primary-action" disabled={busy || !selectedScenario}>
          {busy ? "Generating…" : saved ? "Save new strategy version" : "Generate negotiation strategy"}
        </button>
      </form>}

      {saved && <div className="batching-results">
        <dl className="claim-kpis ns-kpis">
          <div className="ns-kpi-opening">
            <dt>
              Recommended opening offer
              <span className="cf-formula">
                {upstream.a12?.result?.claims?.length > 1 ? `batch (${upstream.a12.result.claims.length} claims) ` : ""}
                {money(upstream.a12?.result?.total_underpayment_exposure, saved.currency)} × 75% × 100%
              </span>
            </dt>
            <dd>{money(saved.recommended_opening_offer, saved.currency)}</dd>
          </div>
          <div>
            <dt>Target settlement <span className="cf-formula">expected gross × target fraction</span></dt>
            <dd>{money(saved.target_settlement_amount, saved.currency)}</dd>
          </div>
          {showFloor && confidential ? <>
            <div data-tone="ok">
              <dt>Confidential floor (BATNA) <span className="cf-formula">expected net Federal IDR value</span></dt>
              <dd>{money(confidential.minimum_acceptable_amount, confidential.currency)}</dd>
              <span className="cf-formula">
                Recommended path: {label(confidential.comparison?.financial_comparison?.higher_expected_value)}
              </span>
            </div>
            <div>
              <dt>Settlement advantage <span className="cf-formula">proposed settlement − confidential floor</span></dt>
              <dd>{money(confidential.comparison?.financial_comparison?.settlement_advantage_over_alternative, confidential.currency)}</dd>
            </div>
          </> : (
            <div className="ns-kpi-locked">
              <dt>Confidential floor (BATNA) <span className="cf-formula">internal walk-away minimum</span></dt>
              <dd>Hidden</dd>
              <span className="cf-formula">Click Reveal confidential floor above to view</span>
            </div>
          )}
        </dl>

        <article className="batching-card">
          <div className="batching-card-head">
            <div>
              <h3>Negotiation strategy</h3>
              <span className="cf-formula">how to negotiate with these numbers</span>
            </div>
          </div>
          <ul className="ns-talking-points">
            <li>
              <span className="cf-code-pill">1. Open</span>
              <span>Propose <strong>{money(saved.recommended_opening_offer, saved.currency)}</strong> to the payer to open negotiation.</span>
            </li>
            <li>
              <span className="cf-code-pill">2. Target</span>
              <span>If the payer counters, aim to settle at or above <strong>{money(saved.target_settlement_amount, saved.currency)}</strong>.</span>
            </li>
            <li>
              <span className="cf-code-pill">3. Floor</span>
              <span>
                {showFloor && confidential ? (
                  <>
                    Do not accept below <strong>{money(confidential.minimum_acceptable_amount, confidential.currency)}</strong>.
                    {" "}
                    At a <strong>{Math.round(Number(confidential.comparison?.financial_comparison?.alternative_success_probability || 0) * 100)}%</strong> IDR win chance, going to Federal IDR averages <strong>{money(confidential.comparison?.financial_comparison?.expected_net_alternative, confidential.currency)}</strong> net — so settling at <strong>{money(confidential.comparison?.financial_comparison?.proposed_settlement, confidential.currency)}</strong> gives you <strong>{money(confidential.comparison?.financial_comparison?.settlement_advantage_over_alternative, confidential.currency)}</strong> more than IDR (<strong>{label(confidential.comparison?.financial_comparison?.higher_expected_value)}</strong> path).
                  </>
                ) : (
                  <>Click <strong>Reveal confidential floor</strong> above to see your private walk-away minimum and BATNA comparison.</>
                )}
              </span>
            </li>
            <li>
              <span className="cf-code-pill">4. Escalate</span>
              <span>If the payer refuses your floor before the filing window closes, proceed to <strong>5. IDR Preparation</strong>.</span>
            </li>
          </ul>
        </article>

        <p className="ns-next-step">
          <strong>Next step:</strong> Send the draft message to the payer during open negotiation. If they refuse to meet your confidential floor, proceed to <strong>5. IDR Preparation</strong>.
        </p>

        <small className="evidence-banner-meta">Saved {shortDateTime.format(new Date(saved.created_at))}</small>
      </div>}
    </section>
  </div>;
}
