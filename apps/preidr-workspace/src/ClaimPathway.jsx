import React, { useEffect, useId, useState } from "react";
import ClaimEvidenceReadiness from "./ClaimEvidenceReadiness.jsx";
import ReceiptEvidenceForm from "./ReceiptEvidenceForm.jsx";
import "./eligibility.css";

const tabs = ["Eligibility", "Deadlines", "Evidence Readiness"];
const coverage = {
  COMMERCIAL_SELF_INSURED: "Commercial self-insured", COMMERCIAL_FULLY_INSURED: "Commercial fully insured",
  FEDERAL_EMPLOYEE: "Federal employee", MEDICARE: "Medicare", MEDICAID: "Medicaid",
  TRICARE_VA: "TRICARE or VA", WORKERS_COMP: "Workers’ compensation", UNINSURED: "Uninsured",
};
const network = { IN_NETWORK: "In network", OUT_OF_NETWORK: "Out of network" };
const facilityPlaces = new Set(["19", "21", "22", "24"]);
const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";

function Options({ values }) {
  return <><option value="">Select verified value</option>{Object.entries(values).map(([value, text]) =>
    <option key={value} value={value}>{text}</option>)}</>;
}

function Findings({ title, items, limit = items?.length }) {
  if (!items?.length) return null;
  return <div>
    <h4>{title}</h4>
    <ul>{items.slice(0, limit).map((item, index) => <li key={index}>{item}</li>)}</ul>
    {items.length > limit && <details><summary>Show {items.length - limit} more</summary>
      <ul>{items.slice(limit).map((item, index) => <li key={index}>{item}</li>)}</ul>
    </details>}
  </div>;
}

function missingEligibilityFacts(result) {
  return [...new Set([...(result?.missing_evidence_required || []), ...(result?.unresolved_facts || [])])];
}

function isFederalPathway(result) {
  return result?.status === "ELIGIBLE" && result.statutory_regime === "FEDERAL_NSA" && !missingEligibilityFacts(result).length;
}

function outcomeLabel(result, loading, loadFailed) {
  if (loading) return "Loading assessment…";
  if (loadFailed) return "Assessment unavailable";
  if (!result) return "Assessment pending";
  if (["UNRESOLVED", "INSUFFICIENT_DATA"].includes(result.status) ||
      (result.status === "ELIGIBLE" && missingEligibilityFacts(result).length)) return "More facts needed";
  if (isFederalPathway(result)) return "Federal IDR pathway";
  if (result.statutory_regime === "STATE_SPECIFIED_PROCESS") return "State process identified";
  return label(result.status);
}

function paymentLabel(context) {
  if (!context) return "Loading…";
  if (context.error) return "Unavailable";
  const assessment = context.assessment;
  if (!assessment) return "Not assessed";
  const value = assessment.total_potential_underpayment;
  if (value == null) {
    return assessment.assessment_status === "COMPLETED" && assessment.finding_counts?.POTENTIAL_UNDERPAYMENT === 0
      ? "None detected" : "Unavailable";
  }
  return /^[A-Z]{3}$/.test(assessment.currency || "")
    ? new Intl.NumberFormat("en-US", { style: "currency", currency: assessment.currency }).format(value)
    : String(value);
}

