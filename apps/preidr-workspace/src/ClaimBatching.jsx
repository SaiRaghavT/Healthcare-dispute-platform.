import React, { useEffect, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";

const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
const shortDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const formatDate = (value) => value ? shortDate.format(new Date(value)) : "Unavailable";

const pathwayNames = {
  SINGLE_PATIENT_ENCOUNTER: "Single patient encounter",
  SAME_OR_COMPARABLE_SERVICE_CODE: "Same or comparable service code",
  SPECIALTY_SPECIFIC_CPT_RANGE: "Specialty-specific CPT range",
  UNRESOLVED: "Unresolved",
  INELIGIBLE: "Ineligible",
};

const reviewLabels = {
  PENDING: "Pending review",
  APPROVED: "Approved",
  REJECTED: "Rejected",
  REGENERATION_REQUESTED: "Regeneration requested",
};

export default function ClaimBatching({ claim, organizationId, payer, request }) {
  const [peers, setPeers] = useState(null);
  const [assessments, setAssessments] = useState(null);
  const [selectedIds, setSelectedIds] = useState([]);
  const [search, setSearch] = useState("");
  const [notes, setNotes] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const currentId = claim.canonical_claim_id;
  const currentCodes = new Set((claim.lines || []).map((line) => line.service_code).filter(Boolean));
  const currentDosMs = claim.date_of_service ? Date.parse(claim.date_of_service) : NaN;

  function isSuggestedPeer(item) {
    const samePayer = Boolean(item.payer_organization_id && item.payer_organization_id === claim.payer_organization_id);
    if (!samePayer) return false;
    const itemDosMs = item.date_of_service ? Date.parse(item.date_of_service) : NaN;
    const withinWindow = Number.isFinite(currentDosMs) && Number.isFinite(itemDosMs)
      && Math.abs(itemDosMs - currentDosMs) <= 45 * 86_400_000;
    const sharesCode = (item.lines || []).some((line) => currentCodes.has(line.service_code));
    return withinWindow || sharesCode;
  }

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");
    Promise.all([
      request(`/registered-claims?provider_organization_id=${encodeURIComponent(organizationId)}&limit=100&remittance_first=true`, { signal }),
      request("/batching", { signal }),
    ]).then(([registered, history]) => {
      if (signal.aborted) return;
      const items = (registered?.items || []).filter((item) => item.canonical_claim_id !== currentId);
      setPeers(items);
      const relevant = (history || []).filter((item) =>
        item.candidate_selections?.some((sel) => sel.canonical_claim_id === currentId)
        || item.proposed_batches?.some((batch) => batch.claim_ids?.includes(currentId))
      );
      setAssessments(relevant);
    }).catch((failure) => {
      if (!signal.aborted) setError(failure.message);
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [currentId, organizationId, request]);

  const latest = assessments?.[0] || null;
  const claimLabelById = new Map([[currentId, formatClaimId(claim.external_claim_id || claim.source_claim_id) || currentId]]);
  (peers || []).forEach((item) => {
    claimLabelById.set(item.canonical_claim_id, formatClaimId(item.external_claim_id || item.source_claim_id) || item.canonical_claim_id);
  });

  function togglePeer(id) {
    setSelectedIds((previous) => previous.includes(id) ? previous.filter((item) => item !== id) : [...previous, id]);
  }

  async function runBatching(event) {
    event.preventDefault();
    if (busy || selectedIds.length < 1) return;
    setBusy(true);
    setError("");
    try {
      const candidates = [currentId, ...selectedIds].map((canonical_claim_id) => ({ canonical_claim_id }));
      const saved = await request("/batching/assess", {
        method: "POST",
        body: { candidates },
      });
      setAssessments((previous) => [saved, ...(previous || []).filter((item) => item.assessment_id !== saved.assessment_id)]);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function submitReview(reviewerDecision) {
    if (busy || !latest) return;
    setBusy(true);
    setError("");
    try {
      const updated = await request(`/batching/${latest.assessment_id}/review`, {
        method: "POST",
        body: {
          reviewer_decision: reviewerDecision,
          reviewer_notes: notes.trim() || null,
        },
      });
      setAssessments((previous) => (previous || []).map((item) => item.assessment_id === updated.assessment_id ? updated : item));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const filteredPeers = (peers || []).filter((item) => {
    if (!search.trim()) return true;
    const term = search.trim().toLowerCase();
    const idText = (formatClaimId(item.external_claim_id || item.source_claim_id) || item.canonical_claim_id).toLowerCase();
    const resolvedPayer = item.payer_organization_id === claim.payer_organization_id && payer
      ? payer
      : item.payer_name || item.payer_organization_id || "";
    return idText.includes(term) || resolvedPayer.toLowerCase().includes(term);
  });

  const suggestedPeers = (peers || []).filter(isSuggestedPeer);
  const sortedPeers = [...filteredPeers].sort((a, b) => Number(isSuggestedPeer(b)) - Number(isSuggestedPeer(a)));

  const canApprove = Boolean(
    latest
    && latest.proposed_batches?.length > 0
    && latest.proposed_batches.every((group) => group.status === "ELIGIBLE")
    && latest.human_review_status === "PENDING"
  );

  return <section className="queue-panel claim-panel batching-panel" aria-labelledby="batching-heading">
    <div className="claim-panel-heading">
      <div>
        <h2 id="batching-heading">Batching intelligence</h2>
        <p className="evidence-subtitle">Select 1 or more claims to test whether they can be batched into one Federal IDR dispute.</p>
      </div>
      {latest && <span className="evidence-status-pill" data-batch-review={latest.human_review_status}>
        {reviewLabels[latest.human_review_status] || label(latest.human_review_status)}
      </span>}
    </div>

    {loading && <p role="status">Loading candidate claims and saved batch assessments…</p>}
    {error && <p className="error" role="alert">{error}</p>}

    <form className="batching-selector" onSubmit={runBatching}>
      <div className="batching-selector-head">
        <strong>Compare {formatClaimId(claim.external_claim_id || claim.source_claim_id) || currentId} with:</strong>
        <div className="batching-selector-tools">
          {selectedIds.length > 0 && <button type="button" className="text-action" disabled={busy}
            onClick={() => setSelectedIds([])}>
            Clear ({selectedIds.length})
          </button>}
          {suggestedPeers.length > 0 && <button type="button" className="text-action" disabled={busy}
            onClick={() => setSelectedIds(suggestedPeers.map((item) => item.canonical_claim_id))}>
            Select suggested ({suggestedPeers.length})
          </button>}
          <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
            placeholder="Filter claims by ID or payer…" aria-label="Filter candidate claims" />
        </div>
      </div>
      {peers && sortedPeers.length > 0 ? <div className="batching-candidates" role="group" aria-label="Candidate claims">
        {sortedPeers.map((item) => {
          const checked = selectedIds.includes(item.canonical_claim_id);
          const samePayer = item.payer_organization_id && item.payer_organization_id === claim.payer_organization_id;
          const suggested = isSuggestedPeer(item);
          const peerPayer = samePayer && payer ? payer : item.payer_name || item.payer_organization_id || "Payer unavailable";
          return <label key={item.canonical_claim_id} className="batching-candidate" data-selected={checked || undefined}>
            <input type="checkbox" checked={checked} disabled={busy} onChange={() => togglePeer(item.canonical_claim_id)} />
            <span>
              <strong>{formatClaimId(item.external_claim_id || item.source_claim_id) || item.canonical_claim_id}</strong>
              <small>{peerPayer} · {formatDate(item.date_of_service)}</small>
            </span>
            {suggested ? <span className="evidence-tag" data-kind="suggested">Suggested</span>
              : samePayer && <span className="evidence-tag">Same payer</span>}
          </label>;
        })}
      </div> : !loading && <p className="evidence-subtitle">No other registered claims match this filter.</p>}
      <div className="batching-actions">
        <span className="evidence-banner-meta">
          {selectedIds.length === 0 ? "Select at least 1 other claim to evaluate batching." : `${selectedIds.length + 1} claims selected`}
        </span>
        <button type="submit" className="primary-action" disabled={busy || selectedIds.length < 1}>
          {busy ? "Evaluating…" : latest ? "Re-evaluate batch" : "Check batch eligibility"}
        </button>
      </div>
    </form>

    {latest && <div className="batching-results">
      <div className="evidence-banner" data-batch-review={latest.human_review_status}>
        <div className="evidence-banner-top">
          <div>
            <strong>{latest.proposed_batches.length} proposed {latest.proposed_batches.length === 1 ? "batch" : "batches"}</strong>
            <span className="evidence-banner-meta">
              {latest.total_claims_evaluated} claims · {latest.total_lines_evaluated} service lines · {label(latest.governing_framework)}
            </span>
          </div>
          <small className="evidence-banner-meta">{formatDate(latest.created_at)}</small>
        </div>
      </div>

      {latest.proposed_batches.map((group) => <article key={group.proposed_batch_id} className="batching-card" data-status={group.status}>
        <div className="batching-card-head">
          <div>
            <strong>Batch #{group.group_index + 1} · {pathwayNames[group.similarity_pathway] || label(group.similarity_pathway)}</strong>
            {group.specialty_family && group.specialty_family !== "NONE" && <span className="evidence-tag">{label(group.specialty_family)}</span>}
          </div>
          <span className="evidence-finding-pill" data-batch-status={group.status}>{label(group.status)}</span>
        </div>
        <dl className="batching-meta-grid">
          <div>
            <dt>Claims ({group.claim_ids.length})</dt>
            <dd className="batching-claim-chips">
              {group.claim_ids.map((id) => (
                <span key={id} className="batching-claim-chip">{claimLabelById.get(id) || id}</span>
              ))}
            </dd>
          </div>
          <div><dt>Line items</dt><dd>{group.qualified_line_item_count}</dd></div>
          <div>
            <dt>Service window</dt>
            <dd>
              {group.earliest_service_date === group.latest_service_date
                ? formatDate(group.earliest_service_date)
                : `${formatDate(group.earliest_service_date)} – ${formatDate(group.latest_service_date)}`}
              {" "}
              <span className="evidence-banner-meta">
                ({group.service_date_interval_business_days} {group.service_date_interval_business_days === 1 ? "business day" : "business days"})
              </span>
            </dd>
          </div>
          <div><dt>Batching rule</dt><dd className="batching-rule-code">{group.governing_rule_id}</dd></div>
        </dl>
        {group.ai_explanation && <div className="batching-suggestion-box" data-status={group.status}>
          <small>{latest.llm_metadata?.used_ollama ? `AI summary (${latest.llm_metadata.model || "llama3.2"})` : "✓ Why these claims qualify"}</small>
          <p className="batching-explanation">
            {(() => {
              const raw = payer && claim.payer_organization_id
                ? group.ai_explanation.replaceAll(claim.payer_organization_id, payer)
                : group.ai_explanation;
              if (!latest.llm_metadata?.used_ollama && raw.startsWith("Deterministic fallback grouped")) {
                const days = group.service_date_interval_business_days;
                return `Grouped ${group.claim_ids.length} claims under ${pathwayNames[group.similarity_pathway] || label(group.similarity_pathway)} — same payer (${payer || "matched payer"}), matching service code, and within ${days} ${days === 1 ? "business day" : "business days"}.`;
              }
              return raw;
            })()}
          </p>
        </div>}
        {group.unresolved_criteria?.length > 0 && <ul className="batching-issues">
          {group.unresolved_criteria.map((item, idx) => <li key={idx}>{item}</li>)}
        </ul>}
        {group.failed_criteria.length > 0 && <ul className="batching-issues">
          {group.failed_criteria.map((item, idx) => <li key={idx}>{item}</li>)}
        </ul>}
        {group.validation_checks.length > 0 && <details className="cf-service-details">
          <summary>
            <span>Validation checks</span>
            <span className="evidence-status-pill">
              {group.validation_checks.filter((c) => c.passed).length}/{group.validation_checks.length} passed
            </span>
          </summary>
          <ul className="batching-checks">
            {group.validation_checks.map((check, idx) => <li key={idx} data-passed={check.passed}>
              <div className="batching-check-row">
                <strong>{check.passed ? "✓" : "✕"} {check.check_name}</strong>
                {check.statutory_citation && <small>{check.statutory_citation}</small>}
              </div>
              <p className="batching-check-detail">{check.details}</p>
            </li>)}
          </ul>
        </details>}
      </article>)}

      {latest.incompatible_claims.length > 0 && <div className="evidence-callout">
        <strong>Incompatible claims ({latest.incompatible_claims.length})</strong>
        <ul>{latest.incompatible_claims.map((item) => <li key={item.claim_id}>
          <strong>{claimLabelById.get(item.claim_id) || item.claim_id}</strong>: {item.reason} <small>({item.statutory_violation})</small>
        </li>)}</ul>
      </div>}

      {latest.unresolved_claims.length > 0 && <div className="evidence-callout">
        <strong>Unresolved claims ({latest.unresolved_claims.length})</strong>
        <ul>{latest.unresolved_claims.map((item) => <li key={item.claim_id}>
          <strong>{claimLabelById.get(item.claim_id) || item.claim_id}</strong>: {item.reason}
          {item.required_action && <small> · {item.required_action}</small>}
        </li>)}</ul>
      </div>}

      {canApprove && <div className="batching-review">
        <input type="text" value={notes} onChange={(event) => setNotes(event.target.value)}
          placeholder="Optional reviewer notes…" aria-label="Reviewer notes" />
        <div className="batching-review-btns">
          <button type="button" className="primary-action" disabled={busy} onClick={() => submitReview("APPROVED")}>Approve batch</button>
          <button type="button" className="text-action" disabled={busy} onClick={() => submitReview("REGENERATION_REQUESTED")}>Request regeneration</button>
          <button type="button" className="text-action" disabled={busy} onClick={() => submitReview("REJECTED")}>Reject</button>
        </div>
      </div>}
    </div>}
  </section>;
}
