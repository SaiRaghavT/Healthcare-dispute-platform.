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
const serviceChoices = { "23": "Emergency (23)", "11": "Office (11)", "21": "Inpatient (21)", "22": "Outpatient (22)" };
const serviceStates = {
  AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado",
  CT: "Connecticut", DE: "Delaware", DC: "District of Columbia", FL: "Florida", GA: "Georgia",
  HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas",
  KY: "Kentucky", LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts",
  MI: "Michigan", MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana",
  NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico",
  NY: "New York", NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma",
  OR: "Oregon", PA: "Pennsylvania", RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota",
  TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia", WA: "Washington",
  WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming",
  AS: "American Samoa", GU: "Guam", MP: "Northern Mariana Islands",
  PR: "Puerto Rico", VI: "U.S. Virgin Islands",
};
const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";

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
  if (!result) return "No assessment yet";
  if (["UNRESOLVED", "INSUFFICIENT_DATA"].includes(result.status) ||
    (result.status === "ELIGIBLE" && missingEligibilityFacts(result).length)) return "More facts needed";
  if (isFederalPathway(result)) return "Potential federal pathway";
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

function usdCents(value) {
  const amount = /^(\d+)(?:\.(\d{1,2}))?$/.exec(String(value));
  return amount ? BigInt(amount[1] + (amount[2] || "").padEnd(2, "0")) : null;
}

function Eligibility({ result, payment, payer, provider, serviceDate, loading, loadFailed, running, claimLines, onAssess, onOpenEvidence, onOpenDeadlines, documents, onUploadDocument }) {
  const missing = missingEligibilityFacts(result);
  const federal = !loading && !loadFailed && isFederalPathway(result);
  const assessed = result && !loading && !loadFailed;
  const pathwayTone = assessed ? federal ? "federal" : result.status === "INELIGIBLE" ? "excluded" : "review" : undefined;
  const source = result?.evaluated_facts?.source_reference;
  const testSource = /^TEST-ONLY(?:-|$)/i.test(source || "");
  const codes = [...new Set(claimLines.map((line) => line.service_code).filter(Boolean))];

  return <section className="eligibility-layout" aria-label="Federal IDR eligibility">
    <header className="eligibility-heading">
      <h2>Federal IDR Eligibility</h2>
    </header>
    <div className="eligibility-workspace">
      <section className="queue-panel eligibility-outcome" data-pathway={pathwayTone} aria-label="Eligibility outcome">
        <div className="eligibility-outcome-heading">
          <div className="eligibility-status" role="status">
            {assessed && <span className="eligibility-outcome-icon" aria-hidden="true">{federal ? "✓" : pathwayTone === "excluded" ? "×" : "!"}</span>}
            <div>
              <div className="eligibility-result-heading">
                <strong>{outcomeLabel(result, loading, loadFailed)}</strong>
                {assessed && <small className="eligibility-result-label">Saved assessment</small>}
              </div>
              {result?.state_specified_process_name && !loadFailed && <p>{result.state_specified_process_name}</p>}
              {!result && !loading && !loadFailed && <p>Confirm the claim details, choose a supporting record, then select <strong>Check eligibility</strong>.</p>}
              {federal && <span className="eligibility-outcome-segments" aria-hidden="true"><i /><i /><i /><i /></span>}
            </div>
          </div>
          {assessed && (
            <div className="eligibility-next-actions">
              {federal && <button type="button" className="primary-action" onClick={onOpenDeadlines}>Review deadlines</button>}
              <button type="button" className={federal ? "text-action" : "primary-action"} onClick={onOpenEvidence}>Review supporting evidence</button>
            </div>
          )}
        </div>
        {assessed && <>
          {source && <p className={testSource ? "eligibility-test-source" : "eligibility-outcome-source"}>
            <strong>{testSource ? "Test assessment" : "Reviewed source"}</strong> · {source}
          </p>}
          <div className="eligibility-findings-grid">
            <Findings title="Why this was excluded" items={result.exclusion_reasons} limit={2} />
            <Findings title="Still needs verification" items={missing} limit={3} />
          </div>
        </>}
      </section>
      {(payer || provider || serviceDate || codes.length > 0) && <dl className="claim-kpis" aria-label="Claim summary">
        {payer && <div><dt>Payer</dt><dd>{payer}</dd></div>}
        {provider && <div><dt>Provider</dt><dd>{provider}</dd></div>}
        {serviceDate && <div><dt>Encounter date</dt><dd>{serviceDate}</dd></div>}
        {codes.length > 0 && <div><dt>Procedure codes</dt><dd>{codes.join(", ")}</dd></div>}
      </dl>}
      <ReviewClaimFacts key={result?.determination_id || "new"}
        result={result} payment={payment} federal={federal} claimLines={claimLines}
        disabled={running || loading || loadFailed} running={running} onAssess={onAssess}
        documents={documents} onUploadDocument={onUploadDocument} />
    </div>
  </section>;
}

