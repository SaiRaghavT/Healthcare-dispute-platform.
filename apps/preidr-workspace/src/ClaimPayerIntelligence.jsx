import React, { useEffect, useMemo, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

const shortDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
const shortDateTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

function pct(fraction) {
  const num = Number(fraction);
  if (!Number.isFinite(num)) return "—";
  return `${(num * 100).toFixed(1)}%`;
}

function ppDelta(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toFixed(1)} pp`;
}

function formatDate(value) {
  if (!value) return "Date unavailable";
  const parsed = new Date(String(value).length === 10 ? `${value}T00:00:00` : value);
  return Number.isNaN(parsed.getTime()) ? String(value) : shortDate.format(parsed);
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

export default function ClaimPayerIntelligence({ claim, organizationId, payer, request }) {
  const [methodology, setMethodology] = useState(null);
  const [batchContext, setBatchContext] = useState(null);
  const [cohortScope, setCohortScope] = useState("auto");
  const [cohortClaims, setCohortClaims] = useState([]);
  const [selectedIds, setSelectedIds] = useState([]);
  const [dateFrom, setDateFrom] = useState("");
  const [dateThrough, setDateThrough] = useState("");
  const [saved, setSaved] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const currentId = claim.canonical_claim_id;
  const payerId = claim.payer_organization_id;
  const storageKey = organizationId && payerId ? `preidr:a14:${organizationId}:${payerId}` : null;

  useEffect(() => {
    if (!organizationId || !payerId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    Promise.all([
      request("/payer-intelligence/methodology", { signal }).catch(() => null),
      request("/batching", { signal }).catch(() => []),
      request(`/registered-claims?provider_organization_id=${encodeURIComponent(organizationId)}&limit=100&remittance_first=true`, { signal }),
    ]).then(([meth, history, registered]) => {
      if (signal.aborted) return;
      if (meth) setMethodology(meth);
      const samePayer = (registered?.items || []).filter((item) => item.payer_organization_id === payerId);
      setCohortClaims(samePayer);
      const found = findClaimBatch(history, currentId);
      setBatchContext(found);
      const initialIds = found?.batch?.claim_ids?.length
        ? found.batch.claim_ids
        : samePayer.map((item) => item.canonical_claim_id);
      setCohortScope(found ? "batch" : "payer");
      setSelectedIds(initialIds);
      const activeItems = samePayer.filter((item) => initialIds.includes(item.canonical_claim_id));
      const dates = (activeItems.length > 0 ? activeItems : samePayer)
        .map((item) => String(item.date_of_service || "").slice(0, 10))
        .filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d))
        .sort();
      if (dates.length > 0) {
        setDateFrom(dates[0]);
        setDateThrough(dates[dates.length - 1]);
      } else if (claim.date_of_service) {
        const d = String(claim.date_of_service).slice(0, 10);
        setDateFrom(d);
        setDateThrough(d);
      }
    }).catch((failure) => {
      if (!signal.aborted) setError(failure.message);
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [organizationId, payerId, claim.date_of_service, request]);

  useEffect(() => {
    setSaved(null);
    setComparison(null);
    if (!storageKey) return;
    const raw = sessionStorage.getItem(storageKey);
    if (!raw) return;
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch {
      return;
    }
    if (!parsed?.profile_id || !parsed?.version) return;
    const controller = new AbortController();
    request(`/payer-intelligence/profiles/${parsed.profile_id}/versions/${parsed.version}`, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setSaved(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) sessionStorage.removeItem(storageKey);
      });
    return () => controller.abort();
  }, [storageKey, request]);

  const claimLabelById = useMemo(() => {
    const map = new Map([[currentId, formatClaimId(claim.external_claim_id || claim.source_claim_id) || currentId]]);
    cohortClaims.forEach((item) => {
      map.set(item.canonical_claim_id, formatClaimId(item.external_claim_id || item.source_claim_id) || item.canonical_claim_id);
    });
    return map;
  }, [cohortClaims, currentId, claim.external_claim_id, claim.source_claim_id]);

  function applyScope(nextScope) {
    setCohortScope(nextScope);
    const ids = nextScope === "batch" && batchContext?.batch?.claim_ids?.length
      ? batchContext.batch.claim_ids
      : cohortClaims.map((item) => item.canonical_claim_id);
    setSelectedIds(ids);
    const activeItems = cohortClaims.filter((item) => ids.includes(item.canonical_claim_id));
    const dates = (activeItems.length > 0 ? activeItems : cohortClaims)
      .map((item) => String(item.date_of_service || "").slice(0, 10))
      .filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d))
      .sort();
    if (dates.length > 0) {
      setDateFrom(dates[0]);
      setDateThrough(dates[dates.length - 1]);
    }
  }

  function toggleClaim(id) {
    setSelectedIds((prev) => prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]);
  }

  async function runProfile(event) {
    event.preventDefault();
    if (busy || !payerId || selectedIds.length === 0 || !dateFrom || !dateThrough) return;
    setBusy(true);
    setError("");
    setComparison(null);
    const body = {
      payer_organization_id: payerId,
      claim_ids: selectedIds,
      service_date_from: dateFrom,
      service_date_through: dateThrough,
    };
    try {
      const path = saved
        ? `/payer-intelligence/profiles/${saved.profile_id}/versions`
        : "/payer-intelligence/profiles";
      const payload = saved ? { ...body, expected_version: saved.version } : body;
      const result = await request(path, { method: "POST", body: payload });
      setSaved(result);
      if (storageKey && result?.profile_id && result?.version) {
        sessionStorage.setItem(storageKey, JSON.stringify({
          profile_id: result.profile_id,
          version: result.version,
        }));
      }
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function compareWithPrevious() {
    if (busy || !saved || saved.version < 2) return;
    setBusy(true);
    setError("");
    try {
      const result = await request("/payer-intelligence/comparisons", {
        method: "POST",
        body: {
          baseline: { profile_id: saved.profile_id, version: saved.version - 1 },
          comparison: { profile_id: saved.profile_id, version: saved.version },
        },
      });
      setComparison(result);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const res = saved?.result;

  return <section className="queue-panel claim-panel batching-panel pi-panel" aria-labelledby="payer-intel-heading">
    <div className="claim-panel-heading">
      <div>
        <h2 id="payer-intel-heading">Payer Intelligence</h2>
        <p className="evidence-subtitle">
          Historical CARC/RARC and downcoding cohort profile for <strong>{payer || payerId || "this payer"}</strong>.
        </p>
      </div>
      {saved && <div className="evidence-banner-actions">
        <span className="evidence-status-pill">v{saved.version}</span>
        {saved.version >= 2 && <button type="button" className="text-action" disabled={busy} onClick={compareWithPrevious}>
          Compare with v{saved.version - 1}
        </button>}
      </div>}
    </div>

    {loading && <p role="status">Loading payer cohort claims…</p>}
    {error && <p className="error" role="alert">{error}</p>}

    {!loading && !payerId && <p className="analysis-result-note">
      A linked payer organization is required to build a payer cohort profile.
    </p>}

    {!loading && payerId && batchContext && <div className="evidence-banner cf-batch-banner" data-batch-review={batchContext.approved ? "APPROVED" : "PENDING"}>
      <div className="evidence-banner-top pi-banner-row">
        <div className="pi-banner-info">
          <div className="pi-banner-title">
            <span className="evidence-status-pill" data-batch-review={batchContext.approved ? "APPROVED" : "PENDING"}>
              {batchContext.approved ? "Approved batch" : "Eligible batch"}
            </span>
            <span className="evidence-banner-meta">{batchContext.batch.claim_ids.length} claims</span>
          </div>
          <div className="pi-claim-chips">
            {batchContext.batch.claim_ids.map((id) => (
              <span key={id} className="batching-claim-chip">{claimLabelById.get(id) || id}</span>
            ))}
          </div>
        </div>
        <div className="cf-segmented pi-scope-tabs" role="group" aria-label="Payer cohort scope">
          <button type="button" className={cohortScope === "batch" ? "is-active" : ""}
            aria-pressed={cohortScope === "batch"}
            disabled={busy} onClick={() => applyScope("batch")}>
            Batched claims ({batchContext.batch.claim_ids.length})
          </button>
          <button type="button" className={cohortScope === "payer" ? "is-active" : ""}
            aria-pressed={cohortScope === "payer"}
            disabled={busy} onClick={() => applyScope("payer")}>
            All {payer || "payer"} ({cohortClaims.length})
          </button>
        </div>
      </div>
    </div>}

    {!loading && payerId && <form className="batching-card pi-controls-card" onSubmit={runProfile}>
      <div className="pi-date-grid">
        <label>
          <span>Service date from</span>
          <input type="date" value={dateFrom} disabled={busy} onChange={(e) => setDateFrom(e.target.value)} required />
        </label>
        <label>
          <span>Service date through</span>
          <input type="date" value={dateThrough} disabled={busy} onChange={(e) => setDateThrough(e.target.value)} required />
        </label>
        <button type="submit" className="primary-action" disabled={busy || selectedIds.length === 0 || !dateFrom || !dateThrough}>
          {busy ? "Profiling…" : saved ? "Save new profile version" : `Analyze payer cohort (${selectedIds.length})`}
        </button>
      </div>
    </form>}

    {res && <div className="batching-results">
      {(() => {
        const dcPct = Number(res.downcoding_flag_fraction || 0) * 100;
        const riskLevel = dcPct > 25 ? "high" : dcPct >= 10 ? "medium" : "low";
        const riskLabel = riskLevel === "high" ? "High risk" : riskLevel === "medium" ? "Moderate risk" : "Low risk";
        return <dl className="claim-kpis pi-kpis">
          <div>
            <dt>Assessed claims <span className="cf-formula">A04 claims in date window</span></dt>
            <dd>{res.assessed_claim_count}</dd>
            <span className="cf-formula">{res.in_scope_claim_count} in-scope of {res.requested_claim_count} requested</span>
          </div>
          <div>
            <dt>With reported codes <span className="cf-formula">CARC or RARC present</span></dt>
            <dd>{res.assessed_claims_with_reported_codes}</dd>
          </div>
          <div className="pi-risk-card" data-risk={riskLevel}>
            <dt>
              Downcoding rate
              <span className="pi-risk-badge" data-risk={riskLevel}>{riskLabel}</span>
            </dt>
            <dd>{pct(res.downcoding_flag_fraction)}</dd>
            <div className="pi-risk-meter" role="img" aria-label={`Downcoding rate ${pct(res.downcoding_flag_fraction)} (${riskLabel})`}>
              <span style={{ width: `${Math.max(dcPct > 0 ? 4 : 0, Math.min(100, dcPct))}%` }} />
            </div>
            <span className="cf-formula">{res.claims_flagged_for_downcoding} of {res.assessed_claim_count} flagged (flagged ÷ assessed)</span>
          </div>
        </dl>;
      })()}

      <article className="batching-card">
        <div className="batching-card-head">
          <div>
            <h3>CARC &amp; RARC code frequencies</h3>
            <span className="cf-formula">share = code claims ÷ assessed claims</span>
          </div>
          <span className="evidence-status-pill">{res.code_frequencies?.length || 0}</span>
        </div>
        {res.code_frequencies?.length > 0 ? <ul className="pi-freq-list">
          {res.code_frequencies.map((row) => {
            const sharePct = Math.min(100, Number(row.fraction_of_assessed_claims || 0) * 100);
            return <li key={`${row.code_type}-${row.code}`} className="pi-freq-row">
              <div className="pi-freq-top">
                <div className="pi-freq-id">
                  <span className="cf-code-pill" data-code-type={row.code_type}>{row.code_type}</span>
                  <strong>{row.code}</strong>
                  <div className="pi-claim-chips">
                    {row.claim_ids.map((id) => (
                      <span key={id} className="batching-claim-chip">{claimLabelById.get(id) || id}</span>
                    ))}
                  </div>
                </div>
                <div className="pi-freq-stat">
                  <strong>{pct(row.fraction_of_assessed_claims)}</strong>
                  <small className="evidence-banner-meta">({row.claim_count} {row.claim_count === 1 ? "claim" : "claims"})</small>
                </div>
              </div>
              <div className="cf-stack-bar pi-freq-bar" role="img" aria-label={`${row.code_type} ${row.code}: ${pct(row.fraction_of_assessed_claims)}`}>
                <span data-code-type={row.code_type} style={{ width: `${sharePct}%` }} />
              </div>
            </li>;
          })}
        </ul> : <p className="evidence-subtitle">No CARC/RARC codes reported in the assessed claims for this cohort.</p>}
      </article>

      {comparison && <div className="evidence-callout">
        <strong>Comparison: v{comparison.baseline.reference.version} → v{comparison.comparison.reference.version}</strong>
        <p className="evidence-subtitle">
          Shared assessed claims: {comparison.shared_assessed_claim_count} · Downcoding change: {ppDelta(comparison.downcoding?.percentage_point_change)}
        </p>
        {comparison.remittance_codes?.length > 0 && <ul>
          {comparison.remittance_codes.map((item) => (
            <li key={`${item.code_type}-${item.code}`}>
              <strong>{item.code_type} {item.code}</strong>: {pct(item.baseline_fraction)} → {pct(item.comparison_fraction)} ({ppDelta(item.percentage_point_change)})
            </li>
          ))}
        </ul>}
      </div>}

      {res.assessment_sources?.length > 0 && <details className="cf-service-details">
        <summary>
          <span>Audit provenance</span>
          <span className="evidence-status-pill">{res.assessment_sources.length} A04 assessments</span>
        </summary>
        <ul className="batching-checks">
          {res.assessment_sources.map((src) => (
            <li key={src.assessment_id}>
              <strong>{claimLabelById.get(src.claim_id) || src.claim_id}</strong> (claim v{src.claim_version}) · {src.rule_or_model_version}
              <small> · {shortDateTime.format(new Date(src.assessment_created_at))}</small>
            </li>
          ))}
        </ul>
      </details>}

      <small className="evidence-banner-meta">Saved {shortDateTime.format(new Date(saved.created_at))} · {res.methodology_version}</small>
    </div>}

    {methodology && <details className="cf-service-details">
      <summary>
        <span>Methodology</span>
        <span className="evidence-status-pill">{methodology.version}</span>
      </summary>
      <div className="pi-methodology-body">
        <p className="evidence-subtitle">{methodology.cohort_interpretation}</p>
        <p className="evidence-subtitle">{methodology.remittance_interpretation}</p>
        <p className="evidence-subtitle">{methodology.cms_idr_data_scope}</p>
      </div>
    </details>}
  </section>;
}
