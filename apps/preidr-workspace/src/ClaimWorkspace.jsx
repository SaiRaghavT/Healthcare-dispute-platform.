import React, { useCallback, useEffect, useRef, useState } from "react";
import { formatClaimId, formatPayerRef } from "./claimDisplay.js";
import ClaimDocuments from "./ClaimDocuments.jsx";
import ClaimFinancialsStrategy from "./ClaimFinancialsStrategy.jsx";
import ClaimIdrPreparation from "./ClaimIdrPreparation.jsx";
import ClaimPathway from "./ClaimPathway.jsx";
import ClaimVariance from "./ClaimVariance.jsx";
import { adjustmentTotal, minorDecimal, remittanceSummary } from "./remittanceBreakdown.js";

const api = "/api/v1/provider-preidr";
const stages = [
  { id: "intake", label: "1. Claim & Analysis" },
  { id: "variance", label: "2. Variance & Root Cause" },
  { id: "pathway", label: "3. Pathway & Evidence" },
  { id: "financials", label: "4. Financials & Strategy" },
  { id: "idr", label: "5. IDR Preparation" },
];
const tabs = ["Overview", "Remittance"];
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

function humanize(value) {
  return value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
}

function Details({ fields, className = "claim-facts" }) {
  return <dl className={className}>{fields.map(([label, value]) => <div key={label}>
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
    }}><EraIcon name="copy" /></button>
    <span role="status">{feedback}</span>
  </span>;
}

const snapshotDateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "long", timeZone: "UTC" });

const analysisStepCount = 4;
const analysisStepDelay = 1800;

function verifyAnalysisClaim(analysis, canonicalClaimId) {
  const snapshotClaimId = analysis?.source_snapshot?.claim?.canonical_claim_id;
  if (snapshotClaimId && snapshotClaimId !== canonicalClaimId) {
    throw new Error("The analysis returned belongs to a different claim. Its results could not be displayed.");
  }
}

function AnalysisWorkflow({ analysis, claimLabel, currency, patientResponsibility, step, onFinish }) {
  const { financial, financial_evidence: evidence, source_snapshot: snapshot, consistency, remittance } = analysis;
  const records = evidence?.accepted_adjudication_ids ?? [];
  const matches = evidence?.service_line_matches ?? [];
  const snapshotClaim = snapshot?.claim;
  const amountSource = (field, header) => {
    const source = financial?.[field + "_amount_source"];
    if (source === "HEADER") return header;
    if (source === "DERIVED_FROM_LINES") return "Calculated from service lines";
    return "Source unavailable";
  };
  const snapshotCurrency = financial?.currency ?? currency;
  const checks = [...new Set([...(financial?.warnings ?? []), ...(consistency?.issues ?? [])])];

  const steps = [
    {
      title: "Load the saved claim",
      content: snapshotClaim ? <Details fields={[
        ["Claim", claimLabel || "Registered claim"],
        ["Submitted service lines", snapshot?.lines?.length],
      ]} /> : <p>Claim snapshot details are unavailable for this result.</p>,
    },
    {
      title: "Use accepted payer remittance",
      content: <Details fields={[
        ["Accepted payer records", records.length || "Unavailable"],
        ["Remittance lines matched", matches.length ? `${matches.filter(({ status }) => status === "MATCHED").length} of ${matches.length}` : "Unavailable"],
      ]} />,
    },
    {
      title: "Calculate the amounts",
      content: <Details fields={[
        ["Billed", `${money(financial?.billed_amount_effective, snapshotCurrency)} · ${amountSource("billed", "Submitted claim total")}`],
        ["Allowed", `${money(financial?.allowed_amount_effective, snapshotCurrency)} · ${amountSource("allowed", "Payer-reported claim total")}`],
        ["Payer paid", `${money(financial?.paid_amount_effective, snapshotCurrency)} · ${amountSource("paid", "Payer-reported claim total")}`],
        ["Patient responsibility", money(patientResponsibility?.amount, patientResponsibility?.currency)],
      ]} />,
    },
    {
      title: "Check and save the result",
      content: <>
        <Details fields={[
          ["Claim and service line consistency", humanize(consistency?.status)],
          ["Currency check", consistency?.currency_consistent == null ? "Unavailable" : consistency.currency_consistent ? "Consistent" : "Currency mismatch"],
          ["Adjustment reconciliation", humanize(remittance?.status)],
          ["Analysis status", humanize(analysis.analysis_status)],
          ["Saved version", analysis.analysis_version],
        ]} />
        {checks.length > 0 && <ul className="analysis-records">{checks.map(check => <li key={check}>{check}</li>)}</ul>}
      </>,
    },
  ];
  const revealing = step < steps.length;

  return <details className="analysis-workflow" open>
    <summary>How this analysis was produced</summary>
    {revealing && <div className="analysis-playback">
      <div className="analysis-playback-meta">
        <p role="status"><strong>Step {step + 1} of {steps.length}</strong> · {steps[step].title}</p>
        <button className="text-action" type="button" onClick={onFinish}>Show full result</button>
      </div>
    </div>}
    <ol className="analysis-steps">
      {steps.slice(0, step + 1).map(({ title, content }, index) => {
        const state = index < step ? "shown" : "current";
        return <li key={title} data-state={state} aria-current={state === "current" ? "step" : undefined}>
          <span className="analysis-step-marker" aria-hidden="true">{state === "shown" ? "✓" : index + 1}</span>
          <div className="analysis-step-card">
            <div className="analysis-step-heading"><h3>{title}</h3>
              <span className="analysis-step-status">{state === "shown" ? "Shown" : "Revealing"}</span>
            </div>
            {state === "shown" && <div className="analysis-step-body">{content}</div>}
          </div>
        </li>;
      })}
    </ol>
  </details>;
}