function Eligibility({ result, payment, payer, serviceDate, loading, loadFailed, running, claimLines, onAssess, onOpenEvidence, onOpenDeadlines, documents, onUploadDocument }) {
  const missing = missingEligibilityFacts(result);
  const federal = !loading && !loadFailed && isFederalPathway(result);

  return <section className="eligibility-layout" aria-label="Federal IDR eligibility">
    <header className="eligibility-heading">
      <h2>Federal IDR Eligibility</h2><p>Review which dispute pathway may apply to this claim.</p>
    </header>
    <div className="eligibility-columns">
      <ReviewClaimFacts key={result?.determination_id || "new"}
        result={result} claimLines={claimLines} payer={payer} serviceDate={serviceDate}
        disabled={running || loading || loadFailed} running={running} onAssess={onAssess}
        documents={documents} onUploadDocument={onUploadDocument} />
      <section className="queue-panel eligibility-outcome" aria-label="Eligibility outcome">
        <h3>Eligibility outcome</h3>
        <div className="eligibility-status" role="status">
        <strong>{outcomeLabel(result, loading, loadFailed)}</strong>
        {result?.state_specified_process_name && !loadFailed && <p>{result.state_specified_process_name}</p>}
        {!result && !loading && !loadFailed && <p>Confirm the required facts and select Check eligibility to run A05.</p>}
        </div>

    {result && !loadFailed && <div className="eligibility-findings">
      <div className="eligibility-findings-grid">
        <Findings title="Reasons" items={[...result.eligibility_rationale, ...result.exclusion_reasons]} limit={3} />
        <Findings title="Still needs verification" items={missing} limit={3} />
      </div>
      <details>
        <summary>Assessment details</summary>
        <p>Rules {result.rule_version} · {new Date(result.executed_at).toLocaleString()}</p>
        {result.evaluated_facts?.source_reference && <p>Reviewed source: {result.evaluated_facts.source_reference}</p>}
      </details>
    </div>}
        <div className="eligibility-next">
          <h4>Next actions</h4>
          <button type="button" onClick={onOpenDeadlines}>
            <strong>Open Deadlines</strong>
            <small>{federal ? "Review receipt evidence and calculate deadlines." : "Review deadline requirements and receipt evidence."}</small>
          </button>
          <button type="button" onClick={onOpenEvidence}>
            <strong>Open Evidence Readiness</strong>
            <small>See required evidence and remaining gaps.</small>
          </button>
        </div>
        <details className="eligibility-payment">
          <summary>Payment context</summary>
          <p>Potential underpayment (A03) · {paymentLabel(payment)}</p>
          {payment?.assessment && <p>Payment variance assessment v{payment.assessment.assessment_version}</p>}
        </details>
      </section>
    </div>
  </section>;
}

