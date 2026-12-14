import React, { useEffect, useState } from "react";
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
const categoriesByEvidenceCategory = {
  PAYMENT: ["EOB_REMITTANCE", "DENIAL_LETTER"],
  CONTRACT: ["PAYER_CONTRACT", "PROVIDER_CONTRACT", "FEE_SCHEDULE", "CONTRACT_AMENDMENT"],
  CLINICAL: ["CLINICAL_RECORD", "MEDICAL_NECESSITY"],
  CORRESPONDENCE: ["DENIAL_LETTER", "APPEAL_RESPONSE", "ADDITIONAL_SUPPORTING_EVIDENCE"],
  QPA: ["EOB_REMITTANCE", "DENIAL_LETTER", "ADDITIONAL_SUPPORTING_EVIDENCE"],
};

function uploadSpecForFinding(finding) {
  if (evidenceForFinding[finding.requirement_code]) return evidenceForFinding[finding.requirement_code];
  const categories = categoriesByEvidenceCategory[finding.category]
    || ["ADDITIONAL_SUPPORTING_EVIDENCE", "EOB_REMITTANCE", "DENIAL_LETTER"];
  return {
    title: `Upload ${finding.title.toLowerCase()}`,
    categories,
    description: finding.recommended_action || finding.explanation || "Upload a supporting document for this requirement.",
  };
}

