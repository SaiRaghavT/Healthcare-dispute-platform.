import React, { useEffect, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

const api = "/api/v1/provider-preidr";
const dateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });

function displayDate(value) {
  return value ? dateFormat.format(new Date(value)) : "—";
}

function money(value, currency) {
  if (value == null || !currency) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency", currency, maximumFractionDigits: 0,
  }).format(value);
}

function claimAction(claim, deadline) {
  if (!claim.a02_ready) return { stage: "Intake", blocker: "Remittance needed", action: "Review remittance", route: "intake", tab: "Remittance" };
  if (!claim.analysis_status || claim.analysis_status === "NOT_ANALYZED") return { stage: "Analysis", blocker: "Analysis needed", action: "Assess claim", route: "intake" };
  if (claim.analysis_status !== "COMPLETED") return { stage: "Analysis", blocker: "Analysis needs review", action: "Review analysis", route: "intake" };
  return deadline
    ? { stage: "Deadline review", blocker: null, action: "Review deadline", route: "pathway", tab: "Deadlines" }
    : { stage: "Pathway review", blocker: "Deadline unverified", action: "Review eligibility", route: "pathway" };
}

export default function Dashboard({ providerId, onSessionExpired, onOpenQueue, onOpenClaim }) {
  const [data, setData] = useState(null);
  const [claims, setClaims] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [search, setSearch] = useState("");
  const [payer, setPayer] = useState("");
  const [stage, setStage] = useState("");
  const [blocker, setBlocker] = useState("");
  const [deadlineFilter, setDeadlineFilter] = useState("");
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(6);

  useEffect(() => {
    const controller = new AbortController();
    const id = encodeURIComponent(providerId);
    async function read(path) {
      const response = await fetch(api + path, { signal: controller.signal, cache: "no-store" });
      if (response.status === 401 && !controller.signal.aborted) onSessionExpired();
      if (!response.ok) throw new Error("Could not load dashboard data.");
      return response.json();
    }
    async function loadClaims() {
      const records = [];
      let offset = 0;
      while (!controller.signal.aborted) {
        const result = await read(`/registered-claims?provider_organization_id=${id}&limit=100&offset=${offset}`);
        records.push(...result.items);
        offset += result.items.length;
        if (!result.items.length || offset >= result.total) break;
      }
      return records;
    }
    Promise.allSettled([read(`/organizations/${id}/dashboard-summary`), loadClaims()]).then(([summary, queue]) => {
      if (controller.signal.aborted) return;
      setData(summary.status === "fulfilled" ? summary.value : null);
      setClaims(queue.status === "fulfilled" ? queue.value : null);
      const failures = [
        summary.status === "rejected" && "the dashboard summary",
        queue.status === "rejected" && "the claims queue",
      ].filter(Boolean);
      setError(failures.length ? "Could not load " + failures.join(" or ") + "." : "");
    });
    return () => controller.abort();
  }, [providerId, onSessionExpired, attempt]);

  const metrics = data?.metrics;
  const coverage = metrics?.deadline_coverage;
  const deadlines = coverage?.deadlines ?? [];
  const deadlinesByClaim = new Map(deadlines.map((deadline) => [deadline.claim_id, deadline]));
  const payerNames = new Map((data?.claim_inventory?.payers ?? []).map(({ id, name }) => [id, name]));
  const rows = (claims ?? []).map((claim) => {
    const deadline = deadlinesByClaim.get(claim.canonical_claim_id);
    return {
      claim, deadline,
      id: formatClaimId(claim.external_claim_id || claim.source_claim_id) || claim.canonical_claim_id,
      payer: claim.payer_name || payerNames.get(claim.payer_organization_id) || claim.payer_organization_id || "Unavailable",
      ...claimAction(claim, deadline),
    };
  });
  const query = search.trim().toLowerCase();
  const filtered = rows.filter((row) =>
    (!query || [row.id, row.payer, row.stage, row.blocker].some((value) => value?.toLowerCase().includes(query)))
    && (!payer || row.payer === payer)
    && (!stage || row.stage === stage)
    && (!blocker || row.blocker === blocker)
    && (!deadlineFilter || (deadlineFilter === "approaching"
      ? row.deadline?.business_days_remaining >= 0 && row.deadline.business_days_remaining <= 7
      : Boolean(coverage && !row.deadline))),
  ).sort((left, right) => (left.deadline?.date ?? "9999").localeCompare(right.deadline?.date ?? "9999"));
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, pageCount - 1);
  const firstRow = currentPage * pageSize;
  const loading = !data && !claims && !error;
  const payerSummary = data?.payer_breakdown ?? [];
  const upcoming = deadlines.filter(({ business_days_remaining }) => business_days_remaining >= 0).slice(0, 4);
  const missing = coverage ? coverage.unavailable_count + coverage.stale_count : null;

  function changeFilter(setter, value) {
    setter(value);
    setPage(0);
  }

  function filterSelect(label, value, setter, options) {
    return <select aria-label={label} value={value} onChange={(event) => changeFilter(setter, event.target.value)}>
      <option value="">{label}: All</option>
      {options.map((option) => <option key={option} value={option}>{option}</option>)}
    </select>;
  }

  return <div className="dash-root preidr-triage">
    <div className="preidr-triage-header">
      <button className="primary-action" type="button" onClick={onOpenQueue}>Open Claims Queue</button>
    </div>
    {error && <p className="error" role="alert">{error} <button type="button" onClick={() => setAttempt((value) => value + 1)}>Retry</button></p>}
    {loading && <p role="status">Loading dashboard…</p>}
    <section className="dash-headlines" aria-label="Claims requiring attention">
      {[
        ["Verified deadlines approaching", coverage?.approaching_count, "Next 7 business days", "approaching"],
        ["Deadline evidence missing", missing, "Includes stale or unverified dates", "unverified"],
        ["Blocking evidence gaps", null, "Review in the claim workspace"],
        ["Packages awaiting sign-off", null, "Organization count unavailable"],
      ].map(([title, count, note, filter]) => {
        const content = <><span className="dash-kpi-top">{title}</span><strong>{count ?? "—"}</strong><small>{note}</small></>;
        return filter
          ? <button className="dash-kpi" type="button" key={title} disabled={!coverage || !claims}
              aria-pressed={deadlineFilter === filter} onClick={() => changeFilter(setDeadlineFilter, deadlineFilter === filter ? "" : filter)}>{content}</button>
          : <article className="dash-kpi" key={title}>{content}</article>;
      })}
    </section>
    <div className="preidr-triage-grid">
      <section className="dash-panel">
        <header className="dash-panel-head">
          <div><h2>Claims Requiring Attention</h2><small>Claims with upcoming deadlines, blockers, or next actions</small></div>
          {claims && <span className="dash-badge is-blue" role="status">{filtered.length} claims</span>}
        </header>
        <div className="preidr-triage-filters">
          <input type="search" aria-label="Search claims" placeholder="Search by claim ID, payer, or blocker" value={search}
            onChange={(event) => changeFilter(setSearch, event.target.value)} />
          {filterSelect("Payer", payer, setPayer, [...new Set(rows.map((row) => row.payer))].sort())}
          {filterSelect("Stage", stage, setStage, ["Intake", "Analysis", "Deadline review", "Pathway review"])}
          {filterSelect("Blocker", blocker, setBlocker, ["Remittance needed", "Analysis needed", "Analysis needs review", "Deadline unverified"])}
          <select aria-label="Deadline" value={deadlineFilter} onChange={(event) => changeFilter(setDeadlineFilter, event.target.value)}>
            <option value="">Deadline: All</option><option value="approaching">Next 7 business days</option><option value="unverified">Unverified</option>
          </select>
        </div>
        {filtered.length > 0 ? <>
          <div className="queue-table" role="region" aria-label="Claims requiring attention" tabIndex={0}>
            <table>
              <thead><tr>{["Claim ID", "Payer", "Service date", "Current stage", "Next deadline", "Primary blocker", "Next action"].map((title) =>
                <th key={title} scope="col">{title}</th>)}</tr></thead>
              <tbody>{filtered.slice(firstRow, firstRow + pageSize).map((row) => <tr key={row.claim.canonical_claim_id}>
                <th scope="row"><button type="button" className="preidr-triage-link" onClick={() => onOpenClaim(row.claim)}>{row.id}</button></th>
                <td>{row.payer}</td>
                <td>{displayDate(row.claim.date_of_service)}</td>
                <td><span className="dash-badge is-blue">{row.stage}</span></td>
                <td>{row.deadline ? <>{displayDate(row.deadline.date)}<small className="preidr-deadline-name">{row.deadline.name}</small></>
                  : coverage ? <span className="dash-badge is-amber">Unverified</span> : "Unavailable"}</td>
                <td>{row.blocker ?? "—"}</td>
                <td><button type="button" className="preidr-triage-action" onClick={() => onOpenClaim(row.claim, row.route, row.tab)}>{row.action}</button></td>
              </tr>)}</tbody>
            </table>
          </div>
          <div className="preidr-triage-pagination">
            <span>{firstRow + 1}–{Math.min(firstRow + pageSize, filtered.length)} of {filtered.length} claims</span>
            <label>Rows per page <select value={pageSize} onChange={(event) => changeFilter(setPageSize, Number(event.target.value))}>
              {[6, 12, 24].map((size) => <option key={size}>{size}</option>)}</select></label>
            <button type="button" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Previous</button>
            <button type="button" disabled={currentPage + 1 >= pageCount} onClick={() => setPage(currentPage + 1)}>Next</button>
          </div>
        </> : claims && <p className="dash-empty">{claims.length ? "No claims match these filters." : "No registered claims."}</p>}
      </section>
      <section className="dash-panel preidr-deadlines">
        <header className="dash-panel-head"><div><h2>Upcoming Deadlines</h2><small>Next milestones with reviewed evidence</small></div></header>
        {coverage ? <>
          <h3 className="dash-badge is-green">Verified deadlines</h3>
          {upcoming.length ? <ul className="preidr-deadline-list">{upcoming.map((deadline) => {
            const claim = rows.find((row) => row.claim.canonical_claim_id === deadline.claim_id)?.claim;
            return <li key={deadline.claim_id}><strong>{displayDate(deadline.date)}</strong><div>{deadline.name}<br />
              {claim ? <button type="button" className="preidr-triage-link" onClick={() => onOpenClaim(claim, "pathway", "Deadlines")}>{formatClaimId(deadline.claim_label)}</button>
                : formatClaimId(deadline.claim_label)}</div></li>;
          })}</ul> : <p className="dash-empty">No upcoming verified deadlines.</p>}
          <h3 className="dash-badge is-amber">Needs verification ({missing})</h3>
          {missing > 0 && claims && <button className="preidr-triage-link" type="button" onClick={() => changeFilter(setDeadlineFilter, "unverified")}>View claims with unverified deadlines</button>}
        </> : !loading && <p className="dash-empty">Deadline information is unavailable.</p>}
      </section>
    </div>
    <div className="dash-grid">
      <section className="dash-panel">
        <header className="dash-panel-head"><div><h2>Financial Summary</h2><small>Organization totals{metrics?.currency && ` · ${metrics.currency}`}</small></div></header>
        <dl className="preidr-financial-summary">
          {[
            ["Registered claims", data?.registered_claim_summary?.total],
            ["Total billed", money(metrics?.total_billed, metrics?.currency)],
            ["Payer paid", money(metrics?.total_paid, metrics?.currency)],
            ["Allowed-to-paid gap", money(metrics?.total_allowed_shortfall, metrics?.currency)],
          ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}
        </dl>
      </section>
      <section className="dash-panel">
        <header className="dash-panel-head"><div><h2>Payer Summary</h2><small>Claims and allowed-to-paid gap by payer</small></div></header>
        {payerSummary.length ? <div className="queue-table" role="region" aria-label="Payer summary" tabIndex={0}><table>
          <thead><tr><th scope="col">Payer</th><th scope="col">Claims</th><th scope="col">Allowed-to-paid gap</th></tr></thead>
          <tbody>{payerSummary.slice(0, 6).map((item, index) => <tr key={index}><th scope="row">{item.payer_name}</th>
            <td>{item.claim_count}</td><td>{money(item.total_allowed_shortfall, item.currency)}</td></tr>)}</tbody>
        </table></div> : !loading && <p className="dash-empty">{data ? "No payer breakdown available." : "Payer summary is unavailable."}</p>}
      </section>
    </div>
  </div>;
}