function ReviewClaimFacts({ result, claimLines, payer, serviceDate, disabled, running, onAssess, documents, onUploadDocument }) {
  const [draft, setDraft] = useState({});
  const [editing, setEditing] = useState(false);
  const [sourceType, setSourceType] = useState("");
  const sourceName = useId();
  const reviewed = result?.evaluated_facts?.source_reference ? result.evaluated_facts : {};
  const items = documents?.items ?? [];
  const useDocument = sourceType ? sourceType === "document"
    : Boolean(reviewed.source_document_id || (!reviewed.source_reference && items.length));
  const savedDocument = items.find((item) => item.document_id === reviewed.source_document_id
    && item.content_sha256 === reviewed.source_document_sha256);
  const documentId = draft.source_document_id ?? savedDocument?.document_id ?? "";
  const selectedDocument = items.find((item) => item.document_id === documentId);
  const reference = draft.source_reference ?? (reviewed.source_document_id ? "" : reviewed.source_reference) ?? "";
  const knownPlaces = [...new Set(claimLines.map((line) => line.place_of_service).filter((value) => /^\d{2}$/.test(value)))];
  const savedPlace = knownPlaces.length === 1 ? knownPlaces[0] : "";
  const priorConsent = typeof reviewed.notice_and_consent_given === "boolean"
    ? (reviewed.notice_and_consent_given ? "yes" : "no") : "";
  const valueFor = (name) => draft[name] ?? (name === "notice_and_consent_given" ? priorConsent : reviewed[name]) ?? "";
  const place = savedPlace || valueFor("place_of_service");
  const plan = valueFor("coverage_type");
  const usesFacility = facilityPlaces.has(place);
  const needsConsent = usesFacility && valueFor("network_status") === "OUT_OF_NETWORK"
    && valueFor("facility_network_status") === "IN_NETWORK";
  const needsSpecialty = needsConsent && valueFor("notice_and_consent_given") === "yes";
  const fields = [
    { name: "coverage_type", title: "Coverage type", options: coverage },
    { name: "network_status", title: "Provider network status", options: network },
    { name: "place_of_service", title: "Place of service", fixed: savedPlace, input: { inputMode: "numeric", pattern: "[0-9]{2}", maxLength: 2 } },
    ...(plan === "COMMERCIAL_FULLY_INSURED" ? [{ name: "state_of_service", title: "State of service", input: { pattern: "[A-Za-z]{2}", maxLength: 2 } }] : []),
    ...(usesFacility ? [{ name: "facility_network_status", title: "Facility network status", options: network }] : []),
    ...(needsConsent ? [{ name: "notice_and_consent_given", title: "Was notice and consent signed?", options: { yes: "Yes", no: "No" } }] : []),
    ...(needsSpecialty ? [{ name: "provider_specialty", title: "Provider specialty", input: { maxLength: 100 } }] : []),
  ].map((field) => {
    const value = field.fixed || valueFor(field.name);
    const hasPriorValue = field.name === "notice_and_consent_given" ? Boolean(priorConsent)
      : Boolean(field.options ? field.options[reviewed[field.name]] : reviewed[field.name]);
    return { ...field, value, onFile: Boolean(field.fixed || hasPriorValue) };
  });
  const known = fields.filter(({ onFile, fixed }) => fixed || (onFile && !editing));
  const required = fields.filter(({ onFile, fixed }) => !fixed && (!onFile || editing));
  const serviceCodes = [...new Set(claimLines.map((line) => line.service_code).filter(Boolean))];
  const blocked = disabled || knownPlaces.length > 1;

  return <form className="queue-panel claim-action-form eligibility-form" onSubmit={(event) => {
    event.preventDefault();
    if (blocked || (useDocument ? !selectedDocument : !reference.trim())) return;
    const values = Object.fromEntries(fields.map(({ name, value }) => [name, value.trim()]));
    onAssess({
      ...values,
      source_document_id: useDocument ? documentId : null,
      source_document_sha256: useDocument ? selectedDocument.content_sha256 : null,
      source_reference: useDocument ? null : reference.trim(),
      state_of_service: values.state_of_service?.toUpperCase() || null,
      provider_specialty: values.provider_specialty || null,
      notice_and_consent_given: needsConsent ? values.notice_and_consent_given === "yes" : null,
    });
  }}>
    <header className="eligibility-review-heading">
      <h3>Review claim facts</h3>
      {!editing && known.some(({ fixed }) => !fixed) && <button className="text-action" type="button" disabled={disabled} onClick={() => setEditing(true)}>Edit reviewed facts</button>}
    </header>
    {knownPlaces.length > 1 && <p role="status">The saved service lines have different places of service. Review which service is in scope before running the check.</p>}
    <section className="eligibility-saved">
    <h4>Saved claim facts</h4>
    <dl className="eligibility-known-facts">
      <div><dt>Payer</dt><dd>{payer || "Unavailable"}{payer && <small>Saved claim</small>}</dd></div>
      <div><dt>Service date</dt><dd>{serviceDate || "Unavailable"}{serviceDate && serviceDate !== "Unavailable" && <small>Saved claim</small>}</dd></div>
      {serviceCodes.length > 0 && <div><dt>Procedure codes</dt><dd>{serviceCodes.join(", ")}<small>Saved claim</small></dd></div>}
      {known.map(({ name, title, value, options, fixed }) => <div key={name}>
        <dt>{title}</dt><dd>{options?.[value] || value}<small>{fixed ? "Saved claim" : "Previously reviewed"}</small></dd>
      </div>)}
    </dl>
    </section>
    <section className="eligibility-review">
      {required.length > 0 && <h4>{editing ? "Review and update" : "More facts needed"}</h4>}
      <div className="eligibility-inputs">
      {required.length > 0 && <fieldset className="eligibility-fields" disabled={blocked}>
        {required.map(({ name, title, value, options, input }) => {
          const update = (event) => setDraft((previous) => ({ ...previous, [name]: event.target.value }));
          return <label key={name}>{title} {options
            ? <select value={value} onChange={update} required aria-label={title}><Options values={options} /></select>
            : <input {...input} value={value} onChange={update} required />}</label>;
        })}
      </fieldset>}
    <fieldset className="eligibility-fields eligibility-source" disabled={blocked}>
      <legend>Evidence source</legend>
      <label className="eligibility-source-option"><input type="radio" name={sourceName} checked={useDocument} onChange={() => setSourceType("document")} /> Linked document</label>
      {useDocument ? <label>Claim document
        <select required value={documentId} onChange={(event) => setDraft((previous) => ({ ...previous, source_document_id: event.target.value }))}>
          <option value="">Select a document</option>
          {items.map((item) => <option key={item.document_id} value={item.document_id}>{item.document_name}</option>)}
        </select>
      </label> : null}
      {!documents && <p role="status">Loading claim documents…</p>}
      {documents?.error && <p role="status">Claim documents could not be loaded.</p>}
      {documents?.items && !items.length && <p>Upload plan or network verification, or enter an external record reference.</p>}
      {useDocument && reviewed.source_document_id && documents?.items && !savedDocument && <p>Select a current document to confirm the source again.</p>}
      <button type="button" className="primary-action evidence-upload-action" onClick={() => onUploadDocument({
        title: "Upload plan or network verification", category: "ADDITIONAL_SUPPORTING_EVIDENCE",
        description: "Choose a plan record or payer verification that supports the facts you are confirming, such as the plan’s funding type or the provider’s network status on the service date.",
        onUploaded: (document) => {
          setSourceType("document");
          setDraft((previous) => ({ ...previous, source_document_id: document.document_id }));
        },
      })}>Upload plan or network verification</button>
      <label className="eligibility-source-option"><input type="radio" name={sourceName} checked={!useDocument} onChange={() => setSourceType("external")} /> External record</label>
      {!useDocument && <label>External record reference
        <input required maxLength={256} value={reference} placeholder="Plan record or verification ID"
          onChange={(event) => setDraft((previous) => ({ ...previous, source_reference: event.target.value }))} />
      </label>}
    </fieldset>
    </div>
    </section>
    <footer className="eligibility-actions">
    {(editing || sourceType || Object.keys(draft).length > 0) && <button type="button" className="text-action" disabled={disabled} onClick={() => {
      setDraft({});
      setEditing(false);
      setSourceType("");
    }}>Cancel</button>}
    <button type="submit" className="primary-action" disabled={blocked || (useDocument ? !selectedDocument : !reference.trim())}>
      {running ? "Checking eligibility…" : result ? "Recheck eligibility" : "Check eligibility"}
    </button>
    </footer>
  </form>;
}