export default function ClaimEvidenceReadiness({ claim, payer, serviceDate, request, onUploadDocument }) {
  const [stage, setStage] = useState("INITIATION");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [assessment, setAssessment] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const storageKey = claim?.canonical_claim_id
    ? `preidr:a10:claim:${claim.canonical_claim_id}`
    : null;

  useEffect(() => {
    const claimId = claim?.canonical_claim_id;
    if (!claimId) return;
    if (storageKey) {
      try {
        const raw = sessionStorage.getItem(storageKey);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && (!parsed.stage || parsed.stage === stage)) {
            setAssessment(parsed);
            return;
          }
        }
      } catch {
        // ignore storage parse errors
      }
    }
    const controller = new AbortController();
    request(`/evidence-readiness/canonical-claims/${claimId}/latest`, {
      signal: controller.signal,
    })
      .then((latest) => {
        if (controller.signal.aborted || !latest) return;
        if (!latest.stage || latest.stage === stage) {
          setAssessment(latest);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [claim?.canonical_claim_id, stage, storageKey, request]);

  function saveAssessment(result) {
    setAssessment(result);
    if (storageKey && result) {
      try {
        sessionStorage.setItem(storageKey, JSON.stringify(result));
      } catch {
        // ignore storage quota errors
      }
    }
  }

  async function runCheck() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const query = new URLSearchParams({ stage });
      const result = await request(`/evidence-readiness/assess/claim/${claim.canonical_claim_id}?${query}`, { method: "POST" });
      saveAssessment(result);
      setStatusFilter("ALL");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function submitReview(itemsToApprove) {
    if (busy || !itemsToApprove.length) return;
    setBusy(true);
    setError("");
    try {
      const existing = (assessment?.findings || [])
        .filter((f) => f.status === "SATISFIED" && f.automated_status === "REQUIRES_REVIEW" && !itemsToApprove.some((item) => item.requirement_code === f.requirement_code))
        .map((f) => ({
          requirement_code: f.requirement_code,
          decision: "SATISFIED",
          source_references: f.reviewed_source_references?.length ? f.reviewed_source_references : f.matched_documents || [],
        }));
      const nextDecisions = itemsToApprove.map((f) => ({
        requirement_code: f.requirement_code,
        decision: "SATISFIED",
        source_references: f.matched_documents || [],
      }));
      const result = await request(`/evidence-readiness/assess/claim/${claim.canonical_claim_id}/review`, {
        method: "POST",
        body: { stage, decisions: [...existing, ...nextDecisions] },
      });
      saveAssessment(result);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  function check(event) {
    event.preventDefault();
    runCheck();
  }

  const total = assessment?.total_requirements || 0;
  const satisfied = assessment?.satisfied_requirements || 0;
  const pct = total > 0 ? Math.round((satisfied / total) * 100) : 0;

  return <section className="queue-panel claim-panel evidence-readiness" aria-labelledby="evidence-readiness-heading">
    <div className="claim-panel-heading">
      <h2 id="evidence-readiness-heading">Evidence readiness</h2>
      <form className="evidence-controls" onSubmit={check}>
        <label htmlFor="evidence-stage" className="evidence-stage-label">Stage</label>
        <select id="evidence-stage" value={stage} disabled={busy} onChange={(event) => {
          setStage(event.target.value);
          setAssessment(null);
          setError("");
        }}>
          {Object.entries(stages).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
        </select>
        <button className="primary-action" type="submit" disabled={busy}>
          {busy ? "Checking…" : assessment ? "Recheck" : "Check readiness"}
        </button>
      </form>
    </div>
    {!assessment && !busy && !error && <p className="evidence-subtitle">Select an IDR stage and click <strong>Check readiness</strong> to see which supporting documents are ready or missing.</p>}
    {busy && <p role="status">Checking linked documents…</p>}
    {error && <p className="error" role="alert">{error}{assessment && " Showing previous result."}</p>}
    {assessment && <div className="evidence-result">
      <div className="evidence-banner" data-readiness={assessment.readiness_status}>
        <div className="evidence-banner-top">
          <div>
            <span className="evidence-status-pill" data-readiness={assessment.readiness_status}>{label(assessment.readiness_status)}</span>
            <strong className="evidence-banner-title">{satisfied} of {total} ready ({pct}%)</strong>
          </div>
          <div className="evidence-banner-actions">
            <span className="evidence-banner-meta">
              {assessment.missing_requirements > 0 && `${assessment.missing_requirements} missing`}
              {assessment.missing_requirements > 0 && assessment.review_required_count > 0 && " · "}
              {assessment.review_required_count > 0 && `${assessment.review_required_count} to review`}
            </span>
            {assessment.review_required_count > 0 && <button type="button" className="primary-action" disabled={busy}
              onClick={() => submitReview(assessment.findings.filter((f) => f.status === "REQUIRES_REVIEW"))}>
              {busy ? "Saving…" : `Confirm all (${assessment.review_required_count})`}
            </button>}
          </div>
        </div>
        <div className="evidence-progress" aria-hidden="true">
          <span style={{ width: `${pct}%` }} />
        </div>
      </div>
      {assessment.findings.length ? (() => {
        const visible = assessment.findings.filter((finding) =>
          statusFilter === "ALL" || finding.status === statusFilter || (statusFilter === "INCOMPLETE" && finding.status === "UNREADABLE"));
        const groups = stage === "INITIATION" ? [
          { title: "Open Negotiation Notice", items: visible.filter((f) => f.requirement_code.startsWith("OPEN_NEGOTIATION_")) },
          { title: "Federal IDR Initiation Notice", items: visible.filter((f) => !f.requirement_code.startsWith("OPEN_NEGOTIATION_")) },
        ].filter((g) => g.items.length > 0) : [{ title: "Checklist", items: visible }];

        return <div className="evidence-groups">
          {groups.map((group) => {
            const groupReady = group.items.filter((i) => i.status === "SATISFIED").length;
            const hasPending = groupReady < group.items.length;
            return <details key={group.title} className="evidence-group" open={hasPending && group.title === groups[0].title ? true : undefined}>
              <summary className="evidence-group-title">
                <span>{group.title}</span>
                <small>{groupReady} of {group.items.length} ready</small>
              </summary>
              <ul className="evidence-checklist">
                {group.items.map((finding) => {
                  const evidence = canUpload.has(finding.status) ? uploadSpecForFinding(finding) : null;
                  const rawRefs = finding.matched_documents?.length ? finding.matched_documents : finding.reviewed_source_references || [];
                  const seen = new Set();
                  const refs = rawRefs.filter((ref) => {
                    const snippet = (ref.source_text || "").trim();
                    if (!snippet || /^LLM_[A-Z_]+$/.test(snippet)) return false;
                    const key = `${ref.document_id}:${ref.page_number || ""}:${snippet.slice(0, 40)}`;
                    if (seen.has(key)) return false;
                    seen.add(key);
                    return true;
                  });
                  return <li key={finding.requirement_code} className="evidence-item" data-status={finding.status}>
                    <div className="evidence-item-main">
                      <details className="evidence-item-details">
                        <summary>
                          <strong>{finding.title}</strong>
                        </summary>
                        <div className="evidence-item-more">
                          <p>{finding.explanation}</p>
                          {finding.cms_source_title && <p>
                            <strong>Rule:</strong> {finding.cms_source_url
                              ? <a href={finding.cms_source_url} target="_blank" rel="noreferrer">{finding.cms_source_title}{finding.cms_source_section ? ` · ${finding.cms_source_section}` : ""}</a>
                              : `${finding.cms_source_title}${finding.cms_source_section ? ` · ${finding.cms_source_section}` : ""}`}
                          </p>}
                          {refs.length > 0 && <ul className="evidence-refs">
                            {refs.map((ref, idx) => <li key={`${ref.document_id}-${idx}`}>
                              {ref.page_number ? `Page ${ref.page_number}` : "Matched document"}
                              {ref.source_text ? ` — “${ref.source_text.slice(0, 110)}${ref.source_text.length > 110 ? "…" : ""}”` : ""}
                            </li>)}
                          </ul>}
                        </div>
                      </details>
                      <div className="evidence-item-right">
                        <span className="evidence-finding-pill" data-status={finding.status}>{label(finding.status)}</span>
                        {finding.status === "REQUIRES_REVIEW" && <button type="button" className="evidence-approve-btn" disabled={busy}
                          onClick={() => submitReview([finding])}>Confirm</button>}
                        {evidence && <button type="button" className="claim-upload-button" disabled={busy}
                          onClick={() => onUploadDocument({ ...evidence, onUploaded: () => runCheck() })}>Upload</button>}
                      </div>
                    </div>
                  </li>;
                })}
              </ul>
            </details>;
          })}
        </div>;
      })() : <p>No checklist items were returned.</p>}
    </div>}
  </section>;
}
