import React, { useCallback, useEffect, useRef, useState } from "react";
import { formatClaimId } from "./claimDisplay.js";
import DocumentReview from "./DocumentReview.jsx";
import { openContractSource } from "./openContractSource.js";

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
const label = (value) => value?.replaceAll("_", " ").toLowerCase() || "Unavailable";
const uploadedDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });
const documentCategory = (document) => categories.find(([code]) => code === document.document_type)?.[1] || label(document.document_type);

export default function ClaimDocuments({ claim, request, onOpenPricing, uploadContext, onUploadClose, onUploaded }) {
  const [documents, setDocuments] = useState(null);
  const [contractSources, setContractSources] = useState(null);
  const [sourceError, setSourceError] = useState("");
  const [upload, setUpload] = useState(Boolean(uploadContext));
  const allowedCategories = uploadContext?.categories || (uploadContext?.category ? [uploadContext.category] : null);
  const categoryOptions = allowedCategories ? categories.filter(([code]) => allowedCategories.includes(code)) : categories;
  const fixedCategory = allowedCategories && categoryOptions.length === 1;
  const [category, setCategory] = useState(fixedCategory ? categoryOptions[0][0] : "");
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
  const claimPath = "/documents/claim/" + claim.canonical_claim_id;
  const load = useCallback(async (signal) => {
    const data = await request(claimPath, { signal });
    if (!signal?.aborted) setDocuments(data.documents);
  }, [request, claimPath]);

  useEffect(() => {
    if (uploadContext) return;
    const controller = new AbortController();
    load(controller.signal).catch((failure) => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [load, uploadContext]);

  useEffect(() => {
    if (uploadContext) return;
    const controller = new AbortController();
    request(`/contract-pricing/canonical-claims/${claim.canonical_claim_id}/benchmark-sources`, { signal: controller.signal })
      .then((sources) => { if (!controller.signal.aborted) setContractSources(sources); })
      .catch(() => { if (!controller.signal.aborted) setSourceError("Applicable contract sources could not be loaded."); });
    return () => controller.abort();
  }, [claim.canonical_claim_id, request, uploadContext]);

  useEffect(() => {
    if (upload) drawer.current.showModal();
  }, [upload]);

  async function retryList() {
    setBusy("reload");
    setError("");
    setNotice("");
    try { await load(); } catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  }

  function closeUpload() {
    drawer.current.close();
    setUpload(false);
    setFile(null);
    setCategory("");
    setUploadError("");
    onUploadClose?.();
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || !file || invalidFile || !category) return;
    const body = new FormData(event.currentTarget);
    body.set("file", file);
    body.set("document_type", category);
    setBusy("upload");
    setUploadError("");
    setError("");
    setNotice("");
    try {
      const result = await request(claimPath, { method: "POST", body });
      onUploaded?.(result);
      closeUpload();
      if (uploadContext) return;
      setNewDocument(result.is_duplicate ? null : result.document_id);
      setNotice(result.is_duplicate ? "This document is already linked to the claim." : "Document uploaded.");
      await load().catch((failure) => setError(failure.message));
    } catch (failure) {
      setUploadError(failure.message);
    } finally {
      setBusy("");
    }
  }

  function extraction(document) {
    return processing[document.document_id] || document.metadata?.document_intelligence_runs?.at(-1);
  }

  async function removeDocument(document) {
    if (busy || !window.confirm(`Remove "${document.document_name}" from this claim? The original file will be retained.`)) return;
    setBusy("remove");
    setError("");
    setNotice("");
    try {
      await request(claimPath + "/" + document.document_id, { method: "DELETE" });
      setDocuments((previous) => previous.filter(({ document_id }) => document_id !== document.document_id));
      setNotice("Document removed from this claim.");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy("");
    }
  }

  async function processDocument(document) {
    if (busy || extraction(document)?.processing_status === "PROCESSING") return;
    setReview(document);
    setReviewError("");
    setBusy("process");
    try {
      const { result } = await request("/document-intelligence/process/" + document.document_id, { method: "POST" });
      setProcessing((previous) => ({ ...previous, [document.document_id]: result }));
    } catch (failure) {
      setReviewError(failure.message);
      try {
        await load();
        setProcessing((previous) => {
          const next = { ...previous };
          delete next[document.document_id];
          return next;
        });
      } catch (refreshFailure) {
        setError(refreshFailure.message);
      }
    } finally {
      setBusy("");
    }
  }

  const reviewedDocument = documents?.find(({ document_id }) => document_id === review?.document_id) || review;
  const uploadedIds = new Set(documents?.map(({ document_id }) => document_id));
  const sharedSources = documents && Object.entries(contractSources || {}).filter(([id]) => !uploadedIds.has(id));

  return <>
    {!uploadContext && <>
    <section className="queue-panel claim-panel document-list">
      <div className="claim-panel-heading"><div><h2>Claim documents</h2><p>Manage documents and review extracted values for this claim.</p></div>
        <button className="primary-action" type="button" onClick={() => setUpload(true)} disabled={Boolean(busy)}>Upload document</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {documents === null ? error ? <button type="button" onClick={retryList}>Retry document list</button> : <p role="status">Loading documents...</p>
        : documents.length === 0 ? <p>No files uploaded directly to this claim.</p> :
          <div className="queue-table" tabIndex={0} role="region" aria-label="Claim documents">
            <table><thead><tr>{["Document", "Category", "Uploaded", "Processing status", "Actions"].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
              <tbody>{documents.map((document) => {
                const result = extraction(document);
                const status = result?.processing_status || "NOT_PROCESSED";
                return <tr key={document.document_id} className={document.document_id === newDocument ? "document-new" : undefined}>
                  <th scope="row">{document.document_name}</th><td>{documentCategory(document)}</td>
                  <td>{document.created_at ? uploadedDate.format(new Date(document.created_at)) : "Unavailable"}</td>
                  <td><span className={`claim-badge document-processing ${status.toLowerCase()}`}>{label(status)}</span></td>
                  <td><div className="document-row-actions">
                    <div>
                      {status !== "NOT_PROCESSED" && <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => { setReviewError(""); setReview(document); }}>
                        {status === "FAILED" ? "View failure details" : status === "PROCESSING" ? "View processing status" : "Review extraction"}
                      </button>}
                      {(status === "FAILED" || status === "PARTIAL" || status === "NOT_PROCESSED") && <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => processDocument(document)}>
                        {status === "NOT_PROCESSED" ? "Extract details" : "Retry processing"}
                      </button>}
                    </div>
                    <button className="text-action document-remove" type="button"
                      title="Remove from claim" aria-label={`Remove ${document.document_name} from claim`}
                      disabled={Boolean(busy) || status === "PROCESSING"} onClick={() => removeDocument(document)}>
                      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 10v6m4-6v6" />
                      </svg>
                    </button>
                  </div></td>
                </tr>;
              })}</tbody>
            </table>
          </div>}
      {busy && <p role="status">Working...</p>}
    </section>
    {(sharedSources?.length > 0 || sourceError) && <section className="queue-panel claim-panel" aria-label="Applicable contract sources">
      <h2>Applicable contract sources</h2>
      {sourceError && <p className="error" role="alert">{sourceError}</p>}
      {sharedSources?.length > 0 && <>
        <p>These documents support verified rates that apply to this claim.</p>
        <ul>{sharedSources.map(([id, name]) => <li key={id}>
          <button className="text-action" type="button" onClick={() => {
            setSourceError("");
            openContractSource(request, id).catch((failure) => setSourceError(failure.message));
          }}>{name}</button>
        </li>)}</ul>
      </>}
    </section>}
    {reviewedDocument && <DocumentReview key={reviewedDocument.document_id} document={reviewedDocument} category={documentCategory(reviewedDocument)}
      result={extraction(reviewedDocument)} working={busy === "process"} error={reviewError} request={request}
      onClose={() => setReview(null)} onRetry={() => processDocument(reviewedDocument)} onOpenPricing={onOpenPricing}/>}
    </>}
    {upload && <dialog className="document-drawer" ref={drawer} aria-labelledby="document-drawer-title" onCancel={(event) => {
      event.preventDefault();
      if (!busy) closeUpload();
    }}>
      <form className="claim-action-form document-upload" onSubmit={submit} aria-busy={busy === "upload"}>
        <div className="document-drawer-body">
          <div className="claim-panel-heading">
            <h2 id="document-drawer-title">{uploadContext?.title || "Upload document"}</h2>
            <button className="text-action document-close" type="button" aria-label="Close upload drawer" onClick={closeUpload} disabled={Boolean(busy)}>×</button>
          </div>
          <p>{uploadContext?.description || "Add a document to this claim for processing and evidence review."}</p>
          <div className="document-field">
            <strong>Linked claim</strong>
            <div className="document-claim-context"><strong>{formatClaimId(claim.external_claim_id || claim.source_claim_id)}</strong><span className="claim-badge completed">Intake validated</span></div>
          </div>
          <div className="document-field">
            <label htmlFor="document-file">Document file <span aria-hidden="true">*</span></label>
            <input hidden ref={fileInput} id="document-file" type="file" accept=".pdf,.doc,.docx,.xlsx,.png,.jpg,.jpeg" disabled={Boolean(busy)}
              onChange={(event) => { setFile(event.target.files[0] || null); setUploadError(""); }} />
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
            {fixedCategory ? <div><strong>Category</strong><p>{categoryOptions[0][1]}</p></div> : <>
            <label htmlFor="document-type">Category <span aria-hidden="true">*</span></label>
            <select id="document-type" value={category} required disabled={Boolean(busy)} onChange={(event) => setCategory(event.target.value)}>
              <option value="" disabled>Select a category</option>
              {categoryOptions.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
            </>}
          </div>
          <div className="document-field">
            <label htmlFor="document-notes">Notes (optional)</label>
            <textarea id="document-notes" name="notes" rows={3} readOnly={Boolean(busy)} placeholder="Add context for the reviewer" />
          </div>
          {uploadError && <p className="error" role="alert">{uploadError}</p>}
        </div>
        <div className="document-drawer-actions">
          <button type="button" onClick={closeUpload} disabled={Boolean(busy)}>Cancel</button>
          <button className="primary-action" type="submit" disabled={!file || !category || Boolean(invalidFile) || Boolean(busy)}>{busy === "upload" ? "Uploading..." : "Upload document"}</button>
        </div>
      </form>
    </dialog>}
  </>;
}