function Deadlines({ eligibility, evidence, result, loading, running, claimId, disputeId, request, onRun, onReceiptRecorded, onUploadDocument, onOpenEligibility, documentRevision }) {
  const [recordingReceipt, setRecordingReceipt] = useState(false);
  const receipt = evidence?.facts?.remittance_date;
  const federal = isFederalPathway(eligibility);
  const next = result?.next_deadline_date && result.milestones.find((milestone) =>
    milestone.milestone_name === result.next_deadline_name && milestone.due_date === result.next_deadline_date);
  const dueDate = result?.next_deadline_date;
  const headline = running ? "Calculating…" : loading ? "Loading…"
    : !evidence ? "Deadline evidence unavailable"
    : !receipt ? "Waiting for reviewed receipt date"
    : !federal ? "Federal pathway needed"
    : dueDate ? dueDate : result ? "No next deadline calculated" : "Ready to calculate";

  return <section className="eligibility-layout" aria-label="Deadline intelligence" aria-busy={loading || running}>
    <header className="queue-panel payment-header">
      <div><h2>Deadlines</h2><p>Track due dates and the reviewed events that triggered them.</p></div>
      <button type="button" className="primary-action" disabled={!receipt || !federal || loading || running} onClick={() => onRun(receipt)}>
        {running ? "Calculating…" : result ? "Recalculate deadlines" : "Calculate deadlines"}
      </button>
    </header>
    <div className="payment-overview">
      <section className="queue-panel payment-outcome deadline-outcome" aria-label="Next deadline">
        <div className={`deadline-clock${running ? " is-calculating" : ""}`} aria-hidden="true">
          <span className="deadline-clock-hour" /><span className="deadline-clock-minute" />
        </div>
        <div>
          <h3>Next deadline</h3>
          <strong className="payment-value" aria-live="polite">{headline}</strong>
          {!loading && !running && receipt && federal && dueDate && <>
            <p>{result.next_deadline_name}{next?.is_projected ? " · Projected" : result.overall_urgency ? ` · ${label(result.overall_urgency)}` : ""}</p>
            <p className="payment-version">Assessed as of {result.as_of_date}</p>
          </>}
          {!loading && !running && !federal && <p>
            A federal pathway must also be confirmed. <button type="button" className="text-action" onClick={onOpenEligibility}>Open Eligibility</button>
          </p>}
        </div>
      </section>
      <section className="queue-panel payment-remittance" aria-label="Reviewed triggering evidence">
        <h3>Reviewed triggering evidence</h3>
        {receipt ? <dl className="payment-amounts">
          <div><dt>Payment or denial received</dt><dd>{receipt.event_date}</dd></div>
          <div><dt>Source</dt><dd>{receipt.source_reference} · Document v{receipt.document_version}</dd></div>
        </dl> : !loading && evidence && !recordingReceipt && <>
          <p>A06 needs a reviewed record of when the provider received the payment or denial.</p>
          <button type="button" className="text-action" onClick={() => setRecordingReceipt(true)}>Record receipt date</button>
        </>}
        {!receipt && recordingReceipt && <ReceiptEvidenceForm claimId={claimId} disputeId={disputeId}
          request={request} onUploadDocument={onUploadDocument} documentRevision={documentRevision} onRecorded={() => {
            setRecordingReceipt(false);
            onReceiptRecorded();
          }} />}
      </section>
    </div>
    {result && <section className="queue-panel payment-result" aria-label="Saved deadline timeline">
      <div className="claim-panel-heading">
        <h3>Deadline timeline</h3>
        <span className="claim-badge">{label(result.assessment_status)}</span>
      </div>
      <p>Assessment as of {result.as_of_date}{result.regulatory_rule_version && ` · ${result.regulatory_rule_version}`}</p>
      {result.unresolved_reason && <p>{result.unresolved_reason}</p>}
      {result.milestones.length > 0 && <div className="queue-table" tabIndex={0} role="region" aria-label="Deadline milestones">
        <table><thead><tr><th scope="col">Milestone</th><th scope="col">Trigger date</th><th scope="col">Due date</th><th scope="col">Status</th></tr></thead>
          <tbody>{result.milestones.map((item) => <tr key={item.stage}>
            <th scope="row">{item.milestone_name}<details className="deadline-calculation">
              <summary>Calculation details</summary>
              {item.description && <p>{item.description}</p>}
              <p>{item.trigger_event} · {item.statutory_duration} {label(item.calculation_basis).toLowerCase()}</p>
              {item.trigger_evidence && <p>Source: {item.trigger_evidence.source_reference}</p>}
              {item.statutory_citation && <p>{item.statutory_citation}</p>}
            </details></th><td>{item.trigger_date}</td><td>{item.due_date}</td>
            <td>{item.is_projected ? "Projected" : label(item.urgency)}</td>
          </tr>)}</tbody>
        </table>
      </div>}
      <Findings title="Next actions" items={result.recommended_actions} />
    </section>}
  </section>;
}

