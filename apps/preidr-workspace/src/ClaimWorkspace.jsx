import React, { useCallback, useEffect, useId, useState } from "react";
import ClaimDocuments from "./ClaimDocuments.jsx";
import { adjustmentTotal, minorDecimal, paymentBreakdown } from "./remittanceBreakdown.js";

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

function CopyValue({ label, value }) {
  const [feedback, setFeedback] = useState("");
  if (!value) return null;
  return <span className="overview-copy">
    <button className="text-action" type="button" aria-label={`Copy ${label}`} title={`Copy ${label}`} onClick={async () => {
      try {
        await navigator.clipboard.writeText(String(value));
        setFeedback("Copied");
      } catch {
        setFeedback("Copy failed");
      }
    }}><EraIcon name="copy"/></button>
    <span role="status">{feedback}</span>
  </span>;
}

const snapshotDateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "long", timeZone: "UTC" });

function RemittanceIcon() {
  return <svg viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.5">
    <path d="M16 5h23l10 10v42H16a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3Z"/>
    <path d="M39 5v12h10M21 25h20M21 33h20M21 41h14"/>
  </svg>;
}

const codeDescriptions = {
  "2": ["Coinsurance", "The payer reported this amount as patient coinsurance."],
  "45": ["Fee schedule adjustment", "The billed charge exceeds the applicable fee schedule or maximum allowable amount."],
};
const groupNames = { CO: "Contractual obligation", PR: "Patient responsibility", OA: "Other adjustment", PI: "Payer-initiated reduction" };
const claimStatusNames = { "1": "Processed as primary", "2": "Processed as secondary", "3": "Processed as tertiary", "4": "Denied", "22": "Reversal of previous payment" };
const eraIcons = {
  receipt: <><path d="M5 3h14v18l-3-2-4 2-4-2-3 2z"/><path d="M8 8h8m-8 4h8m-8 4h4"/></>,
  clipboard: <><rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2m-7 9 3 3 5-6"/></>,
  wallet: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M21 10h-6v4h6"/></>,
  user: <><circle cx="12" cy="7" r="4"/><path d="M4 22v-2a8 8 0 0 1 16 0v2"/></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></>,
  chevron: <path d="m9 5 7 7-7 7"/>,
};
function EraIcon({ name }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{eraIcons[name]}</svg>;
}

function AdjustmentTable({ adjustments, amount }) {
  if (!adjustments.length) return <p className="era-note">No adjustments reported.</p>;
  return <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Payer adjustments">
    <table><thead><tr><th scope="col">Adjustment</th><th scope="col">Applies to</th><th scope="col" className="era-number">Amount</th></tr></thead>
      <tbody>{adjustments.map(({ item, scope }, index) => {
        const [title, description] = codeDescriptions[item.carc] || [groupNames[item.group_code] || "Reported adjustment", "Reason description unavailable."];
        return <tr key={item.adjustment_id || index}><th scope="row">
          <strong>{title}</strong>
          <small><abbr title={groupNames[item.group_code] || "Claim adjustment group code"}>{item.group_code || "Not reported"}</abbr> ? <abbr title="Claim Adjustment Reason Code">CARC</abbr> {item.carc || "Not reported"}</small>
          <small>{description}{item.quantity != null && " Quantity: " + item.quantity + "."}</small>
        </th><td>{scope}</td><td className={"era-number era-adjustment-" + (item.group_code || "").toLowerCase()}>{amount(item.amount)}</td></tr>;
      })}</tbody>
    </table>
  </div>;
}

