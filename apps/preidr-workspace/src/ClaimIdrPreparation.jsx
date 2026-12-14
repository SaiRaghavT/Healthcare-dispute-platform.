import React, { useEffect, useState } from "react";

const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (first) => first.toUpperCase()) : "Unavailable";
const shortDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
const shortDateTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

function money(value, currency = "USD") {
  const num = Number(value);
  if (!Number.isFinite(num)) return "Unavailable";
  return /^[A-Z]{3}$/.test(currency || "")
    ? new Intl.NumberFormat("en-US", { style: "currency", currency }).format(num)
    : String(value);
}

function formatDate(value) {
  if (!value) return "Unavailable";
  const parsed = new Date(String(value).length === 10 ? `${value}T00:00:00` : value);
  return Number.isNaN(parsed.getTime()) ? String(value) : shortDate.format(parsed);
}

export default function ClaimIdrPreparation({ claim, request }) {
  const [upstream, setUpstream] = useState({ a12: null, a05: null, a06: null, a10: null });
  const [docs, setDocs] = useState([]);
  const [selectedDocIds, setSelectedDocIds] = useState([]);
  const [saved, setSaved] = useState(null);
  const [checklistConfirmed, setChecklistConfirmed] = useState(false);
  const [bundleSha, setBundleSha] = useState("");
  const [uploadFile, setUploadFile] = useState(null);
  const [uploadCategory, setUploadCategory] = useState("ADDITIONAL_SUPPORTING_EVIDENCE");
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

    Promise.all([
      a12Ref?.consolidation_id && a12Ref?.version
        ? request(`/financial-analysis/runs/${a12Ref.consolidation_id}/versions/${a12Ref.version}`, { signal }).catch(() => null)
        : Promise.resolve(null),
      request(`/federal-idr/canonical-claims/${currentId}/latest`, { signal }).catch(() => null),
      request(`/deadline-intelligence/claims/${currentId}/assessments?limit=1`, { signal }).then((list) => list?.[0] || null).catch(() => null),
      request(`/evidence-readiness/canonical-claims/${currentId}/latest`, { signal }).catch(() => null),
      request(`/documents/claim/${currentId}`, { signal }).catch(() => []),
    ]).then(([a12, a05, a06, a10, claimDocs]) => {
      if (signal.aborted) return;
      setUpstream({ a12, a05, a06, a10 });
      const list = Array.isArray(claimDocs) ? claimDocs : (claimDocs?.documents || claimDocs?.items || []);
      setDocs(list);
      setSelectedDocIds(list.filter((d) => d.document_id && d.content_sha256).map((d) => d.document_id));
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });

    return () => controller.abort();
  }, [currentId, request]);

  useEffect(() => {
    setSaved(null);
    setBundleSha("");
    setChecklistConfirmed(false);
    if (!storageKey) return;
    const raw = sessionStorage.getItem(storageKey);
    if (!raw) return;
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch {
      return;
    }
    if (!parsed?.package_id || !parsed?.version) return;
    const controller = new AbortController();
    request(`/idr-preparation/packages/${parsed.package_id}/versions/${parsed.version}`, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setSaved(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) sessionStorage.removeItem(storageKey);
      });
    return () => controller.abort();
  }, [storageKey, request]);

  const missingPrereqs = [];
  if (!upstream.a12?.consolidation_id) missingPrereqs.push("Single-claim Consolidated Financials (A12 — run 'This claim only')");
  if (!upstream.a05?.determination_id) missingPrereqs.push("Federal IDR Eligibility (A05)");
  if (!upstream.a06?.assessment_id) missingPrereqs.push("Deadline Intelligence (A06)");
  const ready = missingPrereqs.length === 0;

  function toggleExhibit(docId) {
    setSelectedDocIds((prev) => prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId]);
  }

  async function prepareDraft(event) {
    event.preventDefault();
    if (busy || !ready) return;
    setBusy(true);
    setError("");
    setNotice("");
    const exhibits = docs
      .filter((doc) => selectedDocIds.includes(doc.document_id) && doc.content_sha256)
      .map((doc) => ({
        document_id: doc.document_id,
        document_version: doc.current_version_number || doc.version_number || 1,
        sha256: doc.content_sha256,
      }));
    const body = {
      dispute_id: disputeId || null,
      consolidation_id: upstream.a12.consolidation_id,
      consolidation_version: upstream.a12.version,
      eligibility_determination_id: upstream.a05.determination_id,
      deadline_assessment_id: upstream.a06.assessment_id,
      evidence_assessment_id: upstream.a10?.assessment_id || null,
      exhibits,
    };
    try {
      const path = saved
        ? `/idr-preparation/packages/${saved.package_id}/versions`
        : "/idr-preparation/packages";
      const payload = saved ? { ...body, expected_version: saved.version } : body;
      const result = await request(path, { method: "POST", body: payload });
      setSaved(result);
      if (storageKey && result?.package_id && result?.version) {
        sessionStorage.setItem(storageKey, JSON.stringify({
          package_id: result.package_id,
          version: result.version,
        }));
      }
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadExhibit(event) {
    event.preventDefault();
    if (busy || !uploadFile || !currentId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = new FormData();
      body.set("file", uploadFile);
      body.set("document_type", uploadCategory);
      const uploaded = await request(`/documents/claim/${currentId}`, { method: "POST", body });
      const refreshed = await request(`/documents/claim/${currentId}`);
      const list = Array.isArray(refreshed) ? refreshed : (refreshed?.documents || refreshed?.items || []);
      setDocs(list);
      if (uploaded?.document_id) {
        setSelectedDocIds((prev) => prev.includes(uploaded.document_id) ? prev : [...prev, uploaded.document_id]);
      } else {
        setSelectedDocIds(list.filter((d) => d.document_id && d.content_sha256).map((d) => d.document_id));
      }
      setUploadFile(null);
      setNotice("Exhibit uploaded and selected.");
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
      const a10Result = await request(`/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`, { method: "POST" });
      setUpstream((prev) => ({ ...prev, a10: a10Result }));
      setNotice("Evidence readiness (A10) completed. Click Save new draft version to include it.");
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
      const result = await request(`/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/sign-off`, {
        method: "POST",
        body: {
          manifest_sha256: saved.manifest_sha256,
          complete_checklist_and_exhibits_reviewed: true,
        },
      });
      setSaved(result);
      setNotice("Package signed off and approved for export.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadExhibit(event) {
    event.preventDefault();
    if (busy || !uploadFile || !currentId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = new FormData();
      body.set("file", uploadFile);
      body.set("document_type", uploadCategory);
      const uploaded = await request(`/documents/claim/${currentId}`, { method: "POST", body });
      const refreshed = await request(`/documents/claim/${currentId}`);
      const list = Array.isArray(refreshed) ? refreshed : (refreshed?.documents || refreshed?.items || []);
      setDocs(list);
      if (uploaded?.document_id) {
        setSelectedDocIds((prev) => prev.includes(uploaded.document_id) ? prev : [...prev, uploaded.document_id]);
      } else {
        setSelectedDocIds(list.filter((d) => d.document_id && d.content_sha256).map((d) => d.document_id));
      }
      setUploadFile(null);
      setNotice("Exhibit uploaded and selected.");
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
      const a10Result = await request(`/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`, { method: "POST" });
      setUpstream((prev) => ({ ...prev, a10: a10Result }));
      setNotice("Evidence readiness (A10) completed. Click Save new draft version to include it.");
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
      const res = await fetch(`/api/v1/provider-preidr/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/export`, {
        credentials: "include",
      });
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
      setNotice(checksum ? `ZIP downloaded (SHA-256: ${checksum.slice(0, 12)}…).` : "ZIP downloaded.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadExhibit(event) {
    event.preventDefault();
    if (busy || !uploadFile || !currentId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = new FormData();
      body.set("file", uploadFile);
      body.set("document_type", uploadCategory);
      const uploaded = await request(`/documents/claim/${currentId}`, { method: "POST", body });
      const refreshed = await request(`/documents/claim/${currentId}`);
      const list = Array.isArray(refreshed) ? refreshed : (refreshed?.documents || refreshed?.items || []);
      setDocs(list);
      if (uploaded?.document_id) {
        setSelectedDocIds((prev) => prev.includes(uploaded.document_id) ? prev : [...prev, uploaded.document_id]);
      } else {
        setSelectedDocIds(list.filter((d) => d.document_id && d.content_sha256).map((d) => d.document_id));
      }
      setUploadFile(null);
      setNotice("Exhibit uploaded and selected.");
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
      const a10Result = await request(`/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`, { method: "POST" });
      setUpstream((prev) => ({ ...prev, a10: a10Result }));
      setNotice("Evidence readiness (A10) completed. Click Save new draft version to include it.");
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
      const result = await request(`/idr-preparation/packages/${saved.package_id}/versions/${saved.version}/handoff`, {
        method: "POST",
        body: { bundle_sha256: bundleSha.trim() },
      });
      setSaved(result);
      setNotice("Manual CRM handoff recorded.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function uploadExhibit(event) {
    event.preventDefault();
    if (busy || !uploadFile || !currentId) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = new FormData();
      body.set("file", uploadFile);
      body.set("document_type", uploadCategory);
      const uploaded = await request(`/documents/claim/${currentId}`, { method: "POST", body });
      const refreshed = await request(`/documents/claim/${currentId}`);
      const list = Array.isArray(refreshed) ? refreshed : (refreshed?.documents || refreshed?.items || []);
      setDocs(list);
      if (uploaded?.document_id) {
        setSelectedDocIds((prev) => prev.includes(uploaded.document_id) ? prev : [...prev, uploaded.document_id]);
      } else {
        setSelectedDocIds(list.filter((d) => d.document_id && d.content_sha256).map((d) => d.document_id));
      }
      setUploadFile(null);
      setNotice("Exhibit uploaded and selected.");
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
      const a10Result = await request(`/evidence-readiness/assess/claim/${currentId}?stage=INITIATION`, { method: "POST" });
      setUpstream((prev) => ({ ...prev, a10: a10Result }));
      setNotice("Evidence readiness (A10) completed. Click Save new draft version to include it.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const manifest = saved?.draft?.manifest;
  const deficiencies = saved?.draft?.unresolved_deficiencies || [];

  return <section className="queue-panel claim-panel batching-panel" aria-labelledby="idr-prep-heading">
    <div className="claim-panel-heading">
      <div>
        <h2 id="idr-prep-heading">5. IDR Preparation (A15)</h2>
        <p className="evidence-subtitle">Assemble verified manifests and exhibits, sign off, export the Federal IDR ZIP package, and record CRM handoff.</p>
      </div>
      {saved && <div className="evidence-banner-actions">
        <span className="evidence-status-pill">v{saved.version}</span>
        <span className="evidence-finding-pill" data-batch-status={saved.status}>{label(saved.status)}</span>
      </div>}
    </div>

    {loading && <p role="status">Loading upstream A05, A06, A10, A12, and claim exhibits…</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}

    {!loading && !ready && <div className="evidence-callout">
      <strong>Prerequisites required before preparing IDR package (A15)</strong>
      <ul>
        {missingPrereqs.map((item) => <li key={item}>{item}</li>)}
      </ul>
    </div>}

    {!loading && ready && <form className="batching-selector" onSubmit={prepareDraft}>
      <div className="batching-selector-head">
        <strong>Verified exhibits ({selectedDocIds.length} of {docs.length} selected)</strong>
        <button type="submit" className="primary-action" disabled={busy}>
          {busy ? "Preparing…" : saved ? "Save new draft version" : "Prepare IDR draft package"}
        </button>
      </div>
      {docs.length > 0 ? <div className="batching-candidates" role="group" aria-label="Claim exhibits">
        {docs.map((doc) => {
          const checked = selectedDocIds.includes(doc.document_id);
          return <label key={doc.document_id} className="batching-candidate" data-selected={checked || undefined}>
            <input type="checkbox" checked={checked} disabled={busy || !doc.content_sha256}
              onChange={() => toggleExhibit(doc.document_id)} />
            <span>
              <strong>{doc.document_name || doc.filename || doc.title || doc.document_id}</strong>
              <small>v{doc.current_version_number || doc.version_number || 1} · {label(doc.category || doc.document_type)}</small>
            </span>
          </label>;
        })}
      </div> : <p className="evidence-subtitle">No claim documents found to attach as exhibits.</p>}
    </form>}

    {!loading && ready && <div className="consolidation-form" style={{ marginTop: "0.75rem" }}>
      <label>
        <span>Upload exhibit document</span>
        <input type="file" accept=".pdf,.doc,.docx,.xlsx,.png,.jpg,.jpeg" disabled={busy}
          onChange={(e) => setUploadFile(e.target.files?.[0] || null)} />
      </label>
      <label>
        <span>Document type</span>
        <select value={uploadCategory} disabled={busy} onChange={(e) => setUploadCategory(e.target.value)}>
          <option value="ADDITIONAL_SUPPORTING_EVIDENCE">Supporting evidence</option>
          <option value="EOB_REMITTANCE">Explanation of benefits</option>
          <option value="CONTRACT_DOCUMENT">Contract document</option>
          <option value="DENIAL_LETTER">Denial letter</option>
          <option value="CLINICAL_RECORD">Clinical record</option>
          <option value="OTHER">Other</option>
        </select>
      </label>
      <button type="button" className="text-action" disabled={busy || !uploadFile} onClick={uploadExhibit}>
        {busy ? "Uploading…" : "Upload exhibit"}
      </button>
      {!upstream.a10?.assessment_id && (
        <button type="button" className="text-action" disabled={busy} onClick={runEvidenceReadiness}>
          Run Evidence Readiness (A10)
        </button>
      )}
    </div>}

    {manifest && <div className="batching-results">
      <dl className="claim-kpis">
        <div><dt>Filing window</dt><dd>{formatDate(manifest.filing_window_start)} – {formatDate(manifest.filing_window_end)}</dd></div>
        <div><dt>Billed</dt><dd>{money(manifest.claim_financials?.billed, manifest.currency)}</dd></div>
        <div><dt>Underpayment</dt><dd>{money(manifest.claim_financials?.potential_underpayment, manifest.currency)}</dd></div>
        <div><dt>Verified exhibits</dt><dd>{manifest.verified_exhibits?.length || 0}</dd></div>
        <div><dt>Evidence checks</dt><dd>{manifest.evidence_reviews?.length || 0}</dd></div>
      </dl>

      {deficiencies.length > 0 && <div className="evidence-callout">
        <strong>Unresolved deficiencies ({deficiencies.length})</strong>
        <ul>{deficiencies.map((item, idx) => <li key={idx}>{item}</li>)}</ul>
      </div>}

      {!saved.sign_off && <div className="batching-review">
        <label className="batching-candidate">
          <input type="checkbox" checked={checklistConfirmed} disabled={busy}
            onChange={(e) => setChecklistConfirmed(e.target.checked)} />
          <span>I reviewed the initiation checklist, manifest checksum, and all verified exhibits.</span>
        </label>
        <button type="button" className="primary-action" disabled={busy || !checklistConfirmed} onClick={signOff}>
          Sign off package
        </button>
      </div>}

      {saved.sign_off && <div className="evidence-banner" data-batch-review="APPROVED">
        <div className="evidence-banner-top">
          <div>
            <strong>Signed off</strong>
            <span className="evidence-banner-meta">
              {shortDateTime.format(new Date(saved.sign_off.reviewed_at))} · Manifest {saved.sign_off.manifest_sha256.slice(0, 12)}…
            </span>
          </div>
          <button type="button" className="primary-action" disabled={busy} onClick={exportZip}>
            Download IDR ZIP
          </button>
        </div>
      </div>}

      {saved.sign_off && !saved.handoff && <form className="consolidation-form" onSubmit={recordHandoff}>
        <label>
          <span>Exported ZIP SHA-256</span>
          <input type="text" value={bundleSha} disabled={busy} placeholder="Auto-filled on ZIP download or paste 64-char SHA-256"
            onChange={(e) => setBundleSha(e.target.value)} required />
        </label>
        <button type="submit" className="primary-action" disabled={busy || !bundleSha.trim()}>
          Record CRM handoff
        </button>
      </form>}

      {saved.handoff && <p role="status">
        Handoff recorded {shortDateTime.format(new Date(saved.handoff.released_at))} · Bundle {saved.handoff.bundle_sha256.slice(0, 12)}…
      </p>}
    </div>}
  </section>;
}