export default function ClaimPathway({ claim, organizationId, active, analysisId, claimLines, payer, serviceDate, request, onUploadDocument, documentRevision }) {
  const [tab, setTab] = useState(tabs[0]);
  const [eligibility, setEligibility] = useState(null);
  const [eligibilityLoadFailed, setEligibilityLoadFailed] = useState(false);
  const [payment, setPayment] = useState(null);
  const [deadline, setDeadline] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [documents, setDocuments] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const id = claim.canonical_claim_id;
  const eligibilityPath = `/federal-idr/canonical-claims/${id}`;
  const deadlinePath = `/deadline-intelligence/claims/${id}`;
  const disputeId = claim.dispute_id;

  useEffect(() => {
    if (!active || tab !== tabs[0]) return;
    const controller = new AbortController();
    const { signal } = controller;
    setDocuments(null);
    request("/documents/claim/" + id, { signal }).then(({ documents: items }) => {
      if (!signal.aborted) setDocuments({ items: items.filter((item) => item.content_sha256) });
    }).catch(() => {
      if (!signal.aborted) setDocuments({ error: true });
    });
    return () => controller.abort();
  }, [active, tab, id, request, refresh, documentRevision]);

  useEffect(() => {
    if (!active || tab === tabs[2]) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    if (tab === tabs[1]) setEvidence(null);
    setEligibilityLoadFailed(false);
    setError("");
    async function load() {
      try {
        const saved = await request(eligibilityPath + "/latest", { signal });
        if (signal.aborted) return;
        setEligibility(saved?.result || null);
        if (tab === tabs[1]) {
          const query = disputeId ? "?dispute_id=" + encodeURIComponent(disputeId) : "";
          const [reviewed, history] = await Promise.all([
            request(deadlinePath + "/evidence" + query, { signal }),
            request(deadlinePath + "/assessments?limit=1", { signal }),
          ]);
          if (!signal.aborted) {
            setEvidence(reviewed);
            setDeadline(history[0]?.result || null);
          }
        }
      } catch (failure) {
        if (!signal.aborted) {
          if (tab === tabs[0]) setEligibilityLoadFailed(true);
          setError(failure.message);
        }
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }
    load();
    return () => controller.abort();
  }, [active, tab, request, eligibilityPath, deadlinePath, disputeId, refresh]);

  useEffect(() => {
    if (!active || tab !== tabs[0] || !analysisId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setPayment(null);
    request(`/canonical-analysis/${analysisId}/underpayment/history`, { signal })
      .then(({ items }) => {
        if (!signal.aborted) setPayment({ analysisId, assessment: items.find((item) => item.is_latest) || items[0] });
      })
      .catch(() => {
        if (!signal.aborted) setPayment({ analysisId, error: true });
      });
    return () => controller.abort();
  }, [active, tab, analysisId, request, refresh]);

  async function run(operation) {
    setBusy(true);
    setError("");
    try { await operation(); }
    catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  }

  function selectTab(next) {
    setError("");
    setTab(next);
  }

  return <div hidden={!active}>
    <nav className="claim-tabs" aria-label="Pathway and evidence">
      {tabs.map((name) => <button key={name} type="button" aria-pressed={name === tab} disabled={busy} onClick={() => selectTab(name)}>{name}</button>)}
    </nav>
    {tab !== tabs[2] && loading && <p role="status">Loading saved results…</p>}
    {error && <p className="error" role="alert">{error} <button type="button" onClick={() => setRefresh((value) => value + 1)}>Reload saved results</button></p>}
    <div hidden={tab !== tabs[0]}><Eligibility result={eligibility} claimLines={claimLines} loading={loading} running={busy}
      payer={payer} serviceDate={serviceDate} loadFailed={eligibilityLoadFailed} documents={documents} onUploadDocument={onUploadDocument}
      payment={analysisId ? (payment?.analysisId === analysisId ? payment : null) : {}}
      onOpenDeadlines={() => selectTab(tabs[1])} onOpenEvidence={() => selectTab(tabs[2])} onAssess={(facts) => run(async () => {
        const saved = await request(eligibilityPath, { method: "POST", body: facts });
        setEligibilityLoadFailed(false);
        setEligibility(saved.result);
      })} /></div>
    {tab === tabs[1] && <Deadlines result={deadline} eligibility={eligibility} evidence={evidence} loading={loading} running={busy}
      claimId={id} disputeId={disputeId} request={request} onReceiptRecorded={() => setRefresh((value) => value + 1)}
      onUploadDocument={onUploadDocument} documentRevision={documentRevision} onOpenEligibility={() => selectTab(tabs[0])} onRun={(receipt) => run(async () => {
        const saved = await request("/deadline-intelligence/assessments?require_reviewed_receipt=true", {
          method: "POST",
          body: {
            claim_id: id, organization_id: organizationId, dispute_id: disputeId || null,
            remittance_date: receipt.event_date, receipt_evidence_ref: receipt.event_id,
            statutory_regime: eligibility.statutory_regime, state_of_service: eligibility.evaluated_facts?.state_of_service,
          },
        });
        setDeadline(saved.result);
      })} />}
    <div hidden={tab !== tabs[2]}><ClaimEvidenceReadiness claim={claim} payer={payer} serviceDate={serviceDate}
      request={request} onUploadDocument={onUploadDocument} /></div>
  </div>;
}
