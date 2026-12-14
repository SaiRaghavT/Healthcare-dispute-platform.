import React, { useEffect, useState } from "react";
import { openContractSource } from "./openContractSource.js";

const milestoneTypes = {
  OPEN_NEGOTIATION_NOTICE_SENT: "Open negotiation notice sent",
  OPEN_NEGOTIATION_GATEWAY_SUBMITTED: "Open negotiation submitted in the Gateway",
  OPEN_NEGOTIATION_CLOSED: "Open negotiation closed",
  IDR_INITIATION_SUBMITTED: "Federal IDR initiated",
  IDR_ENTITY_SELECTED: "Certified IDR entity selected",
  OFFER_SUBMITTED: "Offer submitted",
  PAYMENT_DETERMINATION_ISSUED: "Payment determination issued",
  PAYMENT_COMPLETED: "Payment completed",
};

export default function ReceiptEvidenceForm({ claimId, disputeId, request, onUploadDocument, documentRevision, onRecorded, onCancel, milestone = false }) {
  const [documents, setDocuments] = useState(null);
  const [documentId, setDocumentId] = useState("");
  const [versions, setVersions] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const document = documents?.find((item) => item.document_id === documentId);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    request("/documents/claim/" + claimId, { signal }).then(({ documents: items }) => {
      if (!signal.aborted) setDocuments(items.filter((item) => milestone && disputeId ? item.dispute_id === disputeId : !item.dispute_id || item.dispute_id === disputeId));
    }).catch((failure) => {
      if (!signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [claimId, disputeId, request, documentRevision, milestone]);

  useEffect(() => {
    if (!documentId) return;
    const controller = new AbortController();
    const { signal } = controller;
    request(`/documents/${documentId}/versions`, { signal }).then(({ versions: items }) => {
      if (!signal.aborted) setVersions(items.filter((item) => /^[a-f0-9]{64}$/.test(item.content_sha256)));
    }).catch((failure) => {
      if (!signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [documentId, request]);

  async function submit(event) {
    event.preventDefault();
    if (busy || !document) return;
    const fields = new FormData(event.currentTarget);
    const version = versions?.find((item) => String(item.version_number) === fields.get("version"));
    if (!version) return;
    setBusy(true);
    setError("");
    try {
      await request(`/deadline-intelligence/claims/${claimId}/events`, {
        method: "POST",
        body: {
          event_type: fields.get("event_type"),
          event_date: fields.get("event_date"),
          dispute_id: document.dispute_id || null,
          document_id: documentId,
          document_version: version.version_number,
          document_sha256: version.content_sha256,
          source_reference: fields.get("source_reference").trim(),
        },
      });
      onRecorded();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <>
    {error && <p className="error" role="alert">{error}</p>}
    {documents === null && !error && <p role="status">Loading claim documents…</p>}
    {documents?.length === 0 && <p>{milestone ? "No documents are linked to this dispute. Add the supporting record to the dispute before recording a milestone." : "Upload proof showing when the provider received the initial payment or denial."}</p>}
    {documents?.length > 0 && <form className="claim-action-form" onSubmit={submit} aria-busy={busy}>
      <fieldset className="benchmark-fields" disabled={busy}>
        <label>Evidence document <select required value={documentId} onChange={(event) => {
          setVersions(null);
          setError("");
          setDocumentId(event.target.value);
        }}>
          <option value="">Select a claim document</option>
          {documents.map((item) => <option key={item.document_id} value={item.document_id}>{item.document_name}</option>)}
        </select></label>
        {document && <button type="button" className="text-action" onClick={() =>
          openContractSource(request, documentId).catch((failure) => setError(failure.message))}>Open document preview</button>}
        {documentId && versions === null && !error && <p role="status">Loading document versions…</p>}
        {versions?.length === 0 && <p>This document has no available evidence version. Select another document.</p>}
        {versions?.length > 0 && <label>Evidence version <select key={documentId} name="version" required
          defaultValue={versions.length === 1 ? String(versions[0].version_number) : ""}>
          <option value="">Select a document version</option>
          {versions.map((item) => <option key={item.document_version_id} value={item.version_number}>Version {item.version_number}</option>)}
        </select></label>}
        <label>{milestone ? "Milestone" : "Receipt event"} <select name="event_type" required defaultValue="">
          <option value="">{milestone ? "Select the event" : "Select what was received"}</option>
          {milestone ? (disputeId
            ? Object.entries(milestoneTypes).map(([value, title]) => <option key={value} value={value}>{title}</option>)
            : <option value="OPEN_NEGOTIATION_NOTICE_SENT">{milestoneTypes.OPEN_NEGOTIATION_NOTICE_SENT}</option>) : <>
            <option value="INITIAL_PAYMENT_RECEIVED">Initial payment received</option>
            <option value="DENIAL_NOTICE_RECEIVED">Denial notice received</option>
          </>}
        </select></label>
        <label>{milestone ? "Date the event occurred" : "Date actually received"} <input name="event_date" type="date" required /></label>
        <label>Source reference <input name="source_reference" required maxLength={256} placeholder="Page or section showing the date" /></label>
        <label><input type="checkbox" required /> I checked the date against the source.</label>
      </fieldset>
      <button className="primary-action" type="submit" disabled={busy || !versions?.length}>
        {busy ? "Saving…" : milestone ? "Save reviewed milestone" : "Save reviewed receipt"}
      </button>
    </form>}
    {!milestone && <button type="button" className="text-action evidence-upload-action" disabled={busy} onClick={() => onUploadDocument({
      title: "Upload proof of payment or denial receipt", category: "ADDITIONAL_SUPPORTING_EVIDENCE",
      description: "Choose a receipt, portal confirmation, or dated delivery record that identifies this claim and shows the date the provider actually received the initial payment or denial.",
      onUploaded: (uploaded) => {
        if (uploaded.document_id !== documentId) setVersions(null);
        setError("");
        setDocumentId(uploaded.document_id);
      },
    })}>Upload proof of receipt</button>}
    <button type="button" className="text-action" onClick={onCancel} disabled={busy}>Cancel</button>
  </>;
}