function ReviewClaimFacts({ result, payment, federal, claimLines, disabled, running, onAssess, documents, onUploadDocument }) {
  const [draft, setDraft] = useState({});
  const [sourceType, setSourceType] = useState("");
  const [customPlace, setCustomPlace] = useState(false);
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
    { name: "coverage_type", title: "Coverage", context: "45 CFR § 149.30", hint: "Check the plan record for the funding type.", options: coverage },
    { name: "network_status", title: "Network status", context: "Contract on date of service", hint: "Confirm the provider’s network status for this plan.", options: { OUT_OF_NETWORK: network.OUT_OF_NETWORK, IN_NETWORK: network.IN_NETWORK } },
    { name: "place_of_service", title: "Service scope", context: "Place of service", hint: "Use the code from the original claim.", fixed: savedPlace, presets: serviceChoices, inputLabel: "Place of service code", input: { inputMode: "numeric", pattern: "[0-9]{2}", maxLength: 2 } },
    { name: "state_of_service", title: "Jurisdiction", context: "State vs federal process", hint: plan === "COMMERCIAL_FULLY_INSURED" ? "Select where care was provided." : "Select where care was provided, if known.", selectOptions: serviceStates, inputLabel: "State of service", optional: plan !== "COMMERCIAL_FULLY_INSURED" },
    ...(usesFacility ? [{ name: "facility_network_status", title: "Facility network status", options: network }] : []),
    ...(needsConsent ? [{ name: "notice_and_consent_given", title: "Was notice and consent signed?", options: { yes: "Yes", no: "No" } }] : []),
    ...(needsSpecialty ? [{ name: "provider_specialty", title: "Provider specialty", input: { maxLength: 100 } }] : []),
  ].map((field) => {
    const value = field.fixed || valueFor(field.name);
    return { ...field, value: field.selectOptions ? value.toUpperCase() : value };
  });
  const blocked = disabled || knownPlaces.length > 1;
  const evidenceReady = useDocument ? Boolean(selectedDocument) : Boolean(reference.trim());
  const complete = fields.every(({ optional, value }) => optional || value.trim());
  const dirty = Boolean(sourceType || Object.keys(draft).length);
  const saved = Boolean(result && !dirty);
  const underpayment = Number(payment?.assessment?.total_potential_underpayment);
  const fee = federal && result?.federal_admin_fee != null ? Number(result.federal_admin_fee) : null;
  const feeShare = fee !== null && payment?.assessment?.currency === "USD" && underpayment > 0
    ? Math.round(fee / underpayment * 100) : null;
  const underpaymentCents = payment?.assessment?.currency === "USD"
    ? usdCents(payment.assessment.total_potential_underpayment) : null;
  const feeCents = fee !== null ? usdCents(result.federal_admin_fee) : null;
  const remainingCents = underpaymentCents !== null && feeCents !== null ? underpaymentCents - feeCents : null;
  const remainingAmount = remainingCents !== null
    ? new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
      `${remainingCents < 0n ? "-" : ""}${(remainingCents < 0n ? -remainingCents : remainingCents).toString().padStart(3, "0").replace(/(\d{2})$/, ".$1")}`
    ) : null;

  return <form className="claim-action-form eligibility-form" onSubmit={(event) => {
    event.preventDefault();
    if (blocked || saved || !complete || !evidenceReady) return;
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
    <section aria-label="Eligibility facts">
      {knownPlaces.length > 1 && <p role="status">The saved service lines have different places of service. Review which service is in scope before running the check.</p>}
      <ol className="eligibility-steps">
        {fields.map(({ name, title, context, hint, value, options, presets, selectOptions, input, inputLabel, fixed, optional }, index) => {
          const setValue = (next) => setDraft((previous) => ({ ...previous, [name]: next }));
          const update = (event) => setValue(event.target.value);
          const hintId = hint ? `${sourceName}-${name}` : undefined;
          const showCustomPlace = presets && (customPlace || (value && !Object.hasOwn(presets, value)));
          const choices = options || selectOptions || presets;
          return <li key={name}>
            <span className="eligibility-step-marker" data-filled={Boolean(value)} aria-hidden="true">{value ? "✓" : index + 1}</span>
            <fieldset className="queue-panel eligibility-step" disabled={blocked} aria-labelledby={`${sourceName}-title-${name}`} aria-describedby={hintId}>
              <div className="eligibility-step-heading">
                <h3 id={`${sourceName}-title-${name}`}>{title}</h3>
                {context && <small>{context}</small>}
              </div>
              {fixed ? <p><strong>{presets?.[fixed] || fixed}</strong> · Saved claim</p> : <>
                {choices && <select value={showCustomPlace ? "other" : value} onChange={(event) => {
                  const next = event.target.value;
                  if (presets) setCustomPlace(next === "other");
                  setValue(presets && next === "other" ? "" : next);
                }} required={!optional} aria-label={presets ? "Service scope" : inputLabel || title} aria-describedby={hintId}>
                  <option value="">{selectOptions ? "Select state or territory" : "Select an option"}</option>
                  {selectOptions && value && !Object.hasOwn(selectOptions, value) && <option value={value}>{value} (saved)</option>}
                  {Object.entries(choices).map(([code, name]) => <option key={code} value={code}>{selectOptions ? `${name} (${code})` : name}</option>)}
                  {presets && <option value="other">Other place of service</option>}
                </select>}
                {(!choices || showCustomPlace) && <input {...input} value={value} onChange={update} required={!optional}
                  aria-label={inputLabel || title} aria-describedby={hintId} />}
              </>}
              {hint && <small id={hintId} className="eligibility-field-hint">{hint}</small>}
            </fieldset>
          </li>;
        })}
      </ol>
    </section>
    <aside className="eligibility-sidebar" aria-label="Evidence and assessment">
      <fieldset className="queue-panel eligibility-fields eligibility-source" disabled={blocked} aria-labelledby={`${sourceName}-evidence`}>
        <h3 id={`${sourceName}-evidence`}>Evidence</h3>
        <div className="eligibility-source-options">
          <label className="eligibility-source-option"><input type="radio" name={sourceName} checked={useDocument} onChange={() => setSourceType("document")} /> Claim document</label>
          <label className="eligibility-source-option"><input type="radio" name={sourceName} checked={!useDocument} onChange={() => setSourceType("external")} /> External record</label>
        </div>
        {useDocument ? <label>Claim document
          <select required value={documentId} onChange={(event) => setDraft((previous) => ({ ...previous, source_document_id: event.target.value }))}>
            <option value="">Select a document</option>
            {items.map((item) => <option key={item.document_id} value={item.document_id}>{item.document_name}</option>)}
          </select>
        </label> : null}
        {useDocument && !documents && <p role="status">Loading claim documents…</p>}
        {useDocument && documents?.error && <p role="status">Claim documents could not be loaded.</p>}
        {useDocument && documents?.items && !items.length && <p>No supporting documents are linked yet.</p>}
        {useDocument && reviewed.source_document_id && documents?.items && !savedDocument && <p>Select a current document to confirm the source again.</p>}
        {!useDocument && <label>External record reference
          <input required maxLength={256} value={reference} placeholder="Plan record or verification ID"
            onChange={(event) => setDraft((previous) => ({ ...previous, source_reference: event.target.value }))} />
        </label>}
        <p className="eligibility-evidence-status" data-ready={evidenceReady} role="status">
          {evidenceReady ? useDocument ? "✓ Document selected" : "✓ Reference added" : "Add a reference or upload to save"}
        </p>
        <button type="button" className="evidence-upload-action" onClick={() => onUploadDocument({
          title: "Upload plan or network verification", category: "ADDITIONAL_SUPPORTING_EVIDENCE",
          description: "Choose a plan record or payer verification that supports the facts you are confirming, such as the plan’s funding type or the provider’s network status on the service date.",
          onUploaded: (document) => {
            setSourceType("document");
            setDraft((previous) => ({ ...previous, source_document_id: document.document_id }));
          },
        })}>Upload verification</button>
      </fieldset>
      <section className="queue-panel eligibility-side-card">
        <h3>Is it worth disputing?</h3>
        <dl>
          <div><dt>Potential underpayment</dt><dd>{paymentLabel(payment)}</dd></div>
        </dl>
        {feeShare !== null && <div className="eligibility-fee-bar" aria-hidden="true">
          <span style={{ width: `${Math.min(feeShare, 100)}%` }} />
        </div>}
        {fee !== null && <dl className="eligibility-fee-legend">
          <div><dt className="eligibility-fee-caption">Admin fee per party</dt><dd>${result.federal_admin_fee}</dd></div>
          {remainingAmount !== null && <div>
            <dt className={remainingCents > 0n ? "eligibility-remaining-caption" : undefined}>Estimated remainder</dt>
            <dd>{remainingAmount}</dd>
          </div>}
        </dl>}
        {remainingAmount !== null && <p>Assumes full recovery, less the admin fee.</p>}
      </section>
      <section className="queue-panel eligibility-side-card eligibility-save-card">
        <h3>Assessment</h3>
        {!complete && <p>Complete the eligibility facts to continue.</p>}
        {complete && !evidenceReady && <p>Choose a document or enter a reference to save.</p>}
        <footer className="eligibility-actions">
          {dirty && <button type="button" className="text-action" disabled={disabled} onClick={() => {
            setDraft({});
            setSourceType("");
            setCustomPlace(false);
          }}>Cancel</button>}
          <button type="submit" className="primary-action" data-saved={saved || undefined} disabled={blocked || saved || !complete || !evidenceReady}>
            {running ? "Saving assessment…" : saved ? "Saved ✓" : "Save assessment"}
          </button>
        </footer>
        {result && <p className="eligibility-save-caption" role="status">
          {saved ? <>Saved <time dateTime={result.executed_at}>{new Date(result.executed_at).toLocaleString()}</time></> : "Unsaved changes"}
          {" · Rules "}{result.rule_version}
        </p>}
      </section>
    </aside>
  </form>;
}

const deadlineDateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const formatDeadlineDate = (value) => deadlineDateFormat.format(new Date(value));
const shortDeadlineDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const deadlineStepNames = {
  OPEN_NEGOTIATION_INITIATION: "Start talks",
  OPEN_NEGOTIATION_PERIOD: "Negotiate",
  IDR_INITIATION: "File IDR",
  ENTITY_SELECTION: "Pick entity",
  OFFER_SUBMISSION: "Final offer",
};
const deadlineActionHeadlines = {
  OPEN_NEGOTIATION_INITIATION: "Send Open Negotiation Notice",
  OPEN_NEGOTIATION_PERIOD: "Complete Open Negotiation",
  IDR_INITIATION: "Submit Federal IDR Initiation",
  ENTITY_SELECTION: "Select Certified IDR Entity",
  OFFER_SUBMISSION: "Submit Final Offer & Fee",
};
const deadlineStakes = {
  OPEN_NEGOTIATION_INITIATION: "Federal IDR eligibility expires if the notice is not sent by this date.",
  OPEN_NEGOTIATION_PERIOD: "Wait for the 30-business-day negotiation window to conclude before filing IDR.",
  IDR_INITIATION: "IDR filing rights expire if not submitted within this 4-business-day window.",
  ENTITY_SELECTION: "CMS selects a default entity if both parties do not agree within 3 business days.",
  OFFER_SUBMISSION: "Your offer and administrative fee must be received within 10 business days.",
};
const deadlineUrgencyLabels = {
  HEALTHY: "On track",
  WARNING: "Due soon",
  CRITICAL: "Urgent",
  EXPIRED: "Past due",
};
const dayMs = 86_400_000;
const relativeDeadlineText = (dueDate, asOfDate) => {
  if (!dueDate || !asOfDate) return "";
  const days = Math.round((Date.parse(dueDate) - Date.parse(asOfDate)) / dayMs);
  if (days === 0) return "today";
  if (days < 0) return `${Math.abs(days)} day${Math.abs(days) === 1 ? "" : "s"} ago`;
  return days < 14 ? `in ${days} day${days === 1 ? "" : "s"}` : `in ${Math.round(days / 7)} weeks`;
};

function DeadlineDial({ milestones, selected, hovered, asOf, onSelect, onHover }) {
  const first = Math.min(...milestones.map((item) => Date.parse(item.trigger_date)));
  const last = Math.max(...milestones.map((item) => Date.parse(item.due_date)));
  const span = Math.max(last - first, 86_400_000);
  const angleFor = (date) => -85 + (Date.parse(date) - first) / span * 350;
  const point = (angle, radius) => {
    const radians = angle * Math.PI / 180;
    return [180 + radius * Math.cos(radians), 180 + radius * Math.sin(radians)];
  };
  const marker = Date.parse(asOf) >= first && Date.parse(asOf) <= last;
  const [markerX1, markerY1] = point(angleFor(asOf), 102);
  const [markerX2, markerY2] = point(angleFor(asOf), 144);
  const [markerLabelX, markerLabelY] = point(angleFor(asOf), 162);
  const monthTicks = [];
  const month = new Date(first);
  month.setUTCDate(1);
  month.setUTCMonth(month.getUTCMonth() + 1);
  const monthInterval = Math.max(1, Math.ceil(span / (86_400_000 * 31 * 8)));
  while (month.getTime() <= last) {
    const angle = angleFor(month.toISOString());
    monthTicks.push({ angle, name: month.toLocaleString("en-US", { month: "short", timeZone: "UTC" }) });
    month.setUTCMonth(month.getUTCMonth() + monthInterval);
  }
  const selectedIndex = milestones.indexOf(selected);
  const selectedRelative = selected ? relativeDeadlineText(selected.due_date, asOf) : "";

  return <section className="queue-panel deadline-dial-card" aria-label="Deadline dial">
    <div className="deadline-dial">
      <svg viewBox="0 0 360 360" aria-hidden="true">
        <circle className="deadline-dial-track" cx="180" cy="180" r="118" />
        {monthTicks.map(({ angle, name }) => {
          const [x1, y1] = point(angle, 134);
          const [x2, y2] = point(angle, 142);
          const [x, y] = point(angle, 156);
          return <g className="deadline-dial-tick" key={angle}>
            <line x1={x1} x2={x2} y1={y1} y2={y2} />
            <text x={x} y={y} dy=".35em" textAnchor="middle">{name}</text>
          </g>;
        })}
        {milestones.map((item, index) => {
          const start = angleFor(item.trigger_date);
          const end = Math.max(start + 2, angleFor(item.due_date));
          const inset = Math.min(1, (end - start) / 5);
          const from = point(start + inset, 118);
          const to = point(end - inset, 118);
          const [x, y] = point((start + end) / 2, 118);
          const arcPath = `M ${from.join(" ")} A 118 118 0 ${end - start > 180 ? 1 : 0} 1 ${to.join(" ")}`;
          return <g key={item.stage} className="deadline-dial-step" data-current={item === selected}
            data-hovered={hovered === item.stage || undefined}
            data-projected={item.is_projected} style={{ "--step-index": index }}
            onClick={() => onSelect(item.stage)}
            onMouseEnter={() => onHover?.(item.stage)}
            onMouseLeave={() => onHover?.(null)}>
            <path className="deadline-dial-arc" d={arcPath} pathLength="1" />
            {item.is_projected && <path className="deadline-dial-arc-dash" d={arcPath} />}
            {end - start > 6 && <text x={x} y={y} dy=".35em" textAnchor="middle">{index + 1}</text>}
          </g>;
        })}
        {marker && <g className="deadline-dial-marker">
          <line x1={markerX1} y1={markerY1} x2={markerX2} y2={markerY2} />
          <circle className="deadline-dial-pulse" cx={markerX2} cy={markerY2} r="6" />
          <text x={markerLabelX} y={markerLabelY} dy=".35em" textAnchor="middle">Today</text>
        </g>}
      </svg>
      {selected && <div className="deadline-dial-caption">
        <small>Step {selectedIndex + 1} of {milestones.length} · {selected.is_projected ? "Estimate" : "Firm"}</small>
        <strong>{selected.milestone_name}</strong>
        <time dateTime={selected.due_date}>{shortDeadlineDate.format(new Date(selected.due_date))}</time>
        {selectedRelative && <span className="deadline-dial-relative">{selectedRelative}</span>}
      </div>}
    </div>
    <div className="deadline-dial-legend">
      <span><i data-kind="firm" />Firm</span>
      <span><i data-kind="estimate" />Estimate</span>
      {marker && <span><i data-kind="marker" />Today</span>}
    </div>
  </section>;
}

function Deadlines({ eligibility, evidence, result, loading, running, claimId, disputeId, request, onRun, onReceiptRecorded, onUploadDocument, onOpenEligibility, documentRevision, needsRecalculation }) {
  const [recording, setRecording] = useState(null);
  const [selectedStage, setSelectedStage] = useState(null);
  const [hoveredStage, setHoveredStage] = useState(null);
  const [noticeSentDate, setNoticeSentDate] = useState(() => new Date().toISOString().slice(0, 10));
  const receipt = evidence?.facts?.remittance_date;
  const negotiationSent = evidence?.facts?.open_negotiation_notice_date;
  const milestones = result?.milestones || [];
  const federal = isFederalPathway(eligibility);
  const receiptChanged = Boolean(result?.receipt_evidence_ref && result.receipt_evidence_ref !== receipt?.event_id);
  const outdated = receiptChanged || needsRecalculation;
  const next = outdated ? null : milestones.find((item) =>
    item.milestone_name === result?.next_deadline_name && item.due_date === result?.next_deadline_date)
    || (!outdated && result?.next_deadline_name && milestones.find((item) => item.milestone_name === result.next_deadline_name));
  const selected = milestones.find((item) => item.stage === selectedStage) || next || milestones[0];
  const daysLeft = next && Math.max(0, next.business_days_remaining);
  const progress = next ? Math.min(1, daysLeft / Math.max(1, next.statutory_duration)) : 0;
  const cooling = result?.cooling_off_assessment;
  const overrides = milestones.filter((item) => item.override_evidence_ref);
  const showCooling = cooling && (cooling.prohibition_end_date || cooling.subsequent_window_end_date);
  const headline = running ? "Calculating…" : loading ? "Loading…"
    : !evidence ? "Evidence unavailable"
      : !receipt ? "Receipt date needed"
        : !federal ? "Federal pathway needed"
          : next ? `${deadlineActionHeadlines[next.stage] || deadlineStepNames[next.stage] || next.milestone_name} by ${shortDeadlineDate.format(new Date(next.due_date))}`
            : result && !outdated ? "No next deadline calculated" : "Ready to calculate";
  const stakeText = next && !outdated ? deadlineStakes[next.stage] : null;

  return <section className="eligibility-layout deadlines-layout" aria-label="Deadline intelligence" aria-busy={loading || running}>
    <header className="eligibility-heading deadlines-header">
      <h2>Deadlines</h2>
      {receipt && <p className="deadline-header-context">Clock started {formatDeadlineDate(receipt.event_date)}{result?.as_of_date && ` · Assessed ${formatDeadlineDate(result.as_of_date)}`}</p>}
    </header>
    <section className="queue-panel deadlines-banner" aria-label="Next deadline"
      data-urgency={next ? (next.is_expired ? "EXPIRED" : next.urgency) : undefined}>
      {next && Number.isFinite(daysLeft) ? <svg className="deadline-countdown" viewBox="0 0 64 64" aria-hidden="true">
        <circle className="deadline-countdown-track" cx="32" cy="32" r="26" />
        <circle className="deadline-countdown-progress" cx="32" cy="32" r="26" pathLength="1" strokeDasharray="1"
          strokeDashoffset={1 - progress} transform="rotate(-90 32 32)" />
        <text x="32" y="35" textAnchor="middle">{daysLeft}</text>
        <text x="32" y="46" textAnchor="middle">biz days</text>
      </svg> : <div className={`deadline-clock${running ? " is-calculating" : ""}`} aria-hidden="true">
        <span className="deadline-clock-hour" /><span className="deadline-clock-minute" />
      </div>}
      <div className="deadlines-banner-copy">
        <h3>What’s next {next && <span className="claim-badge">{next.is_expired ? "Past due" : deadlineUrgencyLabels[next.urgency] || label(next.urgency)}</span>}</h3>
        <strong role="status">{headline}</strong>
        {next && !loading && !running && <p>
          Due <time dateTime={next.due_date}>{formatDeadlineDate(next.due_date)}</time>
          {next.is_expired ? " · Past due" : next.due_date === result.as_of_date ? " · Due today" : next.business_days_remaining > 0 && ` · ${next.business_days_remaining} business days remaining`}
        </p>}
        {stakeText && !loading && !running && <p className="deadlines-banner-stake">{stakeText}</p>}
        {!loading && !running && outdated && <p>Reviewed evidence changed. Recalculate to update the timeline.</p>}
      </div>
      {!loading && !running && evidence && !receipt && <button type="button" className="primary-action" onClick={() => setRecording("receipt")}>Record receipt</button>}
      {!loading && !running && receipt && !federal && <button type="button" className="primary-action" onClick={onOpenEligibility}>Review eligibility</button>}
      {receipt && federal && <div className="deadlines-banner-actions">
        {!negotiationSent && <label className="deadline-notice-date">
          <span>Notice sent (optional)</span>
          <input type="date" value={noticeSentDate} max={new Date().toISOString().slice(0, 10)} disabled={loading || running}
            onChange={(event) => setNoticeSentDate(event.target.value)} />
        </label>}
        <button type="button" className="primary-action" disabled={loading || running} onClick={() => onRun(receipt, noticeSentDate || null)}>
          {running ? "Calculating…" : result ? "Recalculate deadlines" : "Calculate deadlines"}
        </button>
      </div>}
    </section>
    <div className="deadlines-columns">
      {milestones.length > 0 && <DeadlineDial milestones={milestones} selected={selected} hovered={hoveredStage} asOf={result.as_of_date} onSelect={setSelectedStage} onHover={setHoveredStage} />}
      <div className="deadlines-sidebar" data-empty={!milestones.length}>
        <section aria-label="Deadline timeline">
          {result?.unresolved_reason && <p>{result.unresolved_reason}</p>}
          {outdated && result && <p>Showing the previous assessment.</p>}
          {milestones.length ? <ol className="deadline-timeline">
            {milestones.map((item, index) => <li key={item.stage} data-current={item === selected}
              data-hovered={hoveredStage === item.stage || undefined}
              data-active-step={item === next || undefined}
              data-projected={item.is_projected || undefined}
              onMouseEnter={() => setHoveredStage(item.stage)}
              onMouseLeave={() => setHoveredStage(null)}>
              <button type="button" className="deadline-timeline-heading" aria-expanded={item === selected}
                onClick={() => setSelectedStage(item.stage)}>
                <span className="deadline-timeline-number" aria-hidden="true">{index + 1}</span>
                <strong>
                  {deadlineStepNames[item.stage] || item.milestone_name}
                  {item === next && <span className="deadline-active-pill">Action required</span>}
                </strong>
                <span className="deadline-timeline-due">
                  <time dateTime={item.due_date}>{shortDeadlineDate.format(new Date(item.due_date))}</time>
                  <span className="deadline-timeline-chevron" aria-hidden="true">›</span>
                </span>
              </button>
              <div className="deadline-timeline-acc">
                <div className="deadline-timeline-body">
                  <div className="deadline-timeline-meta">
                    <span className="claim-badge" data-deadline-status={item.is_projected ? "projected" : item.is_expired ? "past-due" : "calculated"}>
                      {item.is_projected ? "Estimate" : item.is_expired ? "Past due" : "Firm"}
                    </span>
                    {item.statutory_duration > 0 && <span className="deadline-duration">
                      {item.statutory_duration} {item.calculation_basis === "CALENDAR_DAYS" ? "calendar" : "business"} days
                    </span>}
                  </div>
                  <dl className="deadline-timeline-dates">
                    <div><dt>Starts</dt><dd><time dateTime={item.trigger_date}>{formatDeadlineDate(item.trigger_date)}</time></dd></div>
                    {item.window_start_date && <div><dt>Window opens</dt><dd><time dateTime={item.window_start_date}>{formatDeadlineDate(item.window_start_date)}</time></dd></div>}
                    <div><dt>Due</dt><dd><time dateTime={item.due_date}>{formatDeadlineDate(item.due_date)}</time></dd></div>
                  </dl>
                  <small>{item.description || item.trigger_event}{item.statutory_citation && ` · ${item.statutory_citation}`}</small>
                  {item.trigger_evidence && <small>Source: {item.trigger_evidence.source_reference}</small>}
                </div>
              </div>
            </li>)}
          </ol> : !loading && <p>{receipt ? "Calculated dates will appear here." : "Record the initial payment or denial receipt to start the timeline."}</p>}
        </section>
        {(recording || (evidence && (!receipt || disputeId))) && <section className="queue-panel deadlines-card" aria-label="Reviewed evidence">
          <h3>Reviewed evidence</h3>
          {receipt ? <dl className="deadline-evidence-facts">
            <div><dt>Payment or denial received</dt><dd>{formatDeadlineDate(receipt.event_date)}</dd></div>
            <div><dt>Source</dt><dd>{receipt.source_reference} · Document v{receipt.document_version}</dd></div>
          </dl> : !loading && evidence && !recording && <p>Record when the provider received the initial payment or denial.</p>}
          {evidence && !recording && receipt && disputeId && <button type="button" className="text-action" onClick={() => setRecording("milestone")}>Record milestone</button>}
          {recording && <ReceiptEvidenceForm key={recording} claimId={claimId} disputeId={disputeId}
            milestone={recording === "milestone"} request={request} onUploadDocument={onUploadDocument}
            documentRevision={documentRevision} onCancel={() => setRecording(null)} onRecorded={() => {
              setRecording(null);
              onReceiptRecorded();
            }} />}
        </section>}
        {(overrides.length > 0 || showCooling || evidence?.prior_dispute_incomplete) && <section className="queue-panel deadlines-card" aria-label="Exceptions">
          <h3>Exceptions</h3>
          {overrides.map((item) => <p key={item.stage}><strong>{item.milestone_name}</strong> · Revised due date {formatDeadlineDate(item.due_date)}. Source: {item.override_evidence_ref}</p>)}
          {showCooling && <p>{cooling.explanation}</p>}
          {evidence?.prior_dispute_incomplete && <p>Prior dispute evidence needs review before an affected filing window can be confirmed.</p>}
        </section>}
      </div>
    </div>
  </section>;
}

export default function ClaimPathway({ claim, organizationId, active, analysisId, claimLines, payer, provider, serviceDate, request, onUploadDocument, documentRevision, initialTab }) {
  const [tab, setTab] = useState(() => tabs.includes(initialTab) ? initialTab : tabs[0]);
  const [eligibility, setEligibility] = useState(null);
  const [eligibilityLoadFailed, setEligibilityLoadFailed] = useState(false);
  const [payment, setPayment] = useState(null);
  const [deadline, setDeadline] = useState(null);
  const [deadlineEvidenceChanged, setDeadlineEvidenceChanged] = useState(false);
  const [evidence, setEvidence] = useState(null);
  const [documents, setDocuments] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const id = claim.canonical_claim_id;
  const eligibilityPath = `/federal-idr/canonical-claims/${id}`;
  const deadlinePath = `/deadline-intelligence/claims/${id}`;
  const disputeId = claim.linked_dispute_id ?? claim.dispute_id;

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
      payer={payer} provider={provider} serviceDate={serviceDate} loadFailed={eligibilityLoadFailed} documents={documents} onUploadDocument={onUploadDocument}
      payment={analysisId ? (payment?.analysisId === analysisId ? payment : null) : {}}
      onOpenDeadlines={() => selectTab(tabs[1])} onOpenEvidence={() => selectTab(tabs[2])} onAssess={(facts) => run(async () => {
        const saved = await request(eligibilityPath, { method: "POST", body: facts });
        setEligibilityLoadFailed(false);
        setEligibility(saved.result);
      })} /></div>
    {tab === tabs[1] && <Deadlines result={deadline} eligibility={eligibility} evidence={evidence} loading={loading} running={busy}
      claimId={id} disputeId={disputeId} request={request} needsRecalculation={deadlineEvidenceChanged} onReceiptRecorded={() => run(async () => {
        const query = disputeId ? "?dispute_id=" + encodeURIComponent(disputeId) : "";
        const reviewed = await request(deadlinePath + "/evidence" + query);
        setEvidence(reviewed);
        const receipt = reviewed?.facts?.remittance_date;
        if (receipt && isFederalPathway(eligibility)) {
          const saved = await request("/deadline-intelligence/assessments?require_reviewed_receipt=true", {
            method: "POST",
            body: {
              claim_id: id, organization_id: organizationId, dispute_id: disputeId || null,
              remittance_date: receipt.event_date, receipt_evidence_ref: receipt.event_id,
              statutory_regime: eligibility.statutory_regime, state_of_service: eligibility.evaluated_facts?.state_of_service,
            },
          });
          setDeadline(saved.result);
          setDeadlineEvidenceChanged(false);
        } else {
          setDeadlineEvidenceChanged(true);
        }
      })}
      onUploadDocument={onUploadDocument} documentRevision={documentRevision} onOpenEligibility={() => selectTab(tabs[0])} onRun={(receipt, noticeSentDate) => run(async () => {
        if (noticeSentDate && !evidence?.facts?.open_negotiation_notice_date) {
          await request(`/deadline-intelligence/claims/${id}/events`, {
            method: "POST",
            body: {
              event_type: "OPEN_NEGOTIATION_NOTICE_SENT",
              event_date: noticeSentDate,
              dispute_id: disputeId || null,
              document_id: receipt.document_id,
              document_version: receipt.document_version,
              document_sha256: receipt.document_sha256,
              source_reference: receipt.source_reference,
            },
          });
          const query = disputeId ? "?dispute_id=" + encodeURIComponent(disputeId) : "";
          setEvidence(await request(deadlinePath + "/evidence" + query));
        }
        const saved = await request("/deadline-intelligence/assessments?require_reviewed_receipt=true", {
          method: "POST",
          body: {
            claim_id: id, organization_id: organizationId, dispute_id: disputeId || null,
            remittance_date: receipt.event_date, receipt_evidence_ref: receipt.event_id,
            statutory_regime: eligibility.statutory_regime, state_of_service: eligibility.evaluated_facts?.state_of_service,
          },
        });
        setDeadline(saved.result);
        setDeadlineEvidenceChanged(false);
      })} />}
    <div hidden={tab !== tabs[2]}><ClaimEvidenceReadiness claim={claim} payer={payer} serviceDate={serviceDate}
      request={request} onUploadDocument={onUploadDocument} /></div>
  </div>;
}
