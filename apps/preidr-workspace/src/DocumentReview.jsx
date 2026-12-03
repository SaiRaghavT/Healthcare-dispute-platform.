import React, { useEffect, useRef, useState } from "react";

const readable = (value) => value?.replaceAll("_", " ").toLowerCase();
const needsReview = (field) => field.confidence != null && Number(field.confidence) < 0.5;

function contractHighlights(preview) {
  const lines = (preview || "").split(/\r?\n/).map((line) => line.trim());
  const rates = lines.filter((line) =>
    /\$\s*\d/.test(line) && /\b(?:CPT|HCPCS|allowed amount|reimbursement rate|payment rate|contract rate|fee schedule)\b/i.test(line)
  );
  return [...new Set([
    ...rates.slice(0, 3),
    lines.find((line) => /^payer\s*:/i.test(line)),
    lines.find((line) => /^(?:demo )?provider\s*:/i.test(line)),
    lines.find((line) => /^(?:effective|end|expiration) date\b/i.test(line)),
    lines.find((line) => /^amount basis\s*:/i.test(line)),
    lines.find((line) => /^applicability\s*:/i.test(line)),
  ].filter(Boolean))];
}

export default function DocumentReview({ document, category, result, working, error, request, onClose, onRetry, onOpenPricing }) {
  const isContract = ["CONTRACT_DOCUMENT", "CONTRACT", "PROVIDER_CONTRACT", "CONTRACT_AMENDMENT"].includes(document.document_type);
  const isWord = ["application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"].includes(document.mime_type);
  const canPreview = isWord || document.mime_type === "application/pdf";
  const sourceLabel = (field) => {
    if (isWord) return field.source_context ? "Document text" : "Source location unavailable";
    return field.page_number ? `Page ${field.page_number}` : "Source location unavailable";
  };
  const dialog = useRef(null);
  const [selected, setSelected] = useState(null);
  const [preview, setPreview] = useState({ loading: canPreview });
  const fields = result?.extracted_entities || [];
  const field = fields[selected] || fields[0];
  const highlights = isContract ? contractHighlights(result?.ocr_preview) : [];
  const warnings = result?.processing_warnings || [];
  const failed = Boolean(error || result?.processing_status === "FAILED");
  const partial = result?.processing_status === "PARTIAL";
  const processing = working || (!error && result?.processing_status === "PROCESSING");
  const reviewing = warnings.includes("LOW_CONFIDENCE_REVIEW_REQUIRED");

  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    if (!canPreview) return;
    const controller = new AbortController();
    let url;
    request("/document-intelligence/preview/" + document.document_id, { asBlob: true, signal: controller.signal }).then(async (blob) => {
      if (isWord) {
        const text = await blob.text();
        if (!controller.signal.aborted) setPreview({ text });
        return;
      }
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setPreview({ url });
    }).catch((failure) => {
      if (!controller.signal.aborted) setPreview({ error: failure.message });
    });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [canPreview, document.document_id, isWord, request]);

  function close() {
    dialog.current.close();
    onClose();
  }

  return <dialog className="document-review" ref={dialog} aria-labelledby="document-review-title" onCancel={(event) => {
    event.preventDefault();
    close();
  }}>
    <header className="document-review-header">
      <div className="claim-panel-heading">
        <h2 id="document-review-title">Review document</h2>
        <button className="text-action document-close" type="button" onClick={close} aria-label="Close document review">×</button>
      </div>
      <div className="document-review-meta">
        <strong>{document.document_name}</strong>
        <span className="claim-badge">{category}</span>
        <span>A09 · Document processing and extraction</span>
        <span role="status" className={reviewing || failed || partial ? "claim-badge review-warning" : "claim-badge"}>
          {processing ? "Processing…" : failed ? "Extraction failed" : partial ? "Partial extraction" : reviewing ? "Review needed" : result ? "Extraction complete" : "Extraction unavailable"}
        </span>
      </div>
    </header>
    <div className="document-review-panes">
      <section aria-label="Source document">
        <h3>Source document</h3>
        {preview.url && <iframe className="document-pdf" title="Original PDF" key={field?.page_number || 1}
          src={preview.url + "#page=" + (field?.page_number || 1)}/>}
        {preview.text && <div className="document-word-preview">
          <strong>Word text preview</strong>
          <div>{preview.text}</div>
        </div>}
        <div className="document-source">
          {!preview.url && !preview.text && <strong role="status">{preview.loading ? "Loading document preview…" : preview.error || "Original preview unavailable"}</strong>}
          {field?.source_context ? <>
            <p>{sourceLabel(field)} · Extracted source excerpt</p>
            <blockquote>{field.source_context}</blockquote>
          </> : processing ? <p>Source references will appear when processing finishes.</p>
            : field && <p>No source excerpt is available for the selected field.</p>}
        </div>
      </section>
      <section aria-label="Extraction results" aria-busy={processing}>
        <h3>Extraction results</h3>
        {processing ? <p role="status">Processing the document and extracting fields…</p> : failed ? <div role="alert">
          <p>{error || "The document could not be processed."}</p>
          {result?.processing_error && <p>Recorded failure: {result.processing_error}</p>}
        </div> : <>
          {partial && <p className="review-warning">
            {fields.length} {fields.length === 1 ? "field extracted" : "fields extracted"}. Check the processing warnings and compare extracted values with the source.
          </p>}
          {warnings.length > 0 && <h4>Processing warnings</h4>}
          {warnings.length > 0 && <ul className="document-review-warnings">{warnings.map((warning) => <li key={warning}>{readable(warning)}</li>)}</ul>}
          {highlights.length > 0 && <div className="document-contract-highlights">
            <h4>Contract highlights</h4>
            <ul>{highlights.map((line) => <li key={line}>{line}</li>)}</ul>
          </div>}
          {isContract && <>
            <p>Review and verify rates and other pricing terms in Contract &amp; Pricing.</p>
            <button className="text-action" type="button" onClick={() => {
              close();
              onOpenPricing();
            }}>Open Contract &amp; Pricing</button>
          </>}
          {fields.length === 0 ? !isContract && <p>No structured fields were extracted.</p> : <>
            <h4>Structured fields</h4>
            <div className="queue-table" role="region" aria-label="Extracted values" tabIndex={0}>
              <table><thead><tr><th scope="col">Field</th><th scope="col">Extracted value</th><th scope="col">Source</th></tr></thead>
                <tbody>{fields.map((item, index) => <tr key={index} className={item === field ? "review-selected" : undefined}>
                  <th scope="row">{readable(item.field_name)}<small>{needsReview(item) ? "Check against source" : "Extracted"}</small></th>
                  <td>{item.extracted_value}</td>
                  <td><button className="text-action" type="button" aria-pressed={item === field} onClick={() => setSelected(index)}>{sourceLabel(item)}</button></td>
                </tr>)}</tbody>
              </table>
            </div>
            <div className="document-field-details">
              <h3>Field details</h3>
              {needsReview(field) && <p className="review-warning">Review needed · Check the low-confidence value against the source.</p>}
              <dl className="claim-facts">
                <div><dt>Field</dt><dd>{readable(field.field_name)}</dd></div>
                <div><dt>Extracted value</dt><dd>{field.extracted_value}</dd></div>
                <div><dt>Source</dt><dd>{sourceLabel(field)}</dd></div>
              </dl>
            </div>
          </>}
        </>}
      </section>
    </div>
    <footer className="document-drawer-actions">
      {(failed || partial) && !processing && result?.processing_status !== "PROCESSING" && <button className="text-action" type="button" onClick={() => {
        setSelected(null);
        onRetry();
      }}>Retry processing</button>}
      <button className="primary-action" type="button" onClick={close}>Close</button>
    </footer>
  </dialog>;
}
