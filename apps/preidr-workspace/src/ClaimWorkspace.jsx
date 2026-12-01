import React, { useCallback, useEffect, useState } from "react";
import ClaimDocuments from "./ClaimDocuments.jsx";

const api = "/api/v1/provider-preidr";
const tabs = ["Overview", "Remittance", "Documents & Evidence"];
const dateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function date(value) {
  return value && !Number.isNaN(Date.parse(value)) ? dateFormat.format(new Date(value)) : "Unavailable";
}

function money(value, currency) {
  if (value == null) return "Unavailable";
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return String(value);
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(value);
}

function Details({ fields }) {
  return <dl className="claim-facts">{fields.map(([label, value]) => <div key={label}>
    <dt>{label}</dt><dd>{value ?? "Unavailable"}</dd>
  </div>)}</dl>;
}

function RemittanceIcon() {
  return <svg viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.5">
    <path d="M16 5h23l10 10v42H16a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3Z"/>
    <path d="M39 5v12h10M21 25h20M21 33h20M21 41h14"/>
  </svg>;
}

export default function ClaimWorkspace({ claim, csrfToken, onSessionExpired }) {
  const [tab, setTab] = useState("Overview");
  const [detail, setDetail] = useState(null);
  const [provider, setProvider] = useState("");
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [recordId, setRecordId] = useState("");
  const [notice, setNotice] = useState("");
  const [analysis, setAnalysis] = useState(null);
  const id = claim.external_claim_id || claim.source_claim_id;
  const org = claim.provider_organization_id;
  const claimPath = "/organizations/" + org + "/canonical-claims/" + claim.canonical_claim_id;

  const request = useCallback(async (path, { body, method = "GET", signal } = {}) => {
    const headers = { "X-Provider-Organization-ID": org };
    if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();
    if (body && !(body instanceof FormData)) headers["Content-Type"] = "application/json";
    const response = await fetch(api + path, {
      method, headers, signal, cache: "no-store",
      body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 401 && !signal?.aborted) onSessionExpired();
    const result = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = result?.detail;
      const message = typeof detail === "string" ? detail : detail?.message;
      throw new Error(response.status >= 500 ? "The claim service is unavailable. Try again." : message || "The claim request could not be completed.");
    }
    return result;
  }, [org, csrfToken, onSessionExpired]);

  const load = useCallback(async (signal) => {
    setLoading(true);
    setDetailError("");
    try {
      const data = await request("/claim-intake-monitor/" + claim.intake_id, { signal });
      if (!signal?.aborted) setDetail(data);
    } catch (failure) {
      if (!signal?.aborted) setDetailError(failure.message);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [request, claim.intake_id]);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    request("/provider-organizations", { signal: controller.signal }).then(({ items }) => {
      if (!controller.signal.aborted) setProvider(items.find((item) => item.id === org)?.name || "");
    }).catch(() => {});
    return () => controller.abort();
  }, [load, request, org]);

  async function runAction(action, operation) {
    setBusy(action);
    setError("");
    setNotice("");
    try { await operation(); } catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  }

  function selectTab(next) {
    setTab(next);
    setError("");
    setNotice("");
  }

  function linkRemittance(event) {
    event.preventDefault();
    if (!uuid.test(recordId.trim()) || busy) return;
    runAction("link", async () => {
      await request(claimPath + "/remittance-associations", {
        method: "POST", body: { adjudication_record_id: recordId.trim() },
      });
      setRecordId("");
      setNotice("Remittance association saved.");
      await load();
    });
  }

  const source = detail?.source_claim;
  const ready = Boolean(detail?.a02_ready ?? claim.a02_ready);
  const lines = source?.lines || [];
  const currency = source?.currency || claim.currency;
  const billed = money(source?.billed_amount ?? claim.billed_amount, currency);
  const adjudications = detail?.adjudications || [];
  const activeAdjudications = adjudications.filter((row) => row.active_for_payment);
  const patientResponsibility = activeAdjudications.length === 1
    ? activeAdjudications[0].evidence?.patient_responsibility_amount : null;

  return <>
    <div className="claim-title"><h1 id="workspace-title" tabIndex={-1}>Claim {id}</h1><span className="claim-badge completed">Registered</span></div>
    <nav className="claim-tabs" aria-label="Claim workspace">
      {tabs.map((name) => <button key={name} type="button" aria-pressed={tab === name} onClick={() => selectTab(name)}>{name}</button>)}
    </nav>
    {detailError && <p className="error" role="alert">{detailError} <button type="button" onClick={() => load()}>Retry</button></p>}
    {tab !== "Remittance" && error && <p className="error" role="alert">{error}</p>}

    {tab === "Overview" && <>
      <div className="claim-overview">
        <section className="queue-panel claim-panel">
          <div className="claim-panel-heading"><h2>Claim details</h2><span>Registration version {claim.registration_version}</span></div>
          <Details fields={[
            ["Provider organization", provider || org], ["Payer ID", claim.payer_organization_id], ["Source system", claim.source_system],
            ["Source claim ID", claim.source_claim_id], ["Service date", date(source?.date_of_service ?? claim.date_of_service)], ["Total billed", billed],
          ]}/>
        </section>
        <section className="queue-panel claim-panel">
          <h2>Remittance</h2>
          <div className="claim-remittance-summary">
            <RemittanceIcon/>
            <h3>{ready ? "Accepted remittance linked" : "No accepted remittance linked"}</h3>
            <p>{ready ? "View the payer record or run claim analysis." : "Link the matching payer remittance before running claim analysis."}</p>
            <button className={ready ? "text-action" : "primary-action"} type="button" onClick={() => selectTab("Remittance")}>{ready ? "View remittance" : "Link remittance"}</button>
            {ready && <button className="primary-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("analysis", async () => {
              setAnalysis(await request(claimPath + "/analysis", { method: "POST" }));
            })}>{busy === "analysis" ? "Running analysis..." : "Run claim analysis"}</button>}
          </div>
        </section>
      </div>
      <section className="queue-panel claim-panel">
        <h2>Service lines</h2>
        {loading ? <p role="status">Loading service lines...</p> : lines.length > 0 ? <div className="queue-table" tabIndex={0} role="region" aria-label="Service lines">
          <table><thead><tr>{["Line", "Service code", "Modifiers", "Service date", "Units", "Billed amount"].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
            <tbody>{lines.map((line) => <tr key={line.source_path || line.line_number}>
              <th scope="row">{line.line_number}</th><td>{line.service_code || "Unavailable"}</td>
              <td>{line.modifier_concepts?.map((modifier) => modifier.selected?.code).filter(Boolean).join(", ") || "—"}</td>
              <td>{line.service_date ? date(line.service_date) : line.service_period ? [line.service_period.start, line.service_period.end].filter(Boolean).map(date).join(" to ") : "Unavailable"}</td>
              <td>{line.units ?? "Unavailable"}</td><td>{money(line.source_net_amount, line.currency || currency)}</td>
            </tr>)}</tbody>
            <tfoot><tr><th colSpan={5} scope="row">Total billed</th><td>{billed}</td></tr></tfoot>
          </table>
        </div> : !detailError && <p>No service lines are available for this claim.</p>}
      </section>
      {(analysis || claim.analysis_id) && <section className="queue-panel claim-panel">
        <h2>Claim analysis (A02)</h2>
        {analysis ? <Details fields={[
          ["Status", analysis.analysis_status?.replaceAll("_", " ")], ["Version", analysis.analysis_version],
          ["Billed", money(analysis.financial?.billed_amount_effective, currency)],
          ["Allowed", money(analysis.financial?.allowed_amount_effective, currency)],
          ["Paid", money(analysis.financial?.paid_amount_effective, currency)],
          ["Patient responsibility (remittance)", money(patientResponsibility?.amount, patientResponsibility?.currency || currency)],
        ]}/> : <button type="button" disabled={Boolean(busy)} onClick={() => runAction("history", async () => {
          const data = await request(claimPath + "/analysis/history");
          if (!data.items.length) throw new Error("No saved analysis is available.");
          setAnalysis(data.items[0]);
        })}>View saved analysis</button>}
      </section>}
    </>}

    {tab === "Remittance" && <div className="claim-overview remittance-layout">
      <section className="queue-panel claim-panel">
        <h2>Linked remittance</h2>
        {loading ? <p role="status">Loading remittance...</p> : detailError ? <p>Remittance details could not be loaded.</p> :
          <div className="claim-remittance-summary">
            <RemittanceIcon/>
            <h3>{ready ? "Accepted remittance linked" : "No accepted remittance linked"}</h3>
            <p>{ready ? "Accepted remittance is available for claim analysis." : "Link a reviewed payer remittance to continue to claim analysis."}</p>
          </div>}
        <Details fields={[["Claim ID", id], ["Payer ID", claim.payer_organization_id],
          ["Service date", date(source?.date_of_service ?? claim.date_of_service)]]}/>
      </section>
      <section className="queue-panel claim-panel">
        <h2>Link remittance</h2>
        <form className="claim-action-form" onSubmit={linkRemittance} aria-busy={busy === "link"}>
          <label htmlFor="payer-record">Adjudication record ID</label>
          <input id="payer-record" value={recordId} maxLength={36} onChange={(event) => { setRecordId(event.target.value); setError(""); setNotice(""); }}
            placeholder="Enter the matching remittance record ID" aria-describedby="payer-record-help" />
          <p id="payer-record-help">Copy the adjudication record ID from the reviewed remittance for this claim and payer.</p>
          <button className="primary-action" type="submit" disabled={!uuid.test(recordId.trim()) || Boolean(busy)}>{busy === "link" ? "Linking..." : "Link remittance"}</button>
          {error && <p className="error" role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
        </form>
      </section>
      {adjudications.length > 0 && <section className="queue-panel claim-panel remittance-records">
        <h2>Payer records</h2>
        <div className="queue-table" tabIndex={0} role="region" aria-label="Linked payer records">
        <table><thead><tr><th scope="col">Adjudication ID</th><th scope="col">Payment evidence</th><th scope="col">Allowed</th><th scope="col">Paid</th></tr></thead>
          <tbody>{adjudications.map((row) => {
            const { payer_reported_allowed_amount: allowed, payer_paid_amount: paid } = row.evidence || {};
            return <tr key={row.adjudication_id}><th scope="row">{row.adjudication_id}</th><td>{row.active_for_payment ? "Active" : "Inactive"}</td>
              <td>{money(allowed?.amount ?? allowed, allowed?.currency || currency)}</td><td>{money(paid?.amount ?? paid, paid?.currency || currency)}</td></tr>;
          })}</tbody>
        </table>
        </div>
      </section>}
    </div>}
    {tab === "Documents & Evidence" && <ClaimDocuments claim={claim} request={request}/>}
  </>;
}
