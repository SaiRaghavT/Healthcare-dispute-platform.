import React, { useCallback, useEffect, useState } from "react";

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

export default function ClaimDocuments({ claim, request }) {
  const [documents, setDocuments] = useState(null);
  const [upload, setUpload] = useState(true);
  const [file, setFile] = useState(null);
  const invalidFile = file && (!file.size || file.size > 25 * 1024 * 1024 || !/\.(pdf|docx|xlsx|png|jpe?g)$/i.test(file.name));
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

  async function perform(action, operation) {
    setBusy(action);
    setError("");
    setNotice("");
    try { await operation(); } catch (failure) { setError(failure.message); }
    finally { setBusy(""); }
  }

  function closeUpload() {
    setUpload(false);
    setFile(null);
    setError("");
  }

  function submit(event) {
    event.preventDefault();
    if (busy) return;
    const body = new FormData(event.currentTarget);
    const file = body.get("file");
    if (!file?.size || file.size > 25 * 1024 * 1024) {
      setError("Choose a non-empty document up to 25 MB.");
      return;
    }
    perform("upload", async () => {
      const result = await request(claimPath, { method: "POST", body });
      closeUpload();
      setAssessment(null);
      setNotice(result.is_duplicate ? "This document is already linked to the claim." : "Document uploaded.");
      await load();
    });
  }

  function inspect(document, mode) {
    perform(mode, async () => {
      const id = document.document_id;
      const result = mode === "versions"
        ? await request("/documents/" + id + "/versions")
        : (await request("/document-intelligence/process/" + id, { method: "POST" })).result;
      setInspection({ name: document.document_name, mode, result });
      if (mode === "process") setAssessment(null);
    });
  }

  return <>
    <div className={upload ? "claim-overview document-layout" : undefined}>
    <section className="queue-panel claim-panel">
      <div className="claim-panel-heading"><h2>Claim documents</h2>
        {!upload && <button className="primary-action" type="button" onClick={() => setUpload(true)} disabled={Boolean(busy)}>Upload document</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {documents === null ? error ? <button type="button" onClick={() => perform("reload", () => load())}>Retry document list</button> : <p role="status">Loading documents...</p>
        : documents.length === 0 ? <p>No documents linked to this claim.</p> :
          <div className="queue-table" tabIndex={0} role="region" aria-label="Claim documents">
            <table><thead><tr><th scope="col">Document</th><th scope="col">Category</th><th scope="col">Actions</th></tr></thead>
              <tbody>{documents.map((document) => <tr key={document.document_id}>
                <th scope="row">{document.document_name}</th><td>{categories.find(([code]) => code === document.document_type)?.[1] || label(document.document_type)}</td>
                <td><button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => inspect(document, "versions")}>Version history</button>
                  <button className="text-action" type="button" disabled={Boolean(busy)} onClick={() => inspect(document, "process")}>Process document</button></td>
              </tr>)}</tbody>
            </table>
          </div>}
      {inspection && <div className="intake-result">
        <div className="claim-panel-heading"><h3>{inspection.name}</h3><button type="button" onClick={() => setInspection(null)}>Close details</button></div>
        {inspection.mode === "versions" ? <ul>{inspection.result.versions.map((version) => <li key={version.document_version_id}>Version {version.version_number}{version.version_notes ? " · " + version.version_notes : ""}</li>)}</ul>
          : <>
            <p>Extraction status: {label(inspection.result.processing_status)}. Review extracted values against the source.</p>
            {inspection.result.processing_warnings.length > 0 && <ul>{inspection.result.processing_warnings.map((warning) => <li key={warning}>{label(warning)}</li>)}</ul>}
            <div className="queue-table" tabIndex={0} role="region" aria-label="Extracted information">
              <table><thead><tr><th scope="col">Field</th><th scope="col">Extracted value</th><th scope="col">Source</th></tr></thead>
                <tbody>{inspection.result.extracted_entities.map((entity, index) => <tr key={index}>
                  <th scope="row">{label(entity.field_name)}</th><td>{entity.extracted_value}</td><td>Page {entity.page_number}{entity.source_context && <p>{entity.source_context}</p>}</td>
                </tr>)}</tbody>
              </table>
            </div>
          </>}
      </div>}
      {busy && <p role="status">Working...</p>}
    </section>
      {upload && <section className="queue-panel claim-panel">
        <h2>Upload document</h2>
        <form className="claim-action-form document-upload" onSubmit={submit} aria-busy={busy === "upload"}>
        <p className="document-claim-context">Linked claim: <strong>{claim.external_claim_id || claim.source_claim_id}</strong></p>
        <label htmlFor="document-file">Document file</label>
        <input id="document-file" name="file" type="file" accept=".pdf,.docx,.xlsx,.png,.jpg,.jpeg" required
          aria-invalid={Boolean(invalidFile)} aria-describedby={invalidFile ? "document-file-help document-file-error" : "document-file-help"}
          onChange={(event) => setFile(event.target.files[0] || null)}/>
        <p id="document-file-help">PDF, DOCX, XLSX, PNG or JPEG · Maximum 25 MB</p>
        {invalidFile && <p id="document-file-error" className="error" role="alert">Choose a supported, non-empty file up to 25 MB.</p>}
        <label htmlFor="document-type">Category</label>
        <select id="document-type" name="document_type">{categories.map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select>
        <label htmlFor="document-notes">Notes (optional)</label>
        <textarea id="document-notes" name="notes" rows={3} placeholder="Add details about this document (optional)"/>
        <div className="intake-actions">
          <button type="button" onClick={closeUpload} disabled={Boolean(busy)}>Cancel</button>
          <button className="primary-action" type="submit" disabled={!file || Boolean(invalidFile) || Boolean(busy)}>{busy === "upload" ? "Uploading..." : "Upload document"}</button>
        </div>
      </form>
      </section>}
    </div>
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
