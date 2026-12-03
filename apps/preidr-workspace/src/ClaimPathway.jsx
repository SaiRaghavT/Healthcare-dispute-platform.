import React, { useEffect, useRef, useState } from "react";
import ClaimEvidenceReadiness from "./ClaimEvidenceReadiness.jsx";
import ReceiptEvidenceForm from "./ReceiptEvidenceForm.jsx";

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
  if (!result) return "Not assessed";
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

function Eligibility({ result, payment, payer, serviceDate, loading, loadFailed, running, claimLines, onAssess, onOpenEvidence, onOpenDeadlines }) {
  const [plan, setPlan] = useState("");
  const [place, setPlace] = useState("");
  const [consent, setConsent] = useState("");
  const coverageInput = useRef(null);
  const knownPlaces = [...new Set(claimLines.map((line) => line.place_of_service).filter((value) => /^\d{2}$/.test(value)))];
  const savedPlace = knownPlaces.length === 1 ? knownPlaces[0] : "";
  const facility = facilityPlaces.has(savedPlace || place);
  const missing = missingEligibilityFacts(result);
  const federal = !loading && !loadFailed && isFederalPathway(result);

  return <section className="eligibility-layout" aria-label="Federal IDR eligibility">
    <header className="queue-panel payment-header">
      <div><h2>Federal IDR Eligibility</h2><p>Review which dispute pathway applies to this claim.</p></div>
    </header>
    <div className="payment-overview">
      <section className="queue-panel payment-outcome eligibility-outcome" aria-label="Eligibility outcome">
        <h3>Eligibility outcome</h3>
        <strong className="payment-value" aria-live="polite">{outcomeLabel(result, loading, loadFailed)}</strong>
        {result?.state_specified_process_name && !loadFailed && <p>{result.state_specified_process_name}</p>}
        {!result && !loading && !loadFailed && <p>Confirm the claim facts to run the eligibility check.</p>}
        {federal ? <button type="button" className="primary-action" onClick={onOpenDeadlines}>Open Deadlines</button>
          : result && missing.length > 0 ? <button type="button" className="text-action" onClick={onOpenEvidence}>Open Evidence Readiness</button>
          : !result && !loading && !loadFailed && <button type="button" className="text-action" onClick={() => coverageInput.current?.focus()}>Review claim facts</button>}
      </section>
      <section className="queue-panel payment-remittance" aria-label="Claim and payment context">
        <h3>Claim context</h3>
        <dl className="payment-amounts">
          <div><dt>Payer</dt><dd>{payer || "Unavailable"}</dd></div>
          <div><dt>Service date</dt><dd>{serviceDate}</dd></div>
          <div><dt>Potential underpayment (A03)</dt><dd>{paymentLabel(payment)}</dd></div>
        </dl>
        {payment?.assessment && <p className="payment-version">Payment variance assessment v{payment.assessment.assessment_version}</p>}
      </section>
    </div>

    {result && !loadFailed && <section className="queue-panel pathway-panel eligibility-findings" aria-label="Eligibility findings">
      <h3>What A05 found</h3>
      <div className="eligibility-findings-grid">
        <Findings title="Reasons" items={[...result.eligibility_rationale, ...result.exclusion_reasons]} limit={3} />
        <Findings title="Still needs verification" items={missing} limit={3} />
      </div>
      <details>
        <summary>Assessment source and rules</summary>
        <p>Rules {result.rule_version} · {new Date(result.executed_at).toLocaleString()}</p>
        {result.evaluated_facts?.source_reference && <p>Reviewed source: {result.evaluated_facts.source_reference}</p>}
      </details>
    </section>}

    <form className="queue-panel claim-action-form pathway-facts eligibility-form" onSubmit={(event) => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(event.currentTarget));
      onAssess({
        ...values,
        state_of_service: values.state_of_service?.trim().toUpperCase() || null,
        provider_specialty: values.provider_specialty?.trim() || null,
        notice_and_consent_given: values.notice_and_consent_given === "yes",
      });
    }}>
      <h3>Reviewed eligibility facts</h3>
      <p>Use the claim record and supporting documents to confirm these facts before running A05.</p>
      {knownPlaces.length > 1 && <p role="status">The saved lines have different places of service. Review which service is in scope before running the check.</p>}
      <fieldset className="benchmark-fields pathway-fields" disabled={running || loading || knownPlaces.length > 1}>
        <label>Coverage type <select ref={coverageInput} name="coverage_type" value={plan} onChange={(event) => setPlan(event.target.value)} required><Options values={coverage} /></select></label>
        <label>Provider network status <select name="network_status" required defaultValue=""><Options values={network} /></select></label>
        <label>Place of service <input name="place_of_service" value={savedPlace || place} readOnly={Boolean(savedPlace)}
          onChange={(event) => setPlace(event.target.value)} inputMode="numeric" pattern="[0-9]{2}" maxLength={2} required /></label>
        {plan === "COMMERCIAL_FULLY_INSURED" && <label>State of service <input name="state_of_service" pattern="[A-Za-z]{2}" maxLength={2} required /></label>}
        {facility && <label>Facility network status <select name="facility_network_status" required defaultValue=""><Options values={network} /></select></label>}
        <label>Was notice and consent signed? <select name="notice_and_consent_given" required value={consent} onChange={(event) => setConsent(event.target.value)}>
          <Options values={{ yes: "Yes", no: "No" }} />
        </select></label>
        {facility && consent === "yes" && <label>Provider specialty <input name="provider_specialty" required maxLength={100} /></label>}
        <label>Evidence reference <input name="source_reference" required maxLength={256} placeholder="Document name or record ID" /></label>
      </fieldset>
      <button type="submit" className="primary-action" disabled={running || loading || knownPlaces.length > 1}>
        {running ? "Checking eligibility…" : result ? "Recheck eligibility" : "Check eligibility"}
      </button>
    </form>
  </section>;
}