function RemittanceIcon() {
  return <svg viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.5">
    <path d="M16 5h23l10 10v42H16a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3Z" />
    <path d="M39 5v12h10M21 25h20M21 33h20M21 41h14" />
  </svg>;
}

const codeDescriptions = {
  "2": ["Coinsurance", "The payer reported this amount as patient coinsurance."],
  "45": ["Fee schedule adjustment", "The billed charge exceeds the applicable fee schedule or maximum allowable amount."],
};
const groupNames = { CO: "Contractual obligation", PR: "Patient responsibility", OA: "Other adjustment", PI: "Payer-initiated reduction" };
const claimStatusNames = { "1": "Processed as primary", "2": "Processed as secondary", "3": "Processed as tertiary", "4": "Denied", "22": "Reversal of previous payment" };
const claimTypeNames = {
  CI: "Commercial Insurance",
  HM: "HMO (Health Maintenance Organization)",
  MB: "Medicare Part B",
  MA: "Medicare Part A",
  MC: "Medicaid",
  BL: "Blue Cross / Blue Shield",
  OF: "Other Federal Program",
  "11": "Other Non-Federal Programs",
  "12": "PPO (Preferred Provider Organization)",
  "13": "POS (Point of Service)",
  "14": "EPO (Exclusive Provider Organization)",
  "15": "Indemnity Insurance",
  "16": "HMO Medicare Risk",
};
const dateQualifierNames = {
  "232": "Statement start",
  "233": "Statement end",
  "472": "Service date",
  "050": "Received by payer",
  "036": "Coverage expiration",
};
const eraIcons = {
  receipt: <><path d="M5 3h14v18l-3-2-4 2-4-2-3 2z" /><path d="M8 8h8m-8 4h8m-8 4h4" /></>,
  clipboard: <><rect x="5" y="4" width="14" height="17" rx="2" /><path d="M9 4V2h6v2m-7 9 3 3 5-6" /></>,
  wallet: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M21 10h-6v4h6" /></>,
  user: <><circle cx="12" cy="7" r="4" /><path d="M4 22v-2a8 8 0 0 1 16 0v2" /></>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></>,
};
function EraIcon({ name }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{eraIcons[name]}</svg>;
}

const whoPaysLabels = {
  CO: "Insurance discount (not billed to patient)",
  PR: "Patient owes",
  OA: "Other adjustment",
  PI: "Payer reduction",
};

