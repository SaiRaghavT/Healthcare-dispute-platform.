import React, { useEffect, useMemo, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

function formatMoney(reported) {
  if (!reported || reported.amount == null) return "—";
  const amount = Number(reported.amount);
  const currency = reported.currency || "USD";
  if (!Number.isFinite(amount)) return "—";
  return new Intl.NumberFormat("en-US", { style: "currency", currency, maximumFractionDigits: 0 }).format(amount);
}

export default function Dashboard({ providerId, onSessionExpired, onOpenQueue, onOpenClaim }) {
  const [data, setData] = useState(null);
  const [claims, setClaims] = useState([]);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const sumUrl = "/api/v1/provider-preidr/organizations/" + encodeURIComponent(providerId) + "/dashboard-summary";
    const claimsUrl = `/api/v1/provider-preidr/registered-claims?provider_organization_id=${encodeURIComponent(providerId)}&limit=50&offset=0`;
    Promise.all([
      fetch(sumUrl, { signal: controller.signal, cache: "no-store" }),
      fetch(claimsUrl, { signal: controller.signal, cache: "no-store" }),
    ])
      .then(async ([sumRes, claimsRes]) => {
        if (controller.signal.aborted) return;
        if (sumRes.status === 401 || claimsRes.status === 401) return onSessionExpired();
        if (!sumRes.ok) throw new Error();
        const json = await sumRes.json();
        const claimsJson = claimsRes.ok ? await claimsRes.json() : { items: [] };
        if (!json.registered_claim_summary) throw new Error();
        if (!controller.signal.aborted) {
          setData(json);
          setClaims(claimsJson.items || []);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("Could not load the dashboard summary.");
      });
    return () => controller.abort();
  }, [providerId, onSessionExpired, attempt]);

  const summary = data?.registered_claim_summary;
  const metrics = data?.metrics;
  const payers = data?.payer_breakdown?.length ? data.payer_breakdown : (data?.claim_inventory?.payers || []);
  const totalClaims = summary?.total ?? 0;
  const readyCount = summary?.with_accepted_remittance ?? 0;
  const needsAction = Math.max(0, totalClaims - readyCount);
  const allowedVal = Number(metrics?.total_allowed?.amount) || 0;
  const paidVal = Number(metrics?.total_paid?.amount) || 0;
  const paidShare = allowedVal > 0 ? `${Math.round((paidVal / allowedVal) * 100)}% of allowed` : "Payer payments";
  const maxPayerCount = Math.max(...payers.map((p) => p.claim_count ?? p.count ?? 0), 1);

  const attentionRows = useMemo(() => {
    return claims
      .filter((c) => !c.a02_ready || c.analysis_status !== "COMPLETED")
      .slice(0, 5)
      .map((c) => {
        const hasRem = Boolean(c.a02_ready);
        return {
          claim: c,
          id: formatClaimId(c.external_claim_id || c.source_claim_id),
          action: hasRem ? "Run claim analysis (A02)" : "Link remittance",
          status: hasRem ? "Ready for analysis" : "Needs remittance",
          tone: hasRem ? "is-blue" : "is-amber",
        };
      });
  }, [claims]);

  return (
    <div className="dash-root">
      {error && (
        <p className="error" role="alert">
          {error} <button type="button" onClick={() => { setError(""); setAttempt((v) => v + 1); }}>Retry</button>
        </p>
      )}
      <section className="dash-headlines" aria-label="Dashboard KPIs">
        <article className="dash-kpi">
          <span className="dash-kpi-top">Total claims</span>
          <strong>{summary ? totalClaims : "—"}</strong>
          <small>Registered in queue</small>
        </article>
        <article className="dash-kpi">
          <span className="dash-kpi-top">Total billed</span>
          <strong>{formatMoney(metrics?.total_billed)}</strong>
          <small>Submitted charges</small>
        </article>
        <article className="dash-kpi">
          <span className="dash-kpi-top">Payer paid</span>
          <strong>{formatMoney(metrics?.total_paid)}</strong>
          <small>{paidShare}</small>
        </article>
        <article className="dash-kpi">
          <span className="dash-kpi-top">Potential recovery</span>
          <strong>{formatMoney(metrics?.total_allowed_shortfall)}</strong>
          <small>Allowed shortfall</small>
        </article>
        <article className="dash-kpi">
          <span className="dash-kpi-top">Needs action</span>
          <strong>{summary ? needsAction : "—"}</strong>
          <small>{readyCount} with accepted remittance</small>
        </article>
      </section>

      <section className="dash-grid" aria-label="Dashboard details">
        <article className="dash-panel">
          <header className="dash-panel-head">
            <div><h3>Needs attention</h3><small>Claims waiting on remittance or analysis</small></div>
            <button type="button" className="text-action" onClick={onOpenQueue}>Open Claims Queue</button>
          </header>
          {attentionRows.length === 0 ? (
            <p className="dash-empty">All registered claims have an accepted remittance and completed A02 analysis.</p>
          ) : (
            <ul className="dash-worklist">
              {attentionRows.map((item) => (
                <li key={item.claim.canonical_claim_id}>
                  <button type="button" className="dash-work-row" onClick={() => onOpenClaim?.(item.claim)}>
                    <span className="dash-avatar" aria-hidden="true">{(item.id || "C").slice(0, 2).toUpperCase()}</span>
                    <span className="dash-work-main">
                      <strong>{item.id}</strong>
                      <small>{item.action}{item.claim.billed_amount != null ? ` · ${formatMoney({ amount: item.claim.billed_amount, currency: item.claim.currency })}` : ""}</small>
                    </span>
                    <span className={`dash-badge ${item.tone}`}>{item.status}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </article>

        <article className="dash-panel">
          <header className="dash-panel-head">
            <div><h3>By insurance company</h3><small>Claims and unpaid gap per insurer</small></div>
            <span className="dash-badge is-blue">{payers.length} {payers.length === 1 ? "insurer" : "insurers"}</span>
          </header>
          {payers.length === 0 ? (
            <p className="dash-empty">No insurance company breakdown available yet.</p>
          ) : (
            <div className="queue-table" tabIndex={0} role="region" aria-label="Claims by insurance company">
              <table>
                <thead><tr><th scope="col">Insurance company</th><th scope="col">Claims</th><th scope="col" className="era-number">Unpaid gap</th></tr></thead>
                <tbody>{payers.slice(0, 6).map((p) => {
                  const count = p.claim_count ?? p.count ?? 0;
                  const name = p.payer_name || p.name || p.id || "Unknown";
                  return <tr key={p.id || name}>
                    <th scope="row">{name}</th>
                    <td>{count}</td>
                    <td className="era-number">{formatMoney(p.total_allowed_shortfall)}</td>
                  </tr>;
                })}</tbody>
              </table>
            </div>
          )}
        </article>
      </section>
    </div>
  );
}
