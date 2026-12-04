import React, { useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

const stages = {
  INITIATION: "IDR initiation",
  ENTITY_SELECTION: "Entity selection",
  OFFER_SUBMISSION: "Offer submission",
  GENERAL: "General review",
};
const timestamp = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });
const label = (value) => value ? value.toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : "Unavailable";

const paymentEvidence = {
  title: "Upload remittance or denial notice",
  categories: ["EOB_REMITTANCE", "DENIAL_LETTER"],
  description: "Choose the payer’s initial remittance or denial notice that identifies this claim and shows the payment or denial.",
};
const evidenceForFinding = {
  OPEN_NEGOTIATION_INITIAL_PAYMENT_OR_DENIAL: paymentEvidence,
  IDR_INITIATION_INITIAL_PAYMENT: paymentEvidence,
  IDR_INITIATION_COST_SHARING: {
    title: "Upload remittance showing cost sharing",
    category: "EOB_REMITTANCE",
    description: "Choose the payer’s remittance or EOB showing the patient cost-sharing amount for the disputed service.",
  },
  IDR_INITIATION_QPA: {
    title: "Upload payer QPA disclosure",
    categories: ["EOB_REMITTANCE", "DENIAL_LETTER", "ADDITIONAL_SUPPORTING_EVIDENCE"],
    description: "Choose the payer’s disclosure showing the Qualifying Payment Amount (QPA) for the disputed service.",
  },
  IDR_INITIATION_PLAN_INFORMATION: {
    title: "Upload plan or issuer verification",
    category: "ADDITIONAL_SUPPORTING_EVIDENCE",
    description: "Choose a payer or plan record that identifies the plan or issuer for this claim.",
  },
  IDR_INITIATION_NEGOTIATION_DATES: {
    title: "Upload dated negotiation or payment evidence",
    categories: ["ADDITIONAL_SUPPORTING_EVIDENCE", "EOB_REMITTANCE", "DENIAL_LETTER"],
    description: "Choose proof of when the open negotiation notice was sent or a dated payment or denial record, depending on which date is missing.",
  },
  SUPPORT_PATIENT_ACUITY: {
    title: "Upload clinical evidence of acuity or complexity",
    categories: ["CLINICAL_RECORD", "MEDICAL_NECESSITY"],
    description: "Choose the relevant encounter record showing the patient’s acuity or the complexity of the disputed service.",
  },
};
const canUpload = new Set(["MISSING", "INCOMPLETE", "UNREADABLE"]);

export default function ClaimEvidenceReadiness({ claim, payer, serviceDate, request, onUploadDocument }) {
  const [stage, setStage] = useState("INITIATION");
  const [assessment, setAssessment] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function check(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const query = new URLSearchParams({ stage });
      const result = await request(`/evidence-readiness/assess/claim/${claim.canonical_claim_id}?${query}`, { method: "POST" });
      setAssessment(result);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="queue-panel claim-panel" aria-labelledby="evidence-readiness-heading">
    <div className="claim-panel-heading">
      <h2 id="evidence-readiness-heading">Evidence readiness</h2>
    </div>
    <dl className="claim-kpis evidence-kpis">
      <div><dt>Claim</dt><dd>{formatClaimId(claim.external_claim_id || claim.source_claim_id) || claim.canonical_claim_id}</dd></div>
      <div><dt>Payer</dt><dd>{payer || "Unavailable"}</dd></div>
      <div><dt>Service date</dt><dd>{serviceDate}</dd></div>
    </dl>
    <form className="claim-action-form" onSubmit={check}>
      <label htmlFor="evidence-stage">Assessment stage</label>
      <select id="evidence-stage" value={stage} disabled={busy} onChange={(event) => {
        setStage(event.target.value);
        setAssessment(null);
        setError("");
      }}>
        {Object.entries(stages).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
      </select>
      <button className="primary-action" type="submit" disabled={busy}>
        {busy ? "Checking evidence…" : assessment ? "Recheck evidence" : "Check evidence readiness"}
      </button>
    </form>
    {busy && <p role="status">Checking the evidence linked to this claim…</p>}
    {error && <p className="error" role="alert">{error}{assessment && " The previous assessment is shown below."}</p>}
    {assessment && <div className="intake-result">
      <p role="status"><strong>{label(assessment.readiness_status)}</strong> · {stages[assessment.stage]} · Checklist v{assessment.checklist_version}</p>
      <p>Last checked {timestamp.format(new Date(assessment.assessed_at))}. Recheck after adding or reviewing documents.</p>
      <dl className="claim-kpis evidence-kpis">
        <div><dt>Satisfied</dt><dd>{assessment.satisfied_requirements}</dd></div>
        <div><dt>Missing</dt><dd>{assessment.missing_requirements}</dd></div>
        <div><dt>Incomplete</dt><dd>{assessment.incomplete_requirements}</dd></div>
        <div><dt>Require review</dt><dd>{assessment.review_required_count}</dd></div>
      </dl>
      <h3>Evidence checklist</h3>
      {assessment.findings.length ? <div className="queue-table" tabIndex={0} role="region" aria-label="Evidence checklist">
        <table>
          <thead><tr>{["Requirement", "Status", "Finding", "Next action"].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{assessment.findings.map((finding) => {
            const evidence = evidenceForFinding[finding.requirement_code];
            return <tr key={finding.requirement_code}>
            <th scope="row">{finding.title}{finding.is_mandatory && <small>Required</small>}</th>
            <td>{label(finding.status)}</td>
            <td>{finding.explanation}</td>
            <td>{finding.recommended_action || "—"}
              {evidence && canUpload.has(finding.status) && <div><button type="button" className="primary-action evidence-upload-action" disabled={busy}
                onClick={() => onUploadDocument(evidence)}>{evidence.title}</button></div>}
            </td>
          </tr>;
          })}</tbody>
        </table>
      </div> : <p>No checklist findings were returned.</p>}
      {assessment.document_processing_findings.length > 0 && <>
        <h3>Document processing findings</h3>
        <ul>{assessment.document_processing_findings.map((finding) => <li key={finding.document_id}>
          <strong>{finding.file_name || finding.document_id}</strong> · {label(finding.processing_status)}. {finding.explanation}
        </li>)}</ul>
      </>}
      {assessment.limitations.length > 0 && <>
        <h3>Assessment limitations</h3>
        <ul>{assessment.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>
      </>}
    </div>}
  </section>;
}