function AdjustmentTable({ adjustments, amount, grouped = false }) {
  if (!adjustments.length) return <p className="era-note">No adjustments reported.</p>;
  const renderRows = (rows) => (
    <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Payer adjustments">
      <table>
        <thead><tr><th scope="col">Applies to</th><th scope="col">Code</th><th scope="col">Who absorbs it</th><th scope="col">Reason</th><th scope="col" className="era-number">Amount</th></tr></thead>
        <tbody>{rows.map(({ item, scope }, index) => {
          const [title, description] = codeDescriptions[item.carc] || [groupNames[item.group_code] || "Reported adjustment", "Reason description unavailable."];
          const code = [item.group_code, item.carc].filter(Boolean).join("-") || "Not reported";
          return <tr key={item.adjustment_id || index}>
            <th scope="row">{scope}</th>
            <td>{code}</td>
            <td>{whoPaysLabels[item.group_code] || groupNames[item.group_code] || "Adjustment"}</td>
            <td><strong>{title}</strong><small>{description}</small></td>
            <td className={"era-number era-adjustment-" + (item.group_code || "").toLowerCase()}>{amount(item.amount)}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  );
  if (!grouped) return renderRows(adjustments);

  const byCode = Object.values(adjustments.reduce((acc, entry) => {
    const item = entry.item || {};
    const key = `${item.group_code || ""}-${item.carc || ""}`;
    const ccy = item.amount?.currency;
    const val = Number(item.amount?.amount ?? item.amount ?? 0);
    if (!acc[key]) acc[key] = { key, item, scopes: new Set(), total: 0, currency: ccy };
    acc[key].scopes.add(entry.scope);
    if (Number.isFinite(val)) acc[key].total += val;
    return acc;
  }, {}));
  const sorted = [...adjustments].sort((a, b) => (a.item?.group_code === "PR" ? 1 : 0) - (b.item?.group_code === "PR" ? 1 : 0));

  return <>
    <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Payment adjustments summary">
      <table>
        <thead><tr><th scope="col">What happened</th><th scope="col">Who absorbs it</th><th scope="col">Code</th><th scope="col">Applied to</th><th scope="col" className="era-number">Total</th></tr></thead>
        <tbody>{byCode.map(({ key, item, scopes, total, currency }) => {
          const [title, description] = codeDescriptions[item.carc] || [groupNames[item.group_code] || "Reported adjustment", ""];
          const code = [item.group_code, item.carc].filter(Boolean).join("-") || "Not reported";
          return <tr key={key}>
            <th scope="row"><strong>{title}</strong>{description && <small>{description}</small>}</th>
            <td>{whoPaysLabels[item.group_code] || groupNames[item.group_code] || "Adjustment"}</td>
            <td>{code}</td>
            <td>{scopes.size} {scopes.size === 1 ? "item" : "items"}</td>
            <td className={"era-number era-adjustment-" + (item.group_code || "").toLowerCase()}>{money(total, currency)}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {adjustments.length > byCode.length && (
      <details className="era-line-breakdown">
        <summary>Show line-by-line breakdown ({adjustments.length})</summary>
        {renderRows(sorted)}
      </details>
    )}
  </>;
}

function PayerRecord({ row, currency, serviceNames, providerName }) {
  const [copyStatus, setCopyStatus] = useState("");
  const evidence = row.evidence || {};
  const payment = row.payment;
  const amount = (value) => money(value?.amount ?? value, value?.currency || currency);
  const lines = evidence.service_lines || [];
  const remarks = (entries = []) => entries.map((entry) => (typeof entry === "string" ? entry : entry?.code)).filter(Boolean).join(", ") || "None";
  const reportedDates = (entries = []) => entries.map(({ qualifier, value }) => (dateQualifierNames[qualifier] || qualifier) + ": " + date(value)).join(" · ") || "Not reported";
  const lineAdjustments = (line, index) => (line.adjustments || []).map((item) => ({
    item, scope: "Service line " + (index + 1) + (line.service_identifier?.procedure_code ? " · " + line.service_identifier.procedure_code : ""),
  }));
  const adjustments = [
    ...(evidence.adjustments || []).map((item) => ({ item, scope: "Claim" })),
    ...lines.flatMap(lineAdjustments),
  ];
  const billed = evidence.payer_reported_submitted_charge;
  const eraCurrency = billed?.currency || currency;
  const digits = /^[A-Z]{3}$/.test(eraCurrency || "") ? new Intl.NumberFormat("en", { style: "currency", currency: eraCurrency }).resolvedOptions().maximumFractionDigits : 2;
  const summary = remittanceSummary(evidence, digits, row.active_for_payment);
  const total = adjustmentTotal(adjustments, eraCurrency, digits);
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
        <p>Payer reference: <strong>{formatPayerRef(evidence.payer_claim_control_number) || "Not reported"}</strong></p>
      </div>
      <span className={row.active_for_payment ? "claim-badge completed" : "claim-badge"}>{row.active_for_payment ? "Active for payment" : "Inactive"}</span>
    </header>
    <div className="era-metadata">
      <section className="era-card">
        <h3>Claim information</h3>
        <p className="era-note">Check the claim number, payer, and dates.</p>
        <Details fields={[
          ["Claim number", formatClaimId(evidence.provider_claim_identifier)],
          ["Payment status", claimStatusNames[statusCode] ? `${claimStatusNames[statusCode]} (${statusCode})` : statusCode || (row.active_for_payment ? "Paid · Active remittance" : humanize(row.review_status))],
          ["Claim / Insurance type", claimTypeNames[evidence.claim_filing_indicator_code] ? `${claimTypeNames[evidence.claim_filing_indicator_code]} (${evidence.claim_filing_indicator_code})` : evidence.claim_filing_indicator_code],
          ["Insurance company (Payer)", evidence.payer_identifier?.name?.replace(/\s*\[DEMO\s*\/\s*SYNTHETIC\]\s*$/i, "").trim() || evidence.payer_identifier?.identifier],
          ["Hospital / Provider", evidence.provider_identifier?.name || providerName || evidence.provider_identifier?.identifier],
          ["Service / Statement dates", reportedDates(evidence.dates)],
          ["Payer remarks", remarks(evidence.rarcs)],
        ]} />
      </section>
      <section className="era-card era-payment-summary" aria-label="Remittance payment summary">
        <dl className="era-payment-rows">
          {summary.rows.map(({ key, label, value, width }) => <div key={key} className={"era-payment-row era-payment-" + key}>
            <dt>{label}</dt><dd>{amount(value)}</dd>
            {width !== null && <dd className="era-payment-track" aria-hidden="true">
              <span className={"era-" + key} style={{ width: width + "%" }} />
            </dd>}
          </div>)}
        </dl>
        <div className="era-allowed-split">
          <h3>How the allowed amount splits</h3>
          {summary.split ? <>
            <div className="era-bar" aria-hidden="true">
              {summary.split.filter(({ width }) => width > 0).map(({ key, width }) =>
                <span key={key} className={"era-" + key} style={{ flex: width }} />)}
            </div>
            <ul className="era-legend">{summary.split.map(({ key, value, width }) => <li key={key}>
              <span className={"era-dot era-" + key} aria-hidden="true" />
              <span>{key === "paid" ? "Paid" : "Patient"} {amount(value)} · {width}%</span>
            </li>)}</ul>
          </> : <p className="era-note">A split is available when the active remittance’s paid and patient amounts add up to the allowed amount in the same currency.</p>}
        </div>
      </section>
    </div>
    <section className="era-card">
      <div className="claim-panel-heading"><h3>Service line payments</h3><span>{lines.length} {lines.length === 1 ? "line" : "lines"}</span></div>
      <p className="era-note">See what the payer paid for each service.</p>
      {lines.length ? <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Remittance service lines">
        <table><thead><tr><th scope="col">Line</th><th scope="col">Service code</th><th scope="col">Service name</th><th scope="col">Units</th>
          {["Billed", "Reduction", "Allowed", "Paid", "Patient"].map((label) => <th key={label} scope="col" className="era-number">{label}</th>)}</tr></thead>
          <tbody>{lines.map((line, index) => {
            const id = line.service_line_adjudication_id || index;
            const identifier = line.service_identifier;
            const lineBilled = Number(line.line_charge_amount?.amount ?? line.line_charge_amount);
            const lineAllowed = Number(line.payer_reported_allowed_amount?.amount ?? line.payer_reported_allowed_amount);
            const linePaid = Number(line.payer_paid_amount?.amount ?? line.payer_paid_amount);
            const lineReduction = Number.isFinite(lineBilled) && Number.isFinite(lineAllowed) ? lineBilled - lineAllowed : null;
            const linePatient = Number.isFinite(lineAllowed) && Number.isFinite(linePaid) ? lineAllowed - linePaid : null;
            const lineCcy = line.line_charge_amount?.currency || currency;
            return <tr key={id}>
              <th scope="row">{index + 1}</th><td>{identifier?.procedure_code || "Not reported"}</td>
              <td>{serviceNames.get(identifier?.procedure_code?.trim().toUpperCase()) || "Unavailable"}</td>
              <td>{line.service_units == null ? "Not reported" : String(line.service_units).replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1")}</td>
              <td className="era-number">{amount(line.line_charge_amount)}</td>
              <td className="era-number">{lineReduction === null ? "Unavailable" : money(lineReduction, lineCcy)}</td>
              <td className="era-number">{amount(line.payer_reported_allowed_amount)}</td>
              <td className="era-number">{amount(line.payer_paid_amount)}</td>
              <td className="era-number">{linePatient === null ? "Unavailable" : money(linePatient, lineCcy)}</td>
            </tr>;
          })}</tbody>
          <tfoot><tr>
            <th colSpan={4} scope="row">Total</th>
            <td className="era-number">{amount(evidence.payer_reported_submitted_charge)}</td>
            <td className="era-number">{(() => {
              const b = Number(evidence.payer_reported_submitted_charge?.amount ?? evidence.payer_reported_submitted_charge);
              const a = Number(evidence.payer_reported_allowed_amount?.amount ?? evidence.payer_reported_allowed_amount);
              return Number.isFinite(b) && Number.isFinite(a) ? money(b - a, currency) : "Unavailable";
            })()}</td>
            <td className="era-number">{amount(evidence.payer_reported_allowed_amount)}</td>
            <td className="era-number">{amount(evidence.payer_paid_amount)}</td>
            <td className="era-number">{amount(evidence.patient_responsibility_amount)}</td>
          </tr></tfoot>
        </table>
      </div> : <p className="era-note">No service line payments reported.</p>}
    </section>
    <section className="era-card">
      <div className="claim-panel-heading"><h3>Payment adjustments</h3><span>{(() => {
        const adjItems = adjustments.map(({ item }) => item);
        const coSum = adjItems.filter((i) => i.group_code !== "PR").reduce((s, i) => s + Number(i.amount?.amount ?? i.amount ?? 0), 0);
        const prSum = adjItems.filter((i) => i.group_code === "PR").reduce((s, i) => s + Number(i.amount?.amount ?? i.amount ?? 0), 0);
        return `${adjustments.length} reported · Reduction ${money(coSum, eraCurrency)} + Patient ${money(prSum, eraCurrency)} = Total ${total === null ? "unavailable" : money(minorDecimal(total, digits), eraCurrency)}`;
      })()}</span></div>
      <p className="era-note">See why the payer changed the billed amount.</p>
      <AdjustmentTable adjustments={adjustments} amount={amount} grouped />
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
  </article>;
}

function ClaimDocumentLibrary({ claim, request, onClose, onOpenPricing, onUploaded, onContractExtracted }) {
  const dialog = useRef(null);
  useEffect(() => {
    if (!dialog.current.open) dialog.current.showModal();
  }, []);
  return <dialog ref={dialog} className="document-drawer" style={{ width: "min(75rem, 100%)", maxWidth: "100%" }}
    aria-label="All claim documents" onClose={onClose}>
    <div className="document-drawer-body">
      <ClaimDocuments claim={claim} request={request} onOpenPricing={onOpenPricing} onUploaded={onUploaded}
        onContractExtracted={onContractExtracted} onClose={() => dialog.current.close()} />
    </div>
  </dialog>;
}

export default function ClaimWorkspace({ claim, providerName, csrfToken, onSessionExpired, stage, tab, onNavigate }) {
  const [showDocuments, setShowDocuments] = useState(false);
  const [uploadContext, setUploadContext] = useState(null);
  const [documentRevision, setDocumentRevision] = useState(0);
  const [documentNotice, setDocumentNotice] = useState("");
  const refreshDocuments = () => setDocumentRevision((revision) => revision + 1);
  const [detail, setDetail] = useState(null);
  const [payer, setPayer] = useState(null);
  const [error, setError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [recordId, setRecordId] = useState("");
  const [notice, setNotice] = useState("");
  const [analysis, setAnalysis] = useState(null);
  const [analysisError, setAnalysisError] = useState("");
  const [analysisAttempt, setAnalysisAttempt] = useState(0);
  const [analysisStep, setAnalysisStep] = useState(analysisStepCount);
  const [showAnalysisDetails, setShowAnalysisDetails] = useState(false);
  const id = formatClaimId(claim.external_claim_id || claim.source_claim_id);
  const org = claim.provider_organization_id;
  const claimPath = "/organizations/" + org + "/canonical-claims/" + claim.canonical_claim_id;

  useEffect(() => {
    if (analysisStep >= analysisStepCount) return;
    const timer = window.setTimeout(() => setAnalysisStep(analysisStep + 1), analysisStepDelay);
    return () => window.clearTimeout(timer);
  }, [analysisStep]);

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
      const message = Array.isArray(detail)
        ? detail.map(({ loc, msg }) => [loc?.slice(1).join(" "), msg].filter(Boolean).join(" — ")).join(". ")
        : typeof detail === "string" ? detail : detail?.message;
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
      verifyAnalysisClaim(saved, claim.canonical_claim_id);
      if (!controller.signal.aborted) setAnalysis(saved);
    }).catch((failure) => {
      if (!controller.signal.aborted) setAnalysisError(failure.message);
    });
    return () => controller.abort();
  }, [analysisAttempt, claim.analysis_id, claim.canonical_claim_id, claimPath, request]);

  useEffect(() => {
    const controller = new AbortController();
    request("/claims/" + claim.canonical_claim_id + "/workspace-detail", { signal: controller.signal })
      .then((data) => {
        const name = data.claim?.payer_name;
        if (!controller.signal.aborted) setPayer(name && name !== "Canonical Payer" ? name : "Unavailable");
      })
      .catch(() => {
        if (!controller.signal.aborted) setPayer("Unavailable");
      });
    return () => controller.abort();
  }, [request, claim.canonical_claim_id]);

  async function runAction(action, operation) {
    setBusy(action);
    setError("");
    setNotice("");
    try { await operation(); } catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  }

  function selectTab(next) {
    onNavigate("intake", next);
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
  const serviceNames = new Map();
  for (const line of lines) {
    const code = line.service_code?.trim().toUpperCase();
    const name = line.service_description?.trim() || line.product_or_service?.selected?.display?.trim();
    if (!code || !name) continue;
    if (!serviceNames.has(code)) serviceNames.set(code, name);
    else if (serviceNames.get(code) !== name) serviceNames.set(code, null);
  }
  const currency = source?.currency || claim.currency;
  const billed = money(source?.billed_amount ?? claim.billed_amount, currency);
  const adjudications = detail?.adjudications || [];
  const activeAdjudications = adjudications.filter((row) => row.active_for_payment);
  const activeRemittance = activeAdjudications.length === 1 ? activeAdjudications[0].evidence : null;
  const patientResponsibility = activeRemittance?.patient_responsibility_amount;
  const savedPatientAmounts = analysis?.patient_responsibility ?? [];
  const savedPatientResponsibility = savedPatientAmounts.length === 1 ? savedPatientAmounts[0].amount : null;
  const remittanceAmount = (value) => loading ? "Loading…" :
    detailError ? "Unavailable" : money(value?.amount, value?.currency);
  const savedReviewStatus = analysis?.review_status === undefined && analysis?.analysis_id === claim.analysis_id
    && claim.analysis_status === "PENDING_REVIEW" ? claim.analysis_status : analysis?.review_status;
  const effectiveAnalysisStatus = savedReviewStatus ?? analysis?.analysis_status ?? claim.analysis_status;
  const analysisCompleted = effectiveAnalysisStatus === "COMPLETED";
  const analysisPendingReview = effectiveAnalysisStatus === "PENDING_REVIEW";
  const revealingAnalysis = analysisStep < analysisStepCount;
  const runningAnalysis = busy === "analysis";
  const runAnalysisButton = <button className="primary-action" type="button" disabled={Boolean(busy) || revealingAnalysis} onClick={() => runAction("analysis", async () => {
    setShowAnalysisDetails(false);
    const result = await request(claimPath + "/analysis", { method: "POST" });
    verifyAnalysisClaim(result, claim.canonical_claim_id);
    setAnalysis(result);
    setAnalysisError("");
    setShowAnalysisDetails(result?.analysis_status === "COMPLETED");
    setAnalysisStep(result?.analysis_status === "COMPLETED" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? 0 : analysisStepCount);
  })}>{runningAnalysis ? "Running analysis..." : revealingAnalysis ? "Reviewing result..." : "Run claim analysis"}</button>;

  const loadingAnalysis = Boolean(claim.analysis_id && !analysis && !analysisError);
  const analysisStatus = runningAnalysis ? "Running analysis" : analysisCompleted ? "Completed"
    : analysisPendingReview ? "Not analyzed"
      : analysis?.analysis_status ? analysis.analysis_status.replaceAll("_", " ").toLowerCase()
        : loadingAnalysis ? "Loading saved analysis" : analysisError ? "Analysis unavailable"
          : loading ? "Checking remittance" : detailError ? "Remittance status unavailable"
            : ready ? "Ready for analysis" : "Awaiting remittance";
  const journey = [
    ["Intake validation", "Validated", "done"],
    ["Claim analysis", `A02 · ${analysisStatus}`, analysisCompleted ? "done" : "current"],
    ["Contract benchmark", "A11 · Review in Stage 2", analysisCompleted ? "current" : ""],
    ["Underpayment detection", analysisCompleted ? "A03 · Review in Stage 2" : "A03 · Awaiting analysis", ""],
  ];

  return <>
    <div className="claim-title"><h1 id="workspace-title" tabIndex={-1}>Claim {id}</h1><CopyValue key={id} label="claim ID" value={id} /><span className="claim-badge completed" title="Passed Pre-IDR intake checks and is available for review.">Intake validated</span></div>
    <button className="text-action" type="button" onClick={() => setShowDocuments(true)}>View all claim documents</button>
    {documentNotice && <p role="status">{documentNotice}</p>}
    <nav className="workflow-stages" aria-label="Claim workflow stages">
      {stages.map((item) => (
        <button key={item.id} type="button" className="workflow-stage-btn" aria-current={stage === item.id ? "step" : undefined}
          onClick={() => { if (stage !== item.id) onNavigate(item.id); }}>
          {item.label}
        </button>
      ))}
    </nav>
    {stage === "intake" && <>
      <nav className="claim-tabs" aria-label="Claim workspace">
        {tabs.map((name) => <button key={name} type="button" aria-pressed={tab === name} onClick={() => selectTab(name)}>{name}</button>)}
      </nav>
      {tab !== "Remittance" && <section className="claim-summary" aria-labelledby="claim-summary-title">
        <h2 id="claim-summary-title">Claim details</h2>
        <Details className="claim-kpis" fields={[
          ["Total billed", billed],
          ["Encounter date", date(source?.date_of_service ?? claim.date_of_service)],
          ["Provider organization", providerName || "Unavailable"],
          ["Payer organization", payer ?? "Loading…"],
        ]} />
      </section>}
      {detailError && <p className="error" role="alert">{detailError} <button type="button" onClick={() => load()}>Retry</button></p>}
      {tab !== "Remittance" && error && <p className="error" role="alert">{error}</p>}

      {tab === "Overview" && <div className="claim-overview-stack">
        {(analysisPendingReview || (!loadingAnalysis && !analysisError)) && !analysisCompleted &&
          !runningAnalysis && !revealingAnalysis && !loading && !detailError &&
          <section className="queue-panel claim-panel claim-panel-heading" aria-label="Next action">
            <div>
              <h2>Next action</h2>
              <span>{ready ? "The payer record is linked and ready for analysis." : "Link a reviewed payer record to start claim analysis."}</span>
            </div>
            {ready ? runAnalysisButton :
              <button className="primary-action" type="button" onClick={() => selectTab("Remittance")}>Link remittance</button>}
          </section>}
        {(runningAnalysis || analysis || claim.analysis_id || analysisError) && <section className="queue-panel claim-panel" aria-label="Claim analysis">
          <div className="claim-panel-heading">
            <div className="claim-panel-title-group">
              <h2>Claim analysis (A02)</h2>
              {runningAnalysis && <span className="analysis-step-status"><span className="analysis-spinner" aria-hidden="true" />Running</span>}
              {!runningAnalysis && analysisPendingReview && <span className="claim-badge pending_review">Not analyzed</span>}
              {!runningAnalysis && !revealingAnalysis && analysisCompleted && <span className="claim-badge completed">Completed</span>}
            </div>
            {analysisCompleted && ready && !loading && !detailError && runAnalysisButton}
          </div>
          {runningAnalysis ? <p className="analysis-running" role="status"><span className="analysis-spinner" aria-hidden="true" /> A02 is running. Waiting for the backend result…</p> :
            analysisPendingReview ? <p>Run claim analysis to save a new result.</p> :
              analysis ? <>
                {showAnalysisDetails && <AnalysisWorkflow analysis={analysis} claimLabel={id} currency={currency} patientResponsibility={savedPatientResponsibility}
                  step={analysisStep} onFinish={() => setAnalysisStep(analysisStepCount)} />}
                {showAnalysisDetails && !revealingAnalysis && (() => {
                  const fin = analysis.financial;
                  const ccy = fin?.currency ?? currency;
                  const billedNum = Number(fin?.billed_amount_effective);
                  const allowedNum = Number(fin?.allowed_amount_effective);
                  const paidNum = Number(fin?.paid_amount_effective);
                  const reduction = fin?.billed_amount_effective != null && fin?.allowed_amount_effective != null && Number.isFinite(billedNum) && Number.isFinite(allowedNum) ? money(billedNum - allowedNum, ccy) : "Unavailable";
                  const paidShare = Number.isFinite(paidNum) && Number.isFinite(allowedNum) && allowedNum > 0
                    ? `${Math.round((paidNum / allowedNum) * 100)}% of allowed`
                    : "Remittance payment";
                  const paidText = money(fin?.paid_amount_effective, ccy);
                  const allowedText = money(fin?.allowed_amount_effective, ccy);
                  const patientText = money(savedPatientResponsibility?.amount, savedPatientResponsibility?.currency);
                  const checksOk = analysis.consistency?.status === "PERFECT_MATCH" && analysis.remittance?.status === "BALANCED";
                  return <div className="analysis-result">
                    <div className="analysis-result-header">
                      <h3 className="analysis-result-title">Analysis result</h3>
                      <span className="analysis-version-pill">{humanize(analysis.analysis_status)} · v{analysis.analysis_version}</span>
                    </div>
                    <ul className="analysis-checklist">
                      <li>
                        <span className="analysis-check-icon is-ok" aria-hidden="true">✓</span>
                        <span>Payer paid <strong>{paidText}</strong> ({paidShare}) out of <strong>{allowedText}</strong> allowed</span>
                      </li>
                      <li>
                        <span className="analysis-check-icon is-ok" aria-hidden="true">✓</span>
                        <span>Patient share is <strong>{patientText}</strong> and the billed-to-allowed difference is <strong>{reduction}</strong></span>
                      </li>
                      <li>
                        <span className={`analysis-check-icon ${checksOk ? "is-ok" : "is-warn"}`} aria-hidden="true">{checksOk ? "✓" : "!"}</span>
                        <span>Claim checks: <strong>{humanize(analysis.consistency?.status)}</strong> &amp; <strong>{humanize(analysis.remittance?.status)}</strong></span>
                      </li>
                    </ul>
                  </div>;
                })()}
              </> : analysisError ? <p role="alert">{analysisError} <button type="button" onClick={() => {
                setAnalysisError("");
                setAnalysisAttempt((value) => value + 1);
              }}>Retry loading analysis</button></p> : <p role="status">Loading saved analysis...</p>}
        </section>}
        <details className="queue-panel claim-panel billed-lines">
          <summary>Billed service lines{!loading && !detailError && " · " + lines.length + (lines.length === 1 ? " line" : " lines")}</summary>
          {loading ? <p role="status">Loading service lines...</p> : lines.length > 0 ? <div className="queue-table" tabIndex={0} role="region" aria-label="Service lines">
            <table><thead><tr>{["Line", "Service", "Service code", "Modifiers", "Service date", "Units", "Billed amount"].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
              <tbody>{lines.map((line) => <tr key={line.source_path || line.line_number}>
                <th scope="row">{line.line_number}</th><td>{line.service_description || "Unavailable"}</td><td>{line.service_code || "Unavailable"}</td>
                <td>{line.modifier_concepts?.map((modifier) => modifier.selected?.code).filter(Boolean).join(", ") || "—"}</td>
                <td>{line.service_date ? date(line.service_date) : line.service_period ? [line.service_period.start, line.service_period.end].filter(Boolean).map(date).join(" to ") : "Unavailable"}</td>
                <td>{line.units ?? "Unavailable"}</td><td>{money(line.source_net_amount, line.currency || currency)}</td>
              </tr>)}</tbody>
              <tfoot><tr><th colSpan={6} scope="row">Total billed</th><td>{billed}</td></tr></tfoot>
            </table>
          </div> : !detailError && <p>No service lines are available for this claim.</p>}
        </details>
      </div>}

      {tab === "Remittance" && <>
        <section className="claim-summary" aria-labelledby="remittance-summary-title">
          <h2 id="remittance-summary-title">Remittance amounts</h2>
          <Details className="claim-kpis" fields={[
            ["Billed Amount", remittanceAmount(activeRemittance?.payer_reported_submitted_charge)],
            ["Allowed Amount", remittanceAmount(activeRemittance?.payer_reported_allowed_amount)],
            ["Payer Paid", remittanceAmount(activeRemittance?.payer_paid_amount)],
            ["Patient Responsibility", remittanceAmount(patientResponsibility)],
          ]} />
        </section>
        <div className={ready ? "claim-overview remittance-layout remittance-linked" : "claim-overview remittance-layout"}>
          {(!ready || loading || detailError) && <section className="queue-panel claim-panel">
            <h2>Linked remittance</h2>
            {loading ? <p role="status">Loading remittance...</p> : detailError ? <p>Remittance details could not be loaded.</p> :
              <div className="claim-remittance-summary">
                <RemittanceIcon />
                <h3>{ready ? "Accepted remittance linked" : "No accepted remittance linked"}</h3>
                <p>{ready ? "Accepted remittance is available for claim analysis." : "Link a reviewed payer remittance to continue to claim analysis."}</p>
              </div>}
            <Details fields={[["Claim ID", id], ["Payer ID", claim.payer_organization_id],
            ["Encounter date", date(source?.date_of_service ?? claim.date_of_service)]]} />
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
              .map((row) => <PayerRecord key={row.adjudication_id} row={row} currency={currency} serviceNames={serviceNames} providerName={providerName} />)}
          </section>}
        </div>
      </>}
    </>}
    {stage === "variance" && <ClaimVariance claim={claim} analysis={analysis} activeRemittance={activeRemittance} payerName={payer} claimLines={lines}
      providerName={providerName} serviceDate={date(source?.date_of_service ?? claim.date_of_service)} request={request}
      tab={tab} onSelectTab={(next) => onNavigate("variance", next)}
      onGoToStage1={() => selectTab("Overview")} onOpenDocuments={() => setShowDocuments(true)}
      onUploadDocument={setUploadContext} documentRevision={documentRevision} />}
    <ClaimPathway key={claim.canonical_claim_id} claim={claim} organizationId={org} active={stage === "pathway"} claimLines={lines} initialTab={tab}
      analysisId={analysis?.analysis_id || claim.analysis_id}
      payer={payer} provider={providerName} serviceDate={date(source?.date_of_service ?? claim.date_of_service)}
      request={request} onUploadDocument={setUploadContext} documentRevision={documentRevision} />
    {stage === "financials" && <ClaimFinancialsStrategy key={claim.canonical_claim_id} claim={claim} analysis={analysis} organizationId={org} payer={payer} request={request} />}
    {stage === "idr" && <ClaimIdrPreparation key={claim.canonical_claim_id} claim={claim} organizationId={org} request={request}
      onUploadDocument={setUploadContext} documentRevision={documentRevision} />}
    {showDocuments && <ClaimDocumentLibrary claim={claim} request={request} onClose={() => setShowDocuments(false)}
      onOpenPricing={() => { setShowDocuments(false); onNavigate("variance"); }} onUploaded={refreshDocuments}
      onContractExtracted={refreshDocuments} />}
    {uploadContext && <ClaimDocuments claim={claim} request={request} uploadContext={uploadContext}
      onUploadClose={() => setUploadContext(null)} onContractExtracted={refreshDocuments} onUploaded={(document) => {
        uploadContext.onUploaded?.(document);
        refreshDocuments();
        setDocumentNotice(document.is_duplicate ? "This file is already linked to the claim." : `${document.document_name || "Document"} uploaded and linked to the claim.`);
      }} />}
  </>;
}
