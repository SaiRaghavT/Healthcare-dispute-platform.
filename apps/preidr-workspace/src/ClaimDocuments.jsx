import React, { useCallback, useEffect, useRef, useState } from "react";
import DocumentReview from "./DocumentReview.jsx";

const categories = [
  ["EOB_REMITTANCE", "Explanation of benefits"],
  ["CLINICAL_RECORD", "Clinical record"],
  ["PRIOR_AUTHORIZATION", "Prior authorization"],
  ["DENIAL_LETTER", "Denial letter"],
  ["APPEAL_RESPONSE", "Appeal response"],
  ["CONTRACT_DOCUMENT", "Contract document"],
  ["MEDICAL_NECESSITY", "Medical necessity"],
  ["ADDITIONAL_SUPPORTING_EVIDENCE", "Supporting evidence"],
  ["CASE_PACKET", "Case packet"],
  ["OTHER", "Other"],
];
const stages = Object.entries({ INITIATION: "IDR initiation", ENTITY_SELECTION: "Entity selection", OFFER_SUBMISSION: "Offer submission", GENERAL: "General" });
const label = (value) => value?.replaceAll("_", " ").toLowerCase() || "Unavailable";
const uploadedDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });
const documentCategory = (document) => categories.find(([code]) => code === document.document_type)?.[1] || label(document.document_type);