function Deadlines({ eligibility, evidence, result, loading, running, claimId, disputeId, request, onRun, onReceiptRecorded, onOpenDocuments, onOpenEligibility }) {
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
          request={request} onOpenDocuments={onOpenDocuments} onRecorded={() => {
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

export default function ClaimPathway({ claim, organizationId, active, analysisId, claimLines, payer, serviceDate, request, onOpenDocuments }) {
  const [tab, setTab] = useState(tabs[0]);
  const [eligibility, setEligibility] = useState(null);
  const [eligibilityLoadFailed, setEligibilityLoadFailed] = useState(false);
  const [payment, setPayment] = useState(null);
  const [deadline, setDeadline] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const id = claim.canonical_claim_id;
  const eligibilityPath = `/federal-idr/canonical-claims/${id}`;
  const deadlinePath = `/deadline-intelligence/claims/${id}`;
  const disputeId = claim.dispute_id;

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
      payer={payer} serviceDate={serviceDate} loadFailed={eligibilityLoadFailed}
      payment={analysisId ? (payment?.analysisId === analysisId ? payment : null) : {}}
      onOpenDeadlines={() => selectTab(tabs[1])} onOpenEvidence={() => selectTab(tabs[2])} onAssess={(facts) => run(async () => {
        const saved = await request(eligibilityPath, { method: "POST", body: facts });
        setEligibilityLoadFailed(false);
        setEligibility(saved.result);
      })} /></div>
    {tab === tabs[1] && <Deadlines result={deadline} eligibility={eligibility} evidence={evidence} loading={loading} running={busy}
      claimId={id} disputeId={disputeId} request={request} onReceiptRecorded={() => setRefresh((value) => value + 1)}
      onOpenDocuments={onOpenDocuments} onOpenEligibility={() => selectTab(tabs[0])} onRun={(receipt) => run(async () => {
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
      request={request} onOpenDocuments={onOpenDocuments} /></div>
  </div>;
}