function PayerRecord({ row, currency }) {
  const [expanded, setExpanded] = useState({});
  const [copyStatus, setCopyStatus] = useState("");
  const fieldId = useId();
  const evidence = row.evidence || {};
  const payment = row.payment;
  const amount = (value) => money(value?.amount ?? value, value?.currency || currency);
  const lines = evidence.service_lines || [];
  const remarks = (entries = []) => entries.map((entry) => entry.code).filter(Boolean).join(", ") || "Not reported";
  const reportedDates = (entries = []) => entries.map(({ qualifier, value }) => qualifier + ": " + date(value)).join(", ") || "Not reported";
  const lineAdjustments = (line, index) => (line.adjustments || []).map((item) => ({
    item, scope: "Service line " + (index + 1) + (line.service_identifier?.procedure_code ? " ? " + line.service_identifier.procedure_code : ""),
  }));
  const adjustments = [
    ...(evidence.adjustments || []).map((item) => ({ item, scope: "Claim" })),
    ...lines.flatMap(lineAdjustments),
  ];
  const billed = evidence.payer_reported_submitted_charge;
  const allowed = evidence.payer_reported_allowed_amount;
  const eraCurrency = billed?.currency || currency;
  const digits = /^[A-Z]{3}$/.test(eraCurrency || "") ? new Intl.NumberFormat("en", { style: "currency", currency: eraCurrency }).resolvedOptions().maximumFractionDigits : 2;
  const breakdown = paymentBreakdown(evidence, adjustments, digits, row.active_for_payment);
  const total = adjustmentTotal(adjustments, eraCurrency, digits);
  const ratio = billed?.currency && billed.currency === allowed?.currency && allowed.amount != null && Number(billed.amount) > 0 && Number(allowed.amount) >= 0
    ? new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 }).format(Number(allowed.amount) / Number(billed.amount)) + " of billed amount" : "Payer-reported allowed amount";
  const statusCode = evidence.claim_status_code;
  const lineage = evidence.lineage;
  const technical = [
    ["Payer ID", evidence.payer_identifier?.identifier], ["Payee ID", evidence.provider_identifier?.identifier],
    ["Transaction control number", payment?.transaction_control_number], ["Payment trace number", payment?.trace_number],
    ["Raw claim status code", statusCode], ["ERA transaction ID", evidence.transaction_id],
    ["Adjudication ID", row.adjudication_id],
  ];
  const history = [lineage?.predecessor_event_ids?.length, lineage?.replaces_adjudication_id, lineage?.reverses_adjudication_id].some(Boolean)
    || (lineage?.event_type && !["ORIGINAL", "UNKNOWN"].includes(lineage.event_type));

  async function copy(label, value) {
    try {
      await navigator.clipboard.writeText(String(value));
      setCopyStatus(label + " copied.");
    } catch {
      setCopyStatus("Could not copy " + label.toLowerCase() + ".");
    }
  }

  return <article className="payer-record">
    <header className="claim-panel-heading era-header">
      <div><h2>Remittance overview</h2>
        {row.active_for_payment && <p>Accepted remittance linked</p>}
        <p>Payer claim reference: <strong>{evidence.payer_claim_control_number || "Not reported"}</strong></p>
      </div>
      <span className={row.active_for_payment ? "claim-badge completed" : "claim-badge"}>{row.active_for_payment ? "Active for payment" : "Inactive"}</span>
    </header>
    <dl className="era-totals">
      {[
        ["receipt", "Billed amount", billed, "Original billed charges"],
        ["clipboard", "Allowed amount", allowed, ratio],
        ["wallet", "Payer paid", evidence.payer_paid_amount, "Reported payer payment"],
        ["user", "Patient responsibility", evidence.patient_responsibility_amount, "Patients share"],
      ].map(([icon, label, value, description]) => <div key={label} className={"era-total-" + icon}>
        <dt><EraIcon name={icon}/>{label}</dt><dd>{amount(value)}</dd><small>{description}</small>
      </div>)}
    </dl>
    <section className="era-card">
      <h3>Payment breakdown</h3>
      {breakdown.segments ? <>
        <div className="era-bar" role="group" aria-label="Breakdown of billed charges">
          {breakdown.segments.filter(({ value }) => value > 0n).map((segment) => <span key={segment.key} tabIndex={0}
            className={"era-segment era-" + segment.key} style={{ flexGrow: segment.width }}
            title={segment.label + ": " + money(minorDecimal(segment.value, digits), eraCurrency) + " (" + segment.percent + "%)"}
            aria-label={segment.label + ", " + segment.percent + " percent"} />)}
        </div>
        <ul className="era-legend">{breakdown.segments.map((segment) => <li key={segment.key}>
          <span className={"era-dot era-" + segment.key} aria-hidden="true"/><span>{segment.label}</span>
          <strong>{money(minorDecimal(segment.value, digits), eraCurrency)}</strong><small>{segment.percent}%</small>
        </li>)}</ul>
      </> : <p className="era-note">{breakdown.reason}</p>}
    </section>
    <div className="era-metadata">
      <section className="era-card">
        <h3>Claim information</h3>
        <Details fields={[
          ["Billing claim reference", evidence.provider_claim_identifier],
          ["Claim status", claimStatusNames[statusCode] ? claimStatusNames[statusCode] + " (" + statusCode + ")" : statusCode],
          ["Claim filing indicator", evidence.claim_filing_indicator_code],
          ["Payer", evidence.payer_identifier?.name || evidence.payer_identifier?.identifier],
          ["Payee", evidence.provider_identifier?.name || evidence.provider_identifier?.identifier],
          ["Payer-reported dates", reportedDates(evidence.dates)],
          ["Claim remarks (RARC)", remarks(evidence.rarcs)],
        ]}/>
      </section>
      <section className="era-card">
        <h3>Payment information</h3>
        <Details fields={[
          ["Payment date", date(payment?.date)],
          ["Payment method", payment?.method === "ACH" ? "ACH transfer" : payment?.method],
          ["Payment trace number", payment?.trace_number],
          ["Total across the transaction", amount(payment?.amount)],
        ]}/>
        <p className="era-note">A payment transaction can cover multiple claims.</p>
      </section>
    </div>
    <section className="era-card">
      <div className="claim-panel-heading"><h3>Service line payments</h3><span>{lines.length} {lines.length === 1 ? "line" : "lines"}</span></div>
      {lines.length ? <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Remittance service lines">
        <table><thead><tr><th scope="col"><span className="era-visually-hidden">Details</span></th><th scope="col">Line</th><th scope="col">Service code</th><th scope="col">Units</th>
          {["Billed", "Allowed", "Paid"].map((label) => <th key={label} scope="col" className="era-number">{label}</th>)}</tr></thead>
          <tbody>{lines.map((line, index) => {
            const id = line.service_line_adjudication_id || index;
            const rowId = fieldId + "-" + index;
            const identifier = line.service_identifier;
            return <React.Fragment key={id}>
              <tr>
                <td><button className="era-expand" type="button" aria-label={(expanded[id] ? "Collapse" : "Expand") + " service line " + (index + 1)}
                  aria-expanded={Boolean(expanded[id])} aria-controls={rowId} onClick={() => setExpanded({ ...expanded, [id]: !expanded[id] })}><EraIcon name="chevron"/></button></td>
                <th scope="row">{index + 1}</th><td>{identifier?.procedure_code || "Not reported"}</td>
                <td>{line.service_units == null ? "Not reported" : String(line.service_units).replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1")}</td>
                <td className="era-number">{amount(line.line_charge_amount)}</td><td className="era-number">{amount(line.payer_reported_allowed_amount)}</td><td className="era-number">{amount(line.payer_paid_amount)}</td>
              </tr>
              <tr id={rowId} hidden={!expanded[id]} className="era-line-detail"><td colSpan={7}>
                <Details fields={[
                  ["Modifiers", identifier?.modifiers?.join(", ") || "Not reported"], ["Revenue code", identifier?.revenue_code],
                  ["Payer-reported dates", reportedDates(line.dates)], ["Remarks (RARC)", remarks(line.rarcs)], ["Unit measure", line.unit_measure_code],
                ]}/>
                <AdjustmentTable adjustments={lineAdjustments(line, index)} amount={amount}/>
              </td></tr>
            </React.Fragment>;
          })}</tbody>
        </table>
      </div> : <p className="era-note">No service line payments reported.</p>}
    </section>
    <section className="era-card">
      <div className="claim-panel-heading"><h3>Payment adjustments</h3><span>{adjustments.length} reported ? Total {total === null ? "unavailable" : money(minorDecimal(total, digits), eraCurrency)}</span></div>
      <AdjustmentTable adjustments={adjustments} amount={amount}/>
    </section>
    {payment?.provider_adjustments?.length > 0 && <section className="era-card">
      <h3>Provider-level adjustments (PLB)</h3>
      <p className="era-note">These apply to the payment transaction as a whole.</p>
      <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Provider-level adjustments">
        <table><thead><tr><th scope="col">Reason code</th><th scope="col">Reference</th><th scope="col">Effective date</th><th scope="col" className="era-number">Amount</th></tr></thead>
          <tbody>{payment.provider_adjustments.map((item, index) => <tr key={item.provider_adjustment_id || index}>
            <th scope="row">{item.reason_code}</th><td>{item.reference_id || "Not reported"}</td><td>{date(item.effective_date)}</td><td className="era-number">{amount(item.amount)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </section>}
    <details className="era-card"><summary>Technical details and identifiers</summary>
      <dl className="era-identifiers">{technical.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || "Not reported"}
        {value && <button type="button" className="era-copy" aria-label={"Copy " + label} onClick={() => copy(label, value)}><EraIcon name="copy"/></button>}
      </dd></div>)}</dl>
      <p role="status" className="era-note">{copyStatus}</p>
    </details>
    <details className="era-card"><summary>Record reference and correction history</summary>
      {history ? <ol className="era-history"><li>
        <strong>{lineage.event_type?.replaceAll("_", " ")}</strong><span>{row.adjudication_id}</span>
        <Details fields={[
          ["Prior events", lineage.predecessor_event_ids?.join(", ") || "Not reported"],
          ["Reverses", lineage.reverses_adjudication_id], ["Replaces", lineage.replaces_adjudication_id],
        ]}/>
      </li></ol> : <p className="era-note">No correction events reported for this record.</p>}
      <Details fields={[["Record reference", row.adjudication_id], ["Correction state", lineage?.chain_state]]}/>
    </details>
  </article>;
}

export default function ClaimWorkspace({ claim, providerName, csrfToken, onSessionExpired }) {
  const [tab, setTab] = useState("Overview");
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [recordId, setRecordId] = useState("");
  const [notice, setNotice] = useState("");
  const [analysis, setAnalysis] = useState(null);
  const [analysisError, setAnalysisError] = useState("");
  const [analysisAttempt, setAnalysisAttempt] = useState(0);
  const id = claim.external_claim_id || claim.source_claim_id;
  const org = claim.provider_organization_id;
  const claimPath = "/organizations/" + org + "/canonical-claims/" + claim.canonical_claim_id;

  const request = useCallback(async (path, { body, method = "GET", signal, asBlob = false } = {}) => {
    const headers = { "X-Provider-Organization-ID": org };
    if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();
    if (body && !(body instanceof FormData)) headers["Content-Type"] = "application/json";
    const response = await fetch(api + path, {
      method, headers, signal, cache: "no-store",
      body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 401 && !signal?.aborted) onSessionExpired();
    if (response.ok && asBlob) return response.blob();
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
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (!claim.analysis_id) return;
    const controller = new AbortController();
    request(claimPath + "/analysis/history", { signal: controller.signal }).then(({ items }) => {
      const saved = items.find(({ analysis_id }) => analysis_id === claim.analysis_id);
      if (!saved) throw new Error("The saved analysis could not be found.");
      if (!controller.signal.aborted) setAnalysis(saved);
    }).catch((failure) => {
      if (!controller.signal.aborted) setAnalysisError(failure.message);
    });
    return () => controller.abort();
  }, [analysisAttempt, claim.analysis_id, claimPath, request]);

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
  const reportedResponsibility = analysis?.details?.remittance_evidence_analysis?.remittance_reported?.patient_responsibility;
  const patientResponsibility = reportedResponsibility?.length === 1 ? reportedResponsibility[0].amount : null;
  const loadingAnalysis = Boolean(claim.analysis_id && !analysis && !analysisError);
  const analysisComplete = analysis?.analysis_status === "COMPLETED";
  const analysisRunning = busy === "analysis";
  const analysisStatus = analysisRunning ? "Running analysis" : analysisComplete ? "Completed"
    : analysis?.analysis_status ? analysis.analysis_status.replaceAll("_", " ").toLowerCase()
    : loadingAnalysis ? "Loading saved analysis" : analysisError ? "Analysis unavailable"
    : loading ? "Checking remittance" : detailError ? "Remittance status unavailable"
    : ready ? "Ready for analysis" : "Awaiting remittance";
  const journey = [
    ["Intake validation", "Validated", "done"],
    ["Claim analysis", `A02 · ${analysisStatus}`, analysisComplete ? "done" : "current"],
    ["Contract benchmark", analysisComplete ? "A11 · Unavailable in workspace" : "A11 · Awaiting analysis", analysisComplete ? "current" : ""],
    ["Underpayment detection", "A03 · Awaiting verified benchmark", ""],
  ];

  return <>
    <div className="claim-title"><h1 id="workspace-title" tabIndex={-1}>Claim {id}</h1><CopyValue key={id} label="claim ID" value={id}/><span className="claim-badge completed" title="Passed Pre-IDR intake checks and is available for review.">Intake validated</span></div>
    <nav className="claim-tabs" aria-label="Claim workspace">
      {tabs.map((name) => <button key={name} type="button" aria-pressed={tab === name} onClick={() => selectTab(name)}>{name}</button>)}
    </nav>
    {detailError && <p className="error" role="alert">{detailError} <button type="button" onClick={() => load()}>Retry</button></p>}
    {tab !== "Remittance" && error && <p className="error" role="alert">{error}</p>}

    {tab === "Overview" && <div className="claim-overview-stack">
      <section className="claim-journey" aria-labelledby="claim-journey-title">
        <h2 id="claim-journey-title">Claim processing journey</h2>
        <ol>
          {journey.map(([label, status, stage], index) => <li key={label} className={stage} aria-current={stage === "current" ? "step" : undefined}>
            <span className="journey-marker" aria-hidden="true">{stage === "done" ? "✓" : index + 1}</span>
            <strong>{label}</strong>
            <small>{status}</small>
          </li>)}
        </ol>
      </section>
      <section className="queue-panel claim-panel analysis-card" aria-labelledby="claim-analysis-title">
        <div className="claim-panel-heading">
          <h2 id="claim-analysis-title">Claim analysis (A02)</h2>
          <span className={analysisComplete ? "claim-badge completed" : "claim-badge"} role="status">{analysisStatus}</span>
        </div>
        {analysisComplete ? <>
          <p>Saved analysis · Version {analysis.analysis_version}</p>
          <dl className="analysis-totals">{[
            ["Billed", money(analysis.financial?.billed_amount_effective, currency)],
            ["Allowed", money(analysis.financial?.allowed_amount_effective, currency)],
            ["Paid", money(analysis.financial?.paid_amount_effective, currency)],
            ["Patient responsibility", money(patientResponsibility?.amount, patientResponsibility?.currency)],
          ].map(([label, value], index) => <div key={label}><dt>{label}</dt><dd>{value}</dd>
            {index === 3 && patientResponsibility && <small>From remittance</small>}
          </div>)}</dl>
          <details className="analysis-reference">
            <summary>View analysis details</summary>
            <Details fields={[
              ["Snapshot ID", <>{analysis.analysis_id}<CopyValue label="snapshot ID" value={analysis.analysis_id}/></>],
              ["Analysis version", analysis.analysis_version],
              ["Saved on", analysis.created_at ? snapshotDateFormat.format(new Date(analysis.created_at)) : "Unavailable"],
              ["Source snapshot hash", <>{analysis.source_snapshot_hash}<CopyValue label="source snapshot hash" value={analysis.source_snapshot_hash}/></>],
            ]}/>
          </details>
        </> : analysisError ? <p role="alert">{analysisError} <button type="button" onClick={() => {
          setAnalysisError("");
          setAnalysisAttempt((value) => value + 1);
        }}>Retry loading analysis</button></p> : analysisRunning ? <p>Claim analysis is in progress.</p> : !loadingAnalysis && !loading && !detailError && <>
          <p>{ready
            ? "Accepted remittance is linked. Run claim analysis to reconcile the billed, allowed, and paid amounts."
            : "Link the matching payer remittance before running claim analysis."}</p>
        </>}
        {!analysisError && !loadingAnalysis && (analysisComplete || (!loading && !detailError)) && <div className="analysis-actions">
          {ready && !analysisComplete && <button className="primary-action" type="button" disabled={Boolean(busy)} onClick={() => runAction("analysis", async () => {
            setAnalysis(await request(claimPath + "/analysis", { method: "POST" }));
          })}>{busy === "analysis" ? "Running analysis..." : "Run claim analysis"}</button>}
          <button className={ready ? "text-action" : "primary-action"} type="button" onClick={() => selectTab("Remittance")}>{ready ? "View remittance" : "Link remittance"}</button>
        </div>}
      </section>
      {analysisComplete && <section className="queue-panel claim-panel benchmark-card" aria-labelledby="benchmark-title">
        <div><h2 id="benchmark-title">Contract benchmark (A11)</h2><p>Review the applicable contract rate before checking for underpayment. Benchmark verification is unavailable in this claim workspace.</p></div>
        <button type="button" disabled>Verify benchmark</button>
      </section>}
      <section className="queue-panel claim-panel overview-details">
        <div className="claim-panel-heading"><h2>Claim details</h2><span>Claim version {claim.registration_version}</span></div>
        <Details fields={[
          ["Provider organization", providerName], ["Payer ID", <>{claim.payer_organization_id}<CopyValue label="payer ID" value={claim.payer_organization_id}/></>], ["Source system", claim.source_system],
          ["Source claim ID", claim.source_claim_id], ["Service date", date(source?.date_of_service ?? claim.date_of_service)], ["Total billed", billed],
        ]}/>
      </section>
      <details className="queue-panel claim-panel billed-lines">
        <summary>Billed service lines{!loading && !detailError && " · " + lines.length + (lines.length === 1 ? " line" : " lines")}</summary>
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
      </details>
    </div>}

    {tab === "Remittance" && <div className={ready ? "claim-overview remittance-layout remittance-linked" : "claim-overview remittance-layout"}>
      {(!ready || loading || detailError) && <section className="queue-panel claim-panel">
        <h2>Linked remittance</h2>
        {loading ? <p role="status">Loading remittance...</p> : detailError ? <p>Remittance details could not be loaded.</p> :
          <div className="claim-remittance-summary">
            <RemittanceIcon/>
            <h3>{ready ? "Accepted remittance linked" : "No accepted remittance linked"}</h3>
            <p>{ready ? "Accepted remittance is available for claim analysis." : "Link a reviewed payer remittance to continue to claim analysis."}</p>
          </div>}
        <Details fields={[["Claim ID", id], ["Payer ID", claim.payer_organization_id],
          ["Service date", date(source?.date_of_service ?? claim.date_of_service)]]}/>
        {notice && <p role="status">{notice}</p>}
      </section>}
      {!ready && <section className="queue-panel claim-panel">
        <h2>Link remittance</h2>
        <form className="claim-action-form" onSubmit={linkRemittance} aria-busy={busy === "link"}>
          <label htmlFor="payer-record">Adjudication record ID</label>
          <input id="payer-record" value={recordId} maxLength={36} onChange={(event) => { setRecordId(event.target.value); setError(""); setNotice(""); }}
            placeholder="Enter the matching remittance record ID" aria-describedby="payer-record-help" />
          <p id="payer-record-help">Copy the adjudication record ID from the reviewed remittance for this claim and payer.</p>
          <button className="primary-action" type="submit" disabled={!uuid.test(recordId.trim()) || Boolean(busy)}>{busy === "link" ? "Linking..." : "Link remittance"}</button>
          {error && <p className="error" role="alert">{error}</p>}
        </form>
      </section>}
      {adjudications.length > 0 && <section className="queue-panel claim-panel remittance-records" aria-label="Linked payer records">
        {notice && ready && <p role="status">{notice}</p>}
        {[...activeAdjudications, ...adjudications.filter((row) => !row.active_for_payment)]
          .map((row) => <PayerRecord key={row.adjudication_id} row={row} currency={currency}/>)}
      </section>}
    </div>}
    {tab === "Documents & Evidence" && <ClaimDocuments claim={claim} request={request}/>}
  </>;
}
