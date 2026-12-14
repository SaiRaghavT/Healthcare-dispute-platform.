import React, { useEffect, useState } from "react";
import { formatClaimId, formatDocName } from "./claimDisplay.js";

const label = (value) =>
  value
    ? String(value)
      .toLowerCase()
      .replaceAll("_", " ")
      .replace(/\beob\b/gi, "EOB")
      .replace(/\bidr\b/gi, "IDR")
      .replace(/^./, (first) => first.toUpperCase())
    : "Unavailable";

const shortDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
const shortDateTime = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

function money(value, currency = "USD") {
  const num = Number(value);
  if (!Number.isFinite(num)) return "Unavailable";
  return /^[A-Z]{3}$/.test(currency || "")
    ? new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      currencyDisplay: "code",
    }).format(num)
    : String(value);
}

function formatDate(value) {
  if (!value) return "Unavailable";
  const parsed = new Date(
    String(value).length === 10 ? `${value}T00:00:00` : value
  );
  return Number.isNaN(parsed.getTime()) ? String(value) : shortDate.format(parsed);
}

function shortHash(value, length = 12) {
  if (!value) return "Unavailable";
  return `${String(value).slice(0, length)}…`;
}

function findClaimBatch(assessments, claimId) {
  const withClaim = (assessments || []).filter((item) =>
    item.proposed_batches?.some(
      (batch) => batch.status === "ELIGIBLE" && batch.claim_ids?.includes(claimId)
    )
  );
  const preferred =
    withClaim.find((item) => item.human_review_status === "APPROVED") ||
    withClaim[0] ||
    null;
  if (!preferred) return null;
  return (
    preferred.proposed_batches.find(
      (item) => item.status === "ELIGIBLE" && item.claim_ids?.includes(claimId)
    ) || null
  );
}