export default function ClaimDocuments({ claim, request }) {
  const [documents, setDocuments] = useState(null);
  const [upload, setUpload] = useState(false);
  const [category, setCategory] = useState("");
  const [uploadError, setUploadError] = useState("");
  const [newDocument, setNewDocument] = useState(null);
  const [processing, setProcessing] = useState({});
  const [review, setReview] = useState(null);
  const [reviewError, setReviewError] = useState("");
  const drawer = useRef(null);
  const fileInput = useRef(null);
  const [file, setFile] = useState(null);
  const invalidFile = file && (!file.size || file.size > 25 * 1024 * 1024 || !/\.(pdf|docx?|xlsx|png|jpe?g)$/i.test(file.name));
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [inspection, setInspection] = useState(null);
  const [stage, setStage] = useState("INITIATION");
  const [assessment, setAssessment] = useState(null);
  const claimPath = "/documents/claim/" + claim.canonical_claim_id;
  const load = useCallback(async (signal) => {
    const data = await request(claimPath, { signal });
    if (!signal?.aborted) setDocuments(data.documents);
  }, [request, claimPath]);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).catch((failure) => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (upload) drawer.current.showModal();
  }, [upload]);

  async function perform(action, operation) {
    setBusy(action);
    setError("");
    setNotice("");
    try { await operation(); } catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  }

  function closeUpload() {
    drawer.current.close();
    setUpload(false);
    setFile(null);
    setCategory("");
    setUploadError("");
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || !file || invalidFile || !category) return;
    const body = new FormData(event.currentTarget);
    body.set("file", file);
    setBusy("upload");
    setUploadError("");
    setError("");
    setNotice("");
    try {
      const result = await request(claimPath, { method: "POST", body });
      closeUpload();
      setAssessment(null);
      setNewDocument(result.is_duplicate ? null : result.document_id);
      setNotice(result.is_duplicate ? "This document is already linked to the claim." : "Document uploaded.");
      await load().catch((failure) => setError(failure.message));
    } catch (failure) {
      setUploadError(failure.message);
    } finally {
      setBusy("");
    }
  }

  function inspectVersions(document) {
    perform("versions", async () => {
      const result = await request("/documents/" + document.document_id + "/versions");
      setInspection({ name: document.document_name, result });
    });
  }

  function extraction(document) {
    return processing[document.document_id] || document.metadata?.document_intelligence_runs?.at(-1);
  }

  async function processDocument(document) {
    if (busy) return;
    setReview(document);
    setReviewError("");
    setBusy("process");
    setAssessment(null);
    try {
      const { result } = await request("/document-intelligence/process/" + document.document_id, { method: "POST" });
      setProcessing((previous) => ({ ...previous, [document.document_id]: result }));
    } catch (failure) {
      setReviewError(failure.message);
      await load().catch((refreshFailure) => setError(refreshFailure.message));
    } finally {
      setBusy("");
    }
  }

  return <>
    <section className="queue-panel claim-panel document-list">
      <div className="claim-panel-heading"><div><h2>Claim documents</h2><p>Manage documents and review extracted values for this claim.</p></div>
        <button className="primary-action" type="button" onClick={() => setUpload(true)} disabled={Boolean(busy)}>Upload document</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {documents === null ? error ? <button type="button" onClick={() => perform("reload", () => load())}>Retry document list</button> : <p role="status">Loading documents...</p>
        : documents.length === 0 ? <p>No documents linked to this claim.</p> :
          <div className="queue-table" tabIndex={0} role="region" aria-label="Claim documents">
            <table><thead><tr>{["Document", "Category", "Uploaded", "Processing status", "Actions"].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
              <tbody>{documents.map((document) => <tr key={document.document_id} className={document.document_id === newDocument ? "document-new" : undefined}>
                <th scope="row">{document.document_name}</th><td>{documentCategory(document)}</td>
                <td>{document.created_at ? uploadedDate.format(new Date(document.created_at)) : "Unavailable"}</td>
                <td><span className="claim-badge document-processing">{label(extraction(document)?.processing_status || "NOT_PROCESSED")}</span></td>
                <td><button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => inspectVersions(document)}>Version history</button>
                  {extraction(document) && extraction(document).processing_status !== "PROCESSING"
                    ? <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => { setReviewError(""); setReview(document); }}>Review extraction</button>
                    : <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => processDocument(document)}>Process document</button>}</td>
              </tr>)}</tbody>
            </table>
          </div>}
      {inspection && <div className="intake-result">
        <div className="claim-panel-heading"><h3>{inspection.name}</h3><button type="button" onClick={() => setInspection(null)}>Close details</button></div>
        <ul>{inspection.result.versions.map((version) => <li key={version.document_version_id}>Version {version.version_number}{version.version_notes ? " · " + version.version_notes : ""}</li>)}</ul>
      </div>}
      {busy && <p role="status">Working...</p>}
    </section>
    {review && <DocumentReview key={review.document_id} document={review} category={documentCategory(review)}
      result={extraction(review)} working={busy === "process"} error={reviewError} request={request}
      onClose={() => setReview(null)} onRetry={() => processDocument(review)}/>}
    {upload && <dialog className="document-drawer" ref={drawer} aria-labelledby="document-drawer-title" onCancel={(event) => {
      event.preventDefault();
      if (!busy) closeUpload();
    }}>
      <form className="claim-action-form document-upload" onSubmit={submit} aria-busy={busy === "upload"}>
        <div className="document-drawer-body">
          <div className="claim-panel-heading">
            <h2 id="document-drawer-title">Upload document</h2>
            <button className="text-action document-close" type="button" aria-label="Close upload drawer" onClick={closeUpload} disabled={Boolean(busy)}>×</button>
          </div>
          <p>Add a document to this claim for processing and evidence review.</p>
          <div className="document-field">
            <strong>Linked claim</strong>
            <div className="document-claim-context"><strong>{claim.external_claim_id || claim.source_claim_id}</strong><span className="claim-badge completed">Intake validated</span></div>
          </div>
          <div className="document-field">
            <label htmlFor="document-file">Document file <span aria-hidden="true">*</span></label>
            <input hidden ref={fileInput} id="document-file" type="file" accept=".pdf,.doc,.docx,.xlsx,.png,.jpg,.jpeg" disabled={Boolean(busy)}
              onChange={(event) => { setFile(event.target.files[0] || null); setUploadError(""); }}/>
            {file ? <div className="document-file-row">
              <span className="document-file-type" aria-hidden="true">{file.name.split(".").pop().slice(0, 4).toUpperCase()}</span>
              <div><strong>{file.name}</strong><small>{(file.size / 1024).toLocaleString("en-US", { maximumFractionDigits: 1 })} KB</small></div>
              <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => {
                setFile(null);
                fileInput.current.value = "";
                setUploadError("");
              }}>Remove</button>
            </div> : <div className="document-drop" onDragOver={(event) => event.preventDefault()} onDrop={(event) => {
              event.preventDefault();
              if (!busy) setFile(event.dataTransfer.files[0] || null);
            }}>
              <span>Drag and drop a file here</span>
              <button type="button" onClick={() => fileInput.current.click()} aria-describedby="document-file-help">Browse files</button>
            </div>}
            <p id="document-file-help">PDF, DOC, DOCX, XLSX, PNG or JPEG · Up to 25 MB</p>
            {invalidFile && <p className="error" role="alert">Choose a supported, non-empty file up to 25 MB.</p>}
          </div>
          <div className="document-field">
            <label htmlFor="document-type">Category <span aria-hidden="true">*</span></label>
            <select id="document-type" name="document_type" value={category} required disabled={Boolean(busy)} onChange={(event) => setCategory(event.target.value)}>
              <option value="" disabled>Select a category</option>
              {categories.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </div>
          <div className="document-field">
            <label htmlFor="document-notes">Notes (optional)</label>
            <textarea id="document-notes" name="notes" rows={3} readOnly={Boolean(busy)} placeholder="Add context for the reviewer"/>
          </div>
          {uploadError && <p className="error" role="alert">{uploadError}</p>}
        </div>
        <div className="document-drawer-actions">
          <button type="button" onClick={closeUpload} disabled={Boolean(busy)}>Cancel</button>
          <button className="primary-action" type="submit" disabled={!file || !category || Boolean(invalidFile) || Boolean(busy)}>{busy === "upload" ? "Uploading..." : "Upload document"}</button>
        </div>
      </form>
    </dialog>}
    <section className="queue-panel claim-panel">
      <h2>Evidence readiness</h2>
      <form className="claim-action-form" onSubmit={(event) => {
        event.preventDefault();
        perform("assess", async () => setAssessment(await request("/evidence-readiness/assess/claim/" + claim.canonical_claim_id + "?stage=" + stage, { method: "POST" })));
      }}>
        <label htmlFor="evidence-stage">Assessment stage</label>
        <select id="evidence-stage" value={stage} disabled={Boolean(busy)} onChange={(event) => { setStage(event.target.value); setAssessment(null); }}>
          {stages.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
        </select>
        <button className="primary-action" type="submit" disabled={Boolean(busy)}>{busy === "assess" ? "Checking..." : "Check evidence readiness"}</button>
      </form>
      {assessment && <div className="intake-result">
        <p role="status">Readiness: {label(assessment.readiness_status)} · Checklist version {assessment.checklist_version}</p>
        <div className="queue-table" tabIndex={0} role="region" aria-label="Evidence readiness findings">
          <table><thead><tr><th scope="col">Requirement</th><th scope="col">Status</th><th scope="col">Finding</th></tr></thead>
            <tbody>{assessment.findings.map((finding) => <tr key={finding.requirement_code}><th scope="row">{finding.title}</th>
              <td>{label(finding.status)}</td><td>{finding.explanation}{finding.recommended_action && <p>{finding.recommended_action}</p>}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </div>}
    </section>
  </>;
}
