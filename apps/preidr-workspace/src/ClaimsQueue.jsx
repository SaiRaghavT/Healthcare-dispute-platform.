import React, { useEffect, useState } from "react";
import { demoClaimSearch, formatClaimId } from "./claimDisplay.js";

const pageSize = 25;
const emptyFilters = { search: "", analysis_status: "", date_from: "", date_to: "" };
const statuses = { COMPLETED: "Completed", PENDING_REVIEW: "Not analysed", NOT_ANALYZED: "Not analyzed", FAILED: "Failed" };
const dateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });

export default function ClaimsQueue({ user, providerId, onSessionExpired, onRegister, onOpen }) {
  const canAnalyze = user.permissions?.includes("analysis:view");
  const [draft, setDraft] = useState(emptyFilters);
  const [query, setQuery] = useState({ ...emptyFilters, offset: 0 });
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [dateError, setDateError] = useState("");
  const { offset, ...filters } = query;
  const filtered = Object.values(filters).some(Boolean);
  const noRegisteredClaims = result?.total === 0 && !filtered;

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({
      offset: query.offset, limit: pageSize, provider_organization_id: providerId, remittance_first: "true",
    });
    Object.entries(query).forEach(([key, value]) => { if (key !== "offset" && value) params.set(key, value); });
    async function fetchPage() {
      const response = await fetch("/api/v1/provider-preidr/registered-claims?" + params, {
          signal: controller.signal, cache: "no-store",
      });
      if (response.status === 401) {
        if (!controller.signal.aborted) onSessionExpired();
        return null;
      }
      if (response.status === 403) throw new Error("Your account does not have permission to view claims.");
      if (!response.ok) throw new Error("The claims queue is unavailable. Try again.");
      return response.json();
    }
    async function load() {
      try {
        let data = await fetchPage();
        const demoId = demoClaimSearch(query.search);
        if (data?.total === 0 && demoId && !controller.signal.aborted) {
          params.set("search", demoId);
          data = await fetchPage();
        }
        if (data && !controller.signal.aborted) setResult(data);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure.message);
      }
    }
    load();
    return () => controller.abort();
  }, [query, providerId, onSessionExpired]);

  function loadPage(nextQuery) {
    setResult(null);
    setError("");
    setQuery(nextQuery);
  }

  function clearFilters() {
    setDraft(emptyFilters);
    setDateError("");
    loadPage({ ...emptyFilters, offset: 0 });
  }

  function applyFilters(event) {
    event.preventDefault();
    if (draft.date_from && draft.date_to && draft.date_from > draft.date_to) {
      setDateError("The end date must be on or after the start date.");
      return;
    }
    setDateError("");
    loadPage({ ...draft, search: draft.search.trim(), analysis_status: canAnalyze ? draft.analysis_status : "", offset: 0 });
  }

  function update(field, value) {
    setDraft({ ...draft, [field]: value });
    if (field.startsWith("date_")) setDateError("");
  }

  const registerAction = <button className="primary-action register-action" type="button" onClick={onRegister}>
    <span aria-hidden="true">+</span> Import claim
  </button>;

  return <>
    <div className="queue-heading">
      <h1 id="workspace-title" tabIndex={-1}>Claims Queue</h1>
      {!noRegisteredClaims && registerAction}
    </div>
    <div className="queue-panel">
      {!noRegisteredClaims && <form className="queue-search" onSubmit={applyFilters}>
        <div>
          <label htmlFor="claim-search">Claim ID</label>
          <input id="claim-search" type="search" value={draft.search} maxLength={255} onChange={(event) => update("search", event.target.value)} placeholder="Search by claim ID" />
        </div>
        {canAnalyze && <div><label htmlFor="analysis-status">Claim analysis (A02)</label>
          <select id="analysis-status" value={draft.analysis_status} onChange={(event) => update("analysis_status", event.target.value)}>
            <option value="">All statuses</option>
            {Object.entries(statuses).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>}
        <fieldset className="service-date">
          <legend>Encounter date</legend>
          <div>
            <input type="date" aria-label="Service date from" value={draft.date_from} onChange={(event) => update("date_from", event.target.value)} aria-invalid={Boolean(dateError)} />
            <span aria-hidden="true">–</span>
            <input type="date" aria-label="Service date to" value={draft.date_to} onChange={(event) => update("date_to", event.target.value)} aria-invalid={Boolean(dateError)} />
          </div>
        </fieldset>
        <div className="filter-actions">
          <button className="primary-action" type="submit">Apply filters</button>
          <button className="text-action" type="button" onClick={clearFilters}>Clear filters</button>
        </div>
        {dateError && <p className="error filter-error" role="alert">{dateError}</p>}
      </form>}
      {error ? <div className="queue-empty" role="alert"><p>{error}</p><button type="button" onClick={() => loadPage({ ...query })}>Retry</button></div>
        : !result ? <p className="queue-empty" role="status">Loading claims...</p>
          : !result.items.length ? <div className="queue-empty">
            <h2>{filtered ? "No claims match these filters" : "No validated claims yet"}</h2>
            <p>{filtered ? "Clear your filters to see all validated claims." : "Import a claim to validate it and add it to the queue."}</p>
            {filtered ? <button type="button" onClick={clearFilters}>Clear filters</button>
              : registerAction}
          </div>
            : <>
              <div className="queue-table" tabIndex={0} role="region" aria-label="Validated claims">
                <table>
                  <thead><tr><th scope="col">Claim ID</th><th scope="col">Payer ID</th><th scope="col">Encounter date</th>{canAnalyze && <th scope="col">Claim analysis (A02)</th>}<th scope="col">Actions</th></tr></thead>
                  <tbody>{result.items.map((claim) => {
                    const claimId = formatClaimId(claim.external_claim_id || claim.source_claim_id);
                    const status = claim.analysis_status || "NOT_ANALYZED";
                    return <tr key={claim.canonical_claim_id}>
                      <th scope="row">{claimId}</th>
                      <td className="payer-id">{claim.payer_organization_id || "Unavailable"}</td>
                      <td>{claim.date_of_service ? dateFormat.format(new Date(claim.date_of_service)) : "Unavailable"}</td>
                      {canAnalyze && <td><span className={"claim-badge " + status.toLowerCase()}>{statuses[status] || "Unavailable"}</span></td>}
                      <td><button className="text-action" type="button" onClick={() => onOpen(claim)} aria-label={"Open claim " + claimId}>Open claim</button></td>
                    </tr>;
                  })}</tbody>
                </table>
              </div>
              <nav className="queue-pages" aria-label="Claims pages">
                <span>{offset + 1}–{offset + result.items.length} of {result.total} claims</span>
                <div>
                  <button type="button" disabled={offset === 0} onClick={() => loadPage({ ...query, offset: offset - pageSize })}>Previous</button>
                  <button type="button" disabled={offset + result.items.length >= result.total} onClick={() => loadPage({ ...query, offset: offset + pageSize })}>Next</button>
                </div>
              </nav>
            </>}
    </div>
  </>;
}
