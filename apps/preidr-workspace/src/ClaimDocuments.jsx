import React, { useCallback, useEffect, useRef, useState } from "react";
import { formatDocName } from "./claimDisplay.js";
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

export default function ClaimDocuments({ claim, request, onOpenPricing, uploadContext, onUploadClose, onUploaded, onContractExtracted, onClose }) {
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
  const [uploadedDocument, setUploadedDocument] = useState(null);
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
    const controller = new AbortController();
    load(controller.signal).catch((failure) => { if (!controller.signal.aborted) setError(failure.message); });
    return () => controller.abort();
  }, [load]);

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
    setUploadedDocument(null);
    setReview(null);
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
      setUploadedDocument({
        ...result,
        document_name: result.document_name || file.name,
        document_type: result.document_type || category,
        mime_type: result.mime_type || file.type || (/\.pdf$/i.test(file.name) ? "application/pdf" : ""),
      });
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
    setUpload(true);
    setReview(document);
    setReviewError("");
    setBusy("process");
    try {
      const { result } = await request("/document-intelligence/process/" + document.document_id, { method: "POST" });
      setProcessing((previous) => ({ ...previous, [document.document_id]: result }));
      if (["CONTRACT_DOCUMENT", "CONTRACT", "PROVIDER_CONTRACT", "CONTRACT_AMENDMENT"].includes(document.document_type) &&
          ["COMPLETED", "PARTIAL"].includes(result.processing_status)) {
        onContractExtracted?.();
      }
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
  const savedDocuments = documents?.filter((document) => !allowedCategories ||
    allowedCategories.includes(document.document_type));
  const uploadedIds = new Set(documents?.map(({ document_id }) => document_id));
  const sharedSources = documents && Object.entries(contractSources || {}).filter(([id]) => !uploadedIds.has(id));
  const uploadHeading = <div className="claim-panel-heading document-upload-heading">
    <h2 id="document-drawer-title">{uploadContext?.title || "Upload document"}</h2>
    <button className="text-action document-close" type="button" aria-label="Close upload drawer" onClick={closeUpload} disabled={Boolean(busy)}>×</button>
  </div>;

  return <>
    {!uploadContext && <>
    <section className="queue-panel claim-panel document-list">
      <div className="claim-panel-heading"><div><h2>Claim documents</h2><p>Manage documents and review extracted values for this claim.</p></div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          <button className="primary-action" type="button" onClick={() => setUpload(true)} disabled={Boolean(busy)}>Upload document</button>
          {onClose && <button className="text-action document-close" type="button" aria-label="Close claim documents" onClick={onClose}>×</button>}
        </div>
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
                  <th scope="row">{formatDocName(document.document_name)}</th><td>{documentCategory(document)}</td>
                  <td>{document.created_at ? uploadedDate.format(new Date(document.created_at)) : "Unavailable"}</td>
                  <td><span className={`claim-badge document-processing ${status.toLowerCase()}`}>{label(status)}</span></td>
                  <td><div className="document-row-actions">
                    <div>
                      {status !== "NOT_PROCESSED" && <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => { setReviewError(""); setReview(document); setUpload(true); }}>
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
    </>}
    {upload && <dialog className={review ? "document-drawer document-upload-drawer document-extraction-drawer" : "document-drawer document-upload-drawer"} ref={drawer} aria-labelledby="document-drawer-title" onCancel={(event) => {
      event.preventDefault();
      if (!busy) closeUpload();
    }}>
      {uploadedDocument || review ? <>
        <div className="document-drawer-body">
          {uploadHeading}
          {uploadedDocument && <>
            <p role="status">{uploadedDocument.is_duplicate ? "This file is already linked to the claim." : "Document uploaded and linked to the claim."}</p>
            <p>{uploadedDocument.document_name}</p>
          </>}
          <button className="text-action" type="button" aria-expanded={Boolean(review)} aria-controls={review ? "upload-extraction" : undefined} disabled={Boolean(busy)} onClick={() => {
            if (review) {
              setReview(null);
            } else if (extraction(uploadedDocument)) {
              setReviewError("");
              setReview(uploadedDocument);
            } else {
              processDocument(uploadedDocument);
            }
          }}>{review ? "Hide extraction" : extraction(uploadedDocument) ? "View extraction" : "Extract details"}</button>
        </div>
        {review && <div id="upload-extraction"><DocumentReview key={reviewedDocument.document_id} document={reviewedDocument} category={documentCategory(reviewedDocument)}
          result={extraction(reviewedDocument)} working={busy === "process"} error={reviewError} request={request}
          onRetry={() => processDocument(reviewedDocument)} onClose={closeUpload} onOpenPricing={onOpenPricing} /></div>}
        <div className="document-drawer-actions">
          <button type="button" onClick={closeUpload} disabled={Boolean(busy)}>Done</button>
        </div>
      </> : <form className="claim-action-form document-upload" onSubmit={submit} aria-busy={busy === "upload"}>
        <div className="document-drawer-body">
          {uploadHeading}
          <p>{uploadContext?.description || "Add a document to this claim for processing and evidence review."}</p>
          {error && <div role="alert">
            <p>{error}</p>
            <button type="button" onClick={retryList} disabled={Boolean(busy)}>Retry saved documents</button>
          </div>}
          {!documents && !error && <p role="status">Loading saved documents...</p>}
          {savedDocuments?.length > 0 && <section className="saved-documents" aria-labelledby="saved-documents-title">
            <h3 id="saved-documents-title">Saved documents</h3>
            <ul>{savedDocuments.map((document) => <li className="document-file-row" key={document.document_id}>
              <div className="saved-document-info">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                  <path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6" />
                </svg>
                <div><strong>{document.document_name}</strong><small>{documentCategory(document)}</small></div>
              </div>
              <button className="saved-document-action" type="button" disabled={Boolean(busy)}
                aria-label={`${extraction(document) ? "View extraction for" : "Extract details from"} ${document.document_name}`} onClick={() => {
                if (!extraction(document)) {
                  processDocument(document);
                  return;
                }
                setReviewError("");
                setReview(document);
              }}>{extraction(document) ? "View extraction" : "Extract details"}</button>
            </li>)}</ul>
          </section>}
          <div className="document-field">
              <strong className="document-field-label">Linked claim</strong>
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
            {fixedCategory ? <><strong className="document-field-label">Category</strong><p className="document-category-value">{categoryOptions[0][1]}</p></> : <>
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
      </form>}
    </dialog>}
  </>;
}