export default function ClaimIdrPreparation({
  claim,
  organizationId,
  request,
  onUploadDocument,
  documentRevision = 0,
}) {
  const [upstream, setUpstream] = useState({
    a12: null,
    a05: null,
    a06: null,
    a10: null,
  });
  const [docs, setDocs] = useState([]);
  const [selectedDocIds, setSelectedDocIds] = useState([]);
  const [saved, setSaved] = useState(null);
  const [checklistConfirmed, setChecklistConfirmed] = useState(false);
  const [bundleSha, setBundleSha] = useState("");
  const [exhibitsExpanded, setExhibitsExpanded] = useState(true);
  const [claimLabels, setClaimLabels] = useState({});
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const currentId = claim.canonical_claim_id;
  const disputeId = claim.linked_dispute_id;
  const storageKey = currentId ? `preidr:a15:${currentId}` : null;

  useEffect(() => {
    if (!currentId) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError("");

    let a12Ref = null;
    try {
      const rawA12 = sessionStorage.getItem(`preidr:a12:claim:${currentId}`);
      if (rawA12) a12Ref = JSON.parse(rawA12);
    } catch {
      a12Ref = null;
    }

    let a10Ref = null;
    try {
      const rawA10 = sessionStorage.getItem(`preidr:a10:claim:${currentId}`);
      if (rawA10) a10Ref = JSON.parse(rawA10);
    } catch {
      a10Ref = null;
    }

    (async () => {
      const batchHistory = await request("/batching", { signal }).catch(() => []);
      if (signal.aborted) return;
      const foundBatch = findClaimBatch(batchHistory, currentId);

      const keysToTry = [];
      if (foundBatch?.proposed_batch_id) {
        keysToTry.push(`preidr:a12:batch:${foundBatch.proposed_batch_id}`);
      }
      keysToTry.push(`preidr:a12:claim:${currentId}`);

      let a12 = null;
      for (const key of keysToTry) {
        try {
          const raw = sessionStorage.getItem(key);
          if (!raw) continue;
          const ref = JSON.parse(raw);
          if (ref?.consolidation_id && ref?.version) {
            a12 = await request(
              `/financial-analysis/runs/${ref.consolidation_id}/versions/${ref.version}`,
              { signal }
            ).catch(() => null);
            if (a12) break;
          }
        } catch {
          // ignore parse error
        }
      }
      if (signal.aborted) return;

      const batchClaimIds =
        a12?.result?.claims?.map((c) => c.reference?.claim_id).filter(Boolean) ||
        [currentId];
      const anchorClaimId = batchClaimIds[0] || currentId;

      const orgId =
        organizationId ||
        claim?.provider_organization_id ||
        claim?.organization_id;

      const [a05, a06, a10, registered, claimDocsLists] = await Promise.all([
        request(`/federal-idr/canonical-claims/${anchorClaimId}/latest`, {
          signal,
        }).catch(() => null),
        request(
          `/deadline-intelligence/claims/${anchorClaimId}/assessments?limit=1`,
          { signal }
        )
          .then((list) => list?.[0] || null)
          .catch(() => null),
        a10Ref?.assessment_id
          ? Promise.resolve(a10Ref)
          : request(
            `/evidence-readiness/canonical-claims/${currentId}/latest`,
            { signal }
          ).catch(() => null),
        orgId
          ? request(
            `/registered-claims?provider_organization_id=${encodeURIComponent(
              orgId
            )}&limit=100&remittance_first=true`,
            { signal }
          ).catch(() => ({ items: [] }))
          : Promise.resolve({ items: [] }),
        Promise.all(
          batchClaimIds.map((cid) =>
            request(`/documents/claim/${cid}`, { signal }).catch(() => [])
          )
        ),
      ]);
      if (signal.aborted) return;

      const claimLabelMap = {
        [currentId]:
          formatClaimId(claim?.external_claim_id || claim?.source_claim_id) ||
          currentId,
      };
      (registered?.items || []).forEach((item) => {
        if (item?.canonical_claim_id) {
          claimLabelMap[item.canonical_claim_id] =
            formatClaimId(item.external_claim_id || item.source_claim_id) ||
            item.canonical_claim_id;
        }
      });

      setUpstream({ a12, a05, a06, a10 });
      setClaimLabels(claimLabelMap);
      const seenDocIds = new Set();
      const mergedDocs = [];
      claimDocsLists.forEach((claimDocs, idx) => {
        const cid = batchClaimIds[idx];
        const cLabel = claimLabelMap[cid] || cid;
        const items = Array.isArray(claimDocs)
          ? claimDocs
          : claimDocs?.documents || claimDocs?.items || [];
        for (const doc of items) {
          if (doc?.document_id && !seenDocIds.has(doc.document_id)) {
            seenDocIds.add(doc.document_id);
            mergedDocs.push({
              ...doc,
              _claimId: cid,
              _claimLabel: cLabel,
            });
          }
        }
      });
      setDocs(mergedDocs);
      setSelectedDocIds(
        mergedDocs
          .filter((d) => d.document_id && d.content_sha256)
          .map((d) => d.document_id)
      );
    })().finally(() => {
      if (!signal.aborted) setLoading(false);
    });

    return () => controller.abort();
  }, [currentId, organizationId, request, documentRevision]);

  useEffect(() => {
    setSaved(null);
    setBundleSha("");
    setChecklistConfirmed(false);
    setExhibitsExpanded(true);
  }, [storageKey]);

  const missingPrereqs = [];
  if (!upstream.a12?.consolidation_id) {
    missingPrereqs.push(
      "Single-claim Consolidated Financials (run 'This claim only' in Stage 4)"
    );
  }
  if (!upstream.a05?.determination_id) {
    missingPrereqs.push("Federal IDR Eligibility (Stage 3)");
  }
  if (!upstream.a06?.assessment_id) {
    missingPrereqs.push("Deadline Intelligence (Stage 3)");
  }
  const ready = missingPrereqs.length === 0;

  function toggleExhibit(docId) {
    setSelectedDocIds((prev) =>
      prev.includes(docId)
        ? prev.filter((id) => id !== docId)
        : [...prev, docId]
    );
  }

  async function prepareDraft(event, { autoSelectExhibits = false } = {}) {
    event?.preventDefault();
    if (busy || !ready) return;
    const effectiveSelectedIds =
      autoSelectExhibits && selectedDocIds.length === 0
        ? docs
          .filter((d) => d.document_id && d.content_sha256)
          .map((d) => d.document_id)
        : selectedDocIds;
    if (autoSelectExhibits && selectedDocIds.length === 0) {
      setSelectedDocIds(effectiveSelectedIds);
    }
    const exhibits = docs
      .filter(
        (doc) =>
          effectiveSelectedIds.includes(doc.document_id) && doc.content_sha256
      )
      .map((doc) => ({
        document_id: doc.document_id,
        document_version: doc.current_version_number || doc.version_number || 1,
        sha256: doc.content_sha256,
      }));
    if (exhibits.length === 0) {
      setError("Select at least one verified exhibit before preparing the draft.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      let a10Assessment = upstream.a10;
      if (!a10Assessment?.assessment_id) {
        a10Assessment = await request(
          `/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`,
          { method: "POST" }
        );
        setUpstream((prev) => ({ ...prev, a10: a10Assessment }));
        try {
          sessionStorage.setItem(
            `preidr:a10:claim:${currentId}`,
            JSON.stringify(a10Assessment)
          );
        } catch {
          // ignore storage errors
        }
      }
      const body = {
        dispute_id: disputeId || null,
        consolidation_id: upstream.a12.consolidation_id,
        consolidation_version: upstream.a12.version,
        eligibility_determination_id: upstream.a05.determination_id,
        deadline_assessment_id: upstream.a06.assessment_id,
        evidence_assessment_id: a10Assessment?.assessment_id || null,
        exhibits,
      };
      const path = saved
        ? `/idr-preparation/packages/${saved.package_id}/versions`
        : "/idr-preparation/packages";
      const payload = saved ? { ...body, expected_version: saved.version } : body;
      const result = await request(path, { method: "POST", body: payload });
      setSaved(result);
      setChecklistConfirmed(false);
      setExhibitsExpanded(false);
      if (storageKey && result?.package_id && result?.version) {
        sessionStorage.setItem(
          storageKey,
          JSON.stringify({
            package_id: result.package_id,
            version: result.version,
          })
        );
      }
      setNotice(
        saved
          ? `Draft updated to v${result.version}.`
          : `IDR draft package v${result.version} prepared.`
      );
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function runEvidenceReadiness() {
    if (busy || !currentId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const a10Result = await request(
        `/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`,
        { method: "POST" }
      );
      setUpstream((prev) => ({ ...prev, a10: a10Result }));
      try {
        sessionStorage.setItem(`preidr:a10:claim:${currentId}`, JSON.stringify(a10Result));
      } catch {
        // ignore storage errors
      }
      setNotice(
        saved
          ? "Evidence readiness check completed. Click Update draft version to include it."
          : "Evidence readiness check completed."
      );
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function confirmEvidenceReviews() {
    if (busy || !currentId || !upstream.a10?.findings?.length) return;
    const itemsToApprove = upstream.a10.findings.filter(
      (f) => f.status === "REQUIRES_REVIEW"
    );
    if (!itemsToApprove.length) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const existing = upstream.a10.findings
        .filter(
          (f) =>
            f.status === "SATISFIED" &&
            f.automated_status === "REQUIRES_REVIEW" &&
            !itemsToApprove.some(
              (item) => item.requirement_code === f.requirement_code
            )
        )
        .map((f) => ({
          requirement_code: f.requirement_code,
          decision: "SATISFIED",
          source_references: f.reviewed_source_references?.length
            ? f.reviewed_source_references
            : f.matched_documents || [],
        }));
      const nextDecisions = itemsToApprove.map((f) => ({
        requirement_code: f.requirement_code,
        decision: "SATISFIED",
        source_references: f.matched_documents || [],
      }));
      const result = await request(
        `/evidence-readiness/assess/claim/${currentId}/review`,
        {
          method: "POST",
          body: {
            stage: upstream.a10.stage || "INITIATION",
            decisions: [...existing, ...nextDecisions],
          },
        }
      );
      setUpstream((prev) => ({ ...prev, a10: result }));
      try {
        sessionStorage.setItem(`preidr:a10:claim:${currentId}`, JSON.stringify(result));
      } catch {
        // ignore storage errors
      }
      setNotice(
        saved
          ? `Confirmed ${itemsToApprove.length} evidence checks. Click Update draft version to include them.`
          : `Confirmed ${itemsToApprove.length} evidence checks.`
      );
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function signOff() {
    if (busy || !saved || !checklistConfirmed) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await request(
        `/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/sign-off`,
        {
          method: "POST",
          body: {
            manifest_sha256: saved.manifest_sha256,
            complete_checklist_and_exhibits_reviewed: true,
          },
        }
      );
      setSaved(result);
      setNotice("Package signed off and approved for export.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function exportZip() {
    if (busy || !saved) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await fetch(
        `/api/v1/provider-preidr/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/export`,
        { credentials: "include" }
      );
      if (!res.ok) {
        const text = await res.text();
        throw new Error(text || `Export failed (${res.status})`);
      }
      const checksum = res.headers.get("X-A15-Bundle-SHA256") || "";
      if (checksum) setBundleSha(checksum);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `idr-package-${saved.package_id}-v${saved.version}.zip`;
      link.click();
      URL.revokeObjectURL(url);
      setNotice(
        checksum
          ? `IDR ZIP downloaded (SHA-256: ${shortHash(checksum)}).`
          : "IDR ZIP downloaded."
      );
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function recordHandoff(event) {
    event.preventDefault();
    if (busy || !saved || !bundleSha.trim()) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await request(
        `/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/handoff`,
        {
          method: "POST",
          body: { bundle_sha256: bundleSha.trim() },
        }
      );
      setSaved(result);
      setNotice("Manual CRM handoff recorded.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const manifest = saved?.draft?.manifest;
  const deficiencies = saved?.draft?.unresolved_deficiencies || [];
  const manifestClaims = manifest
    ? manifest.batch_claims?.length
      ? manifest.batch_claims
      : [manifest.claim_financials].filter(Boolean)
    : [];
  const manifestBilled = manifestClaims.reduce(
    (sum, item) => sum + Number(item?.billed || 0),
    0
  );
  const manifestUnderpayment = manifestClaims.reduce(
    (sum, item) => sum + Number(item?.potential_underpayment || 0),
    0
  );

  const a12ClaimCount = upstream.a12?.result?.claims?.length || 0;

  const a12Exposure =
    upstream.a12?.result?.total_underpayment_exposure ??
    upstream.a12?.total_potential_underpayment ??
    upstream.a12?.totals?.potential_underpayment ??
    upstream.a12?.claims?.[0]?.potential_underpayment;

  const idrMilestone = upstream.a06?.milestones?.find(
    (m) => m.stage === "IDR_INITIATION"
  );
  const filingStart =
    upstream.a06?.filing_window_start ||
    upstream.a06?.open_negotiation_start ||
    idrMilestone?.window_start ||
    idrMilestone?.start_date;
  const filingEnd =
    upstream.a06?.filing_window_end ||
    upstream.a06?.idr_filing_deadline ||
    idrMilestone?.due_date ||
    upstream.a06?.next_deadline_date;
  const filingWindowText = !upstream.a06?.assessment_id
    ? "Complete Stage 3 deadlines"
    : filingStart && filingEnd
      ? `${formatDate(filingStart)} – ${formatDate(filingEnd)}`
      : filingEnd
        ? `Due ${formatDate(filingEnd)}`
        : label(upstream.a06?.next_deadline_name || "Assessment saved");

  const eligibilityRaw =
    upstream.a05?.eligibility_status ||
    upstream.a05?.pathway ||
    "Federal IDR verified";
  const eligibilityText = String(eligibilityRaw)
    .replaceAll("_", " ")
    .replace(/\bidr\b/gi, "IDR")
    .replace(/^./, (c) => c.toUpperCase());

  const a10Status = upstream.a10?.readiness_status || upstream.a10?.overall_status;
  const a10MissingCount = Number(upstream.a10?.missing_requirements || 0);
  const a10ReviewCount = Number(upstream.a10?.review_required_count || 0);
  const a10UnmetTitles = (upstream.a10?.findings || [])
    .filter((f) => f.status && f.status !== "SATISFIED")
    .map((f) => f.title)
    .filter(Boolean);
  const a10IsReady = a10Status === "READY";
  const a10NeedsAction = Boolean(upstream.a10?.assessment_id) && !a10IsReady;
  const a10SummaryParts = [];
  if (a10MissingCount > 0) a10SummaryParts.push(`${a10MissingCount} missing`);
  if (a10ReviewCount > 0) a10SummaryParts.push(`${a10ReviewCount} needs review`);
  const a10SummaryText = a10IsReady
    ? "All initiation evidence satisfied"
    : a10UnmetTitles.length > 0
      ? `${a10SummaryParts.length ? `${a10SummaryParts.join(" · ")}: ` : ""}${a10UnmetTitles.slice(0, 2).join(", ")}${a10UnmetTitles.length > 2 ? ` +${a10UnmetTitles.length - 2} more` : ""}`
      : a10SummaryParts.join(" · ") || label(a10Status || "Initiation check saved");

  const steps = [
    {
      num: 1,
      title: "Inputs Ready",
      targetId: "idr-step-inputs",
      state: ready ? "done" : "current",
    },
    {
      num: 2,
      title: "Exhibits & Draft",
      targetId: "idr-step-exhibits",
      state: manifest ? "done" : ready ? "current" : "pending",
    },
    {
      num: 3,
      title: "Sign-off",
      targetId: "idr-step-signoff",
      state: saved?.sign_off ? "done" : manifest ? "current" : "pending",
    },
    {
      num: 4,
      title: "Export & Handoff",
      targetId: "idr-step-signoff",
      state: saved?.handoff ? "done" : saved?.sign_off ? "current" : "pending",
    },
  ];

  function scrollToSection(id) {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  return (
    <section
      className="queue-panel claim-panel idr-prep-panel"
      aria-labelledby="idr-prep-heading"
    >
      <div className="claim-panel-heading">
        <div>
          <h2 id="idr-prep-heading">IDR Preparation</h2>
          <p className="evidence-subtitle">
            Bundle verified claim financials, eligibility, filing deadlines, and
            exhibits into a signed Federal IDR submission package.
          </p>
        </div>
        {saved && (
          <div className="evidence-banner-actions">
            <span className="evidence-status-pill">v{saved.version}</span>
            <span
              className="evidence-finding-pill"
              data-batch-status={saved.status}
            >
              {label(saved.status)}
            </span>
          </div>
        )}
      </div>

      <ol className="idr-stepper" aria-label="IDR preparation progress">
        {steps.map((step) => (
          <li key={step.num} className="idr-step" data-step-state={step.state}>
            <button
              type="button"
              className="idr-step-btn"
              onClick={() => scrollToSection(step.targetId)}
            >
              <span className="idr-step-num" aria-hidden="true">
                {step.state === "done" ? "✓" : step.num}
              </span>
              <span className="idr-step-label">{step.title}</span>
            </button>
          </li>
        ))}
      </ol>

      {loading && (
        <p role="status">
          Loading eligibility, filing deadlines, financials, and claim exhibits…
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="idr-notice" role="status">
          {notice}
        </p>
      )}

      {!loading && !manifest && (
        <div
          id="idr-step-inputs"
          className="idr-readiness-grid"
          aria-label="Upstream readiness"
        >
          <div
            className="idr-readiness-card"
            data-ready={Boolean(upstream.a05?.determination_id)}
          >
            <div className="idr-readiness-head">
              <span className="idr-readiness-title">Federal Eligibility</span>
              <span className="idr-readiness-badge">
                {upstream.a05?.determination_id ? "Ready" : "Missing"}
              </span>
            </div>
            <strong className="idr-readiness-value">
              {upstream.a05?.determination_id ? "Federal IDR" : "Not verified"}
            </strong>
            <span className="idr-readiness-sub">
              {upstream.a05?.determination_id
                ? eligibilityText
                : "Complete Stage 3 eligibility"}
            </span>
          </div>

          <div
            className="idr-readiness-card"
            data-ready={Boolean(upstream.a06?.assessment_id)}
          >
            <div className="idr-readiness-head">
              <span className="idr-readiness-title">Filing Window</span>
              <span className="idr-readiness-badge">
                {upstream.a06?.assessment_id ? "Ready" : "Missing"}
              </span>
            </div>
            <strong className="idr-readiness-value">
              {upstream.a06?.assessment_id ? filingWindowText : "Not checked"}
            </strong>
            <span className="idr-readiness-sub">
              {upstream.a06?.assessment_id
                ? "Statutory deadline verified"
                : "Complete Stage 3 deadlines"}
            </span>
          </div>

          <div
            className="idr-readiness-card"
            data-ready={Boolean(upstream.a12?.consolidation_id)}
          >
            <div className="idr-readiness-head">
              <span className="idr-readiness-title">Claim Financials</span>
              <span className="idr-readiness-badge">
                {upstream.a12?.consolidation_id ? "Ready" : "Missing"}
              </span>
            </div>
            <strong className="idr-readiness-value">
              {upstream.a12?.consolidation_id
                ? a12Exposure != null
                  ? money(a12Exposure)
                  : `Version ${upstream.a12.version}`
                : "Not run"}
            </strong>
            <span className="idr-readiness-sub">
              {upstream.a12?.consolidation_id
                ? `Underpayment · ${a12ClaimCount > 1
                  ? `Batch (${a12ClaimCount} claims)`
                  : "Single claim"
                } v${upstream.a12.version}`
                : "Run Consolidated Financials in Stage 4"}
            </span>
          </div>

          <div
            className="idr-readiness-card"
            data-ready={a10IsReady}
            data-warn={a10NeedsAction || undefined}
            data-optional={!upstream.a10?.assessment_id ? "true" : undefined}
          >
            <div className="idr-readiness-head">
              <span className="idr-readiness-title">Evidence Check</span>
              <span className="idr-readiness-badge">
                {!upstream.a10?.assessment_id
                  ? "Not run"
                  : a10IsReady
                    ? "Ready"
                    : label(a10Status || "Action needed")}
              </span>
            </div>
            {upstream.a10?.assessment_id ? (
              <>
                <strong className="idr-readiness-value">
                  {a10IsReady ? "Satisfied" : label(a10Status || "Needs review")}
                </strong>
                <span className="idr-readiness-sub">{a10SummaryText}</span>
                {a10NeedsAction && (
                  <div className="idr-readiness-action">
                    {a10ReviewCount > 0 && (
                      <button
                        type="button"
                        className="text-action"
                        disabled={busy}
                        onClick={confirmEvidenceReviews}
                      >
                        Confirm all ({a10ReviewCount})
                      </button>
                    )}
                    <button
                      type="button"
                      className="text-action"
                      disabled={busy}
                      onClick={runEvidenceReadiness}
                    >
                      Re-run check
                    </button>
                  </div>
                )}
              </>
            ) : (
              <>
                <strong className="idr-readiness-value">Pending</strong>
                <div className="idr-readiness-action">
                  <button
                    type="button"
                    className="text-action"
                    disabled={busy}
                    onClick={runEvidenceReadiness}
                  >
                    Run Evidence Check
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {!loading && !ready && (
        <div className="evidence-callout">
          <strong>Required inputs missing before preparing IDR package</strong>
          <ul>
            {missingPrereqs.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {!loading && ready && (
        <div id="idr-step-exhibits" className="idr-section-card">
          <form onSubmit={prepareDraft}>
            <div className="idr-section-head">
              <div>
                <h3>Exhibits & Package Draft</h3>
                <p className="evidence-subtitle">
                  {manifest && !exhibitsExpanded
                    ? `${selectedDocIds.length} verified exhibits locked across ${Object.keys(
                      docs.reduce((g, d) => {
                        g[d._claimLabel || "claim"] = true;
                        return g;
                      }, {})
                    ).length
                    } claim(s).`
                    : `Select verified documents to include in the submission manifest (${selectedDocIds.length} of ${docs.length} selected).`}
                </p>
              </div>
              <div style={{ display: "flex", gap: "0.65rem", alignItems: "center", flexWrap: "wrap" }}>
                {manifest && (
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => setExhibitsExpanded((prev) => !prev)}
                  >
                    {exhibitsExpanded ? "Collapse" : "Edit exhibits"}
                  </button>
                )}
                {onUploadDocument && (exhibitsExpanded || !manifest) && (
                  <button
                    type="button"
                    className="claim-upload-button"
                    disabled={busy}
                    onClick={() =>
                      onUploadDocument({
                        title: "Upload exhibit document",
                        description:
                          "Attach a supporting document, remittance, contract, or clinical record to include as an IDR exhibit.",
                        categories: [
                          "ADDITIONAL_SUPPORTING_EVIDENCE",
                          "EOB_REMITTANCE",
                          "CONTRACT_DOCUMENT",
                          "DENIAL_LETTER",
                          "CLINICAL_RECORD",
                        ],
                        onUploaded: (document) => {
                          if (document?.document_id) {
                            setSelectedDocIds((prev) =>
                              prev.includes(document.document_id)
                                ? prev
                                : [...prev, document.document_id]
                            );
                          }
                          setNotice("Exhibit uploaded and selected.");
                        },
                      })
                    }
                  >
                    Upload
                  </button>
                )}
                {(exhibitsExpanded || !manifest) && (
                  <button type="submit" className="primary-action" disabled={busy}>
                    {busy
                      ? "Preparing…"
                      : saved
                        ? "Update draft version"
                        : "Prepare IDR draft"}
                  </button>
                )}
              </div>
            </div>

            {(!manifest || exhibitsExpanded) && (docs.length > 0 ? (
              <div className="idr-exhibit-groups">
                {Object.entries(
                  docs.reduce((groups, doc) => {
                    const key = doc._claimLabel || "Claim documents";
                    if (!groups[key]) groups[key] = [];
                    groups[key].push(doc);
                    return groups;
                  }, {})
                ).map(([claimLabel, groupDocs]) => {
                  const selectableIds = groupDocs
                    .filter((d) => d.document_id && d.content_sha256)
                    .map((d) => d.document_id);
                  const groupSelected = selectableIds.filter((id) =>
                    selectedDocIds.includes(id)
                  ).length;
                  const allSelected =
                    selectableIds.length > 0 &&
                    groupSelected === selectableIds.length;
                  return (
                    <details
                      key={claimLabel}
                      open
                      className="idr-exhibit-group"
                    >
                      <summary className="idr-exhibit-group-head">
                        <div className="idr-exhibit-group-title">
                          <strong>{claimLabel}</strong>
                          <span className="idr-group-count">
                            {groupSelected} of {groupDocs.length} selected
                          </span>
                        </div>
                        {selectableIds.length > 0 && (
                          <button
                            type="button"
                            className="text-action"
                            disabled={busy}
                            onClick={(e) => {
                              e.preventDefault();
                              setSelectedDocIds((prev) =>
                                allSelected
                                  ? prev.filter(
                                    (id) => !selectableIds.includes(id)
                                  )
                                  : Array.from(
                                    new Set([...prev, ...selectableIds])
                                  )
                              );
                            }}
                          >
                            {allSelected ? "Clear" : "Select all"}
                          </button>
                        )}
                      </summary>
                      <div
                        className="idr-exhibits-grid"
                        role="group"
                        aria-label={`${claimLabel} exhibits`}
                      >
                        {groupDocs
                          .slice()
                          .sort((a, b) => {
                            const catA = String(
                              a.category || a.document_type || ""
                            );
                            const catB = String(
                              b.category || b.document_type || ""
                            );
                            if (catA !== catB) return catA.localeCompare(catB);
                            const nameA = String(
                              a.document_name || a.filename || a.title || ""
                            );
                            const nameB = String(
                              b.document_name || b.filename || b.title || ""
                            );
                            return nameA.localeCompare(nameB);
                          })
                          .map((doc) => {
                            const checked = selectedDocIds.includes(
                              doc.document_id
                            );
                            const docName = formatDocName(
                              doc.document_name ||
                              doc.filename ||
                              doc.title ||
                              doc.document_id
                            );
                            return (
                              <label
                                key={doc.document_id}
                                className="idr-exhibit-card"
                                data-selected={checked || undefined}
                                title={docName}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  disabled={busy || !doc.content_sha256}
                                  onChange={() =>
                                    toggleExhibit(doc.document_id)
                                  }
                                />
                                <div className="idr-exhibit-body">
                                  <div className="idr-exhibit-title-row">
                                    <strong>{docName}</strong>
                                    <span className="idr-verified-pill">
                                      {doc.content_sha256
                                        ? "Verified"
                                        : "No checksum"}
                                    </span>
                                  </div>
                                  <div className="idr-exhibit-tags">
                                    <span className="idr-type-chip">
                                      {label(
                                        doc.category || doc.document_type
                                      )}
                                    </span>
                                    <small>
                                      v
                                      {doc.current_version_number ||
                                        doc.version_number ||
                                        1}
                                    </small>
                                  </div>
                                </div>
                              </label>
                            );
                          })}
                      </div>
                    </details>
                  );
                })}
              </div>
            ) : (
              <p className="evidence-subtitle">
                No claim documents found yet. Upload an exhibit below to attach it.
              </p>
            ))}
          </form>
        </div>
      )}

      {manifest && (
        <div className="idr-package-section">
          <dl className="claim-kpis" aria-label="IDR package summary">
            <div className="cf-kpi-final">
              <dt>
                Underpayment exposure{" "}
                <span className="cf-formula">
                  {manifestClaims.length > 1
                    ? `batch (${manifestClaims.length} claims)`
                    : "contract − allowed"}
                </span>
              </dt>
              <dd>{money(manifestUnderpayment, manifest.currency)}</dd>
              {manifestClaims.length > 1 && (
                <span className="cf-formula">
                  {manifestClaims
                    .map((c) =>
                      money(c.potential_underpayment, manifest.currency)
                    )
                    .join(" + ")}
                </span>
              )}
            </div>

            <div>
              <dt>
                Billed charges{" "}
                <span className="cf-formula">
                  {manifestClaims.length > 1
                    ? `sum of ${manifestClaims.length} claims`
                    : "total billed"}
                </span>
              </dt>
              <dd>{money(manifestBilled, manifest.currency)}</dd>
            </div>

            <div>
              <dt>
                Filing window{" "}
                <span className="cf-formula">Federal IDR initiation</span>
              </dt>
              <dd className="idr-filing-dd">
                {formatDate(manifest.filing_window_start)} –{" "}
                {formatDate(manifest.filing_window_end)}
              </dd>
              <span className="cf-formula">Statutory filing window</span>
            </div>

            <div data-tone="ok">
              <dt>
                Evidence checks{" "}
                <span className="cf-formula">confirmed readiness</span>
              </dt>
              <dd>
                {manifest.evidence_reviews?.length ||
                  upstream.a10?.satisfied_requirements ||
                  0}
              </dd>
            </div>
          </dl>

          {manifestClaims.length > 0 && (
            <div className="idr-claims-breakdown">
              <div className="idr-claims-head">
                <strong>Included claims ({manifestClaims.length})</strong>
                <span>Financial summary by claim</span>
              </div>
              <div className="idr-claims-rows">
                {manifestClaims.map((item, idx) => {
                  const cid = item.reference?.claim_id;
                  const cLabel =
                    (cid && claimLabels[cid]) ||
                    formatClaimId(cid) ||
                    `Claim ${idx + 1}`;
                  return (
                    <div key={cid || idx} className="idr-claim-row">
                      <strong className="idr-claim-id">{cLabel}</strong>
                      <span className="idr-claim-stat">
                        <small>Billed</small>
                        {money(item.billed, manifest.currency)}
                      </span>
                      <span className="idr-claim-stat">
                        <small>Paid</small>
                        {money(item.paid, manifest.currency)}
                      </span>
                      <span className="idr-claim-underpayment">
                        {money(item.potential_underpayment, manifest.currency)}{" "}
                        underpayment
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {deficiencies.length > 0 && (
            <div className="evidence-callout">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                <strong>Unresolved deficiencies ({deficiencies.length})</strong>
                <button
                  type="button"
                  className="primary-action"
                  disabled={busy}
                  onClick={(e) => prepareDraft(e, { autoSelectExhibits: true })}
                >
                  {busy ? "Resolving…" : "Resolve & update draft"}
                </button>
              </div>
              <ul>
                {deficiencies.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          )}

          {manifest.verified_exhibits?.length > 0 && (
            <details className="idr-manifest-details">
              <summary>
                <span>
                  Locked manifest exhibits ({manifest.verified_exhibits.length})
                </span>
              </summary>
              <ul className="idr-manifest-list">
                {manifest.verified_exhibits.map((exhibit, idx) => (
                  <li key={exhibit.document_id || idx}>
                    <span>
                      <strong>
                        {exhibit.filename ||
                          exhibit.document_name ||
                          exhibit.document_id}
                      </strong>{" "}
                      <small>v{exhibit.document_version || 1}</small>
                    </span>
                    <code>{shortHash(exhibit.sha256, 16)}</code>
                  </li>
                ))}
              </ul>
            </details>
          )}

          {!saved.sign_off && (
            <div id="idr-step-signoff" className="idr-action-card">
              <div className="idr-action-head">
                <div>
                  <h3>Reviewer Sign-off</h3>
                  <p className="evidence-subtitle">
                    Confirm the initiation checklist and lock this package before
                    exporting the Federal IDR ZIP.
                  </p>
                </div>
              </div>
              <ul className="idr-signoff-summary">
                <li>
                  <span className="idr-check-dot" aria-hidden="true">✓</span>
                  <span>
                    Eligibility &amp; filing window verified (
                    {formatDate(manifest.filing_window_start)} –{" "}
                    {formatDate(manifest.filing_window_end)})
                  </span>
                </li>
                <li>
                  <span className="idr-check-dot" aria-hidden="true">✓</span>
                  <span>
                    {manifestClaims.length > 1
                      ? `Batch financials locked (${money(
                        manifestUnderpayment,
                        manifest.currency
                      )} across ${manifestClaims.length} claims)`
                      : `Claim financials locked (${money(
                        manifestUnderpayment,
                        manifest.currency
                      )})`}
                  </span>
                </li>
                <li>
                  <span className="idr-check-dot" aria-hidden="true">✓</span>
                  <span>
                    {manifest.verified_exhibits?.length || 0} SHA-256 verified
                    exhibits bundled
                  </span>
                </li>
              </ul>
              <div className="idr-signoff-footer">
                <label className="idr-confirm-check">
                  <input
                    type="checkbox"
                    checked={checklistConfirmed}
                    disabled={busy}
                    onChange={(e) => setChecklistConfirmed(e.target.checked)}
                  />
                  <span>
                    I reviewed the initiation checklist, manifest checksum, and
                    all verified exhibits.
                  </span>
                </label>
                <button
                  type="button"
                  className="primary-action"
                  disabled={busy || !checklistConfirmed}
                  onClick={signOff}
                >
                  Sign off package
                </button>
              </div>
            </div>
          )}

          {saved.sign_off && (
            <div
              id="idr-step-signoff"
              className="idr-action-card"
              data-state="signed-off"
            >
              <div className="idr-action-head">
                <div>
                  <h3>Export &amp; CRM Handoff</h3>
                  <p className="evidence-subtitle">
                    Signed off{" "}
                    {shortDateTime.format(new Date(saved.sign_off.reviewed_at))}
                  </p>
                </div>
                <span className="idr-verified-pill">Approved for export</span>
              </div>

              <div className="idr-handoff-steps">
                <div className="idr-handoff-step">
                  <div className="idr-handoff-step-info">
                    <strong>1. Download Federal IDR ZIP</strong>
                    <span>
                      {bundleSha
                        ? `Downloaded · SHA-256 ${shortHash(bundleSha, 16)}`
                        : "Generate the signed ZIP bundle for portal upload or CRM."}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="primary-action"
                    disabled={busy}
                    onClick={exportZip}
                  >
                    {bundleSha ? "Download ZIP again" : "Download IDR ZIP"}
                  </button>
                </div>

                {!saved.handoff ? (
                  <form className="idr-handoff-form" onSubmit={recordHandoff}>
                    <label>
                      <span>2. Record CRM handoff (Bundle SHA-256)</span>
                      <input
                        type="text"
                        value={bundleSha}
                        disabled={busy}
                        placeholder="Auto-filled on ZIP download or paste 64-char SHA-256"
                        onChange={(e) => setBundleSha(e.target.value)}
                        required
                      />
                    </label>
                    <button
                      type="submit"
                      className="primary-action"
                      disabled={busy || !bundleSha.trim()}
                    >
                      Record CRM handoff
                    </button>
                  </form>
                ) : (
                  <div className="idr-handoff-done" role="status">
                    <div>
                      <strong>2. CRM handoff recorded</strong>
                      <span>
                        {" "}
                        ·{" "}
                        {shortDateTime.format(
                          new Date(saved.handoff.released_at)
                        )}
                      </span>
                    </div>
                    <code>Bundle {shortHash(saved.handoff.bundle_sha256, 16)}</code>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
