import React, { useEffect, useRef, useState } from "react";

function dollarAmount(value, currency) {
  if (value == null) return "—";
  if (!/^[A-Z]{3}$/.test(currency || "")) return String(value);
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(value);
}

function barWidth(value, max) {
  if (value == null || !Number.isFinite(Number(value)) || max <= 0) return 0;
  return Math.max(0, Math.min(100, Number(value) / max * 100));
}

function AmountBar({ label, value, currency, max, tone }) {
  return <span className={`pricing-amount pricing-amount--${tone}`}>
    <span className="pricing-amount-label"><span className="claim-kpi-label">{label}</span><strong className="claim-kpi-value">{dollarAmount(value, currency)}</strong></span>
    <span className="pricing-bar-track" aria-hidden="true">
      {value != null && <span className="pricing-bar-fill" style={{ width: barWidth(value, max) + "%" }} />}
    </span>
  </span>;
}

function RateSources({ rows, benchmarks, busy, onReview }) {
  return <ul className="pricing-source-list">{rows.map(({ item, codes }) => {
    const benchmark = benchmarks.get(item.candidate_id);
    return <li key={item.candidate_id}>
      <div className="pricing-source-header">
        <div>
          <strong>{item.candidate_value}</strong>
          <span>{benchmark ? "Verified" : item.review_status === "PENDING_REVIEW" ? "Needs review" : "Unavailable"}
            {benchmark ? ` · ${benchmark.modifiers.length ? "Modifiers " + benchmark.modifiers.join(", ") : "No modifiers"} · v${benchmark.benchmark_version}` : ""}
          </span>
        </div>
        {(benchmark || (item.review_status === "PENDING_REVIEW" && codes.length > 0)) &&
          <button className="text-action" type="button" disabled={busy} onClick={() => onReview(item)}>
            {benchmark ? "Correct rate" : "Review rate"}
          </button>}
      </div>
      <p className="pricing-source-location">{item.file_name || "Source document"}{item.page_number ? ` · Page ${item.page_number}` : ""}</p>
      <blockquote className="contract-quote">{item.source_text}</blockquote>
    </li>;
  })}</ul>;
}

function LineContext({ line, rows, benchmarks, sourceNames, busy, onReview, onOpenDocuments, onUploadPricing }) {
  const heading = useRef(null);
  const code = [line.service_code, ...line.modifiers].filter(Boolean).join("-");
  const benchmark = line.benchmark;
  const linkedSource = rows.some(({ item }) => item.candidate_id === benchmark?.benchmark_id);
  useEffect(() => {
    heading.current.scrollIntoView({ block: "nearest", behavior: "instant" });
  }, [line.key]);

  return <section id="pricing-line-context" className="queue-panel claim-panel pricing-context" aria-labelledby="pricing-context-title">
    <header ref={heading} className="claim-panel-heading">
      <div>
        <h3 id="pricing-context-title">Line {line.displayLine}{code ? ` · ${code}` : ""}</h3>
        {line.title !== `Service line ${line.displayLine}` && <p>{line.title}</p>}
      </div>
      {benchmark && <small>Effective {benchmark.effective_from}{benchmark.effective_to ? ` to ${benchmark.effective_to}` : ""}</small>}
    </header>
    <section aria-label="Rate sources" className="pricing-context-sources">
      <h4>Rate sources</h4>
      {rows.length > 0 && <RateSources rows={rows} benchmarks={benchmarks} busy={busy} onReview={onReview} />}
      {benchmark && !linkedSource && <div>
        <strong>{sourceNames[benchmark.source_document_id] || "Verified rate source"}{benchmark.source_page ? ` · Page ${benchmark.source_page}` : ""}</strong>
        <blockquote className="contract-quote">{benchmark.source_text || "Source excerpt unavailable."}</blockquote>
      </div>}
      {!benchmark && rows.length === 0 && <>
        <p>No rate excerpt is linked to this service line.</p>
        <button type="button" className="claim-upload-button evidence-upload-action" disabled={busy} onClick={onUploadPricing}>Upload</button>
        <button type="button" className="text-action" disabled={busy} onClick={onOpenDocuments}>Open Documents</button>
      </>}
    </section>
  </section>;
}

export default function ClaimPricingVisual({ lineBenchmarks, claimLines, analysis, rateRows, verifiedBenchmarks, sourceNames = {}, busy, onReview, onOpenDocuments, onUploadPricing }) {
  const [selectedLine, setSelectedLine] = useState(null);
  const hasCurrentAnalysis = analysis?.analysis_status === "COMPLETED" && !analysis.review_status;
  const financial = hasCurrentAnalysis ? analysis.financial : null;
  const lines = lineBenchmarks.map((line, index) => {
    const detail = claimLines?.find(({ line_number }) => line_number === line.line_number);
    const payment = financial?.lines?.find(({ line_number }) => line_number === line.line_number);
    const currency = line.benchmark?.currency || payment?.currency || financial?.currency;
    const paymentCurrency = payment?.currency || financial?.currency;
    return {
      ...line,
      key: line.line_number == null ? `unassigned-${index}` : String(line.line_number),
      displayLine: line.line_number ?? index + 1,
      title: detail?.service_description || `Service line ${line.line_number ?? index + 1}`,
      expected: line.benchmark?.expected_allowed_amount,
      allowed: !line.benchmark || paymentCurrency === currency ? payment?.allowed_amount : null,
      currency,
    };
  });
  const selected = lines.find(({ key }) => key === selectedLine);
  const selectedRows = selected ? rateRows.filter(({ codes }) => codes.includes(selected.service_code)) : [];
  const unmatchedRows = rateRows.filter(({ codes }) => !lines.some(({ service_code }) => codes.includes(service_code)));
  const benchmarks = new Map(verifiedBenchmarks.map((benchmark) => [benchmark.benchmark_id, benchmark]));
  const scaleByCurrency = new Map();
  for (const line of lines) {
    const max = Math.max(scaleByCurrency.get(line.currency) || 0, Number(line.expected) || 0, Number(line.allowed) || 0);
    scaleByCurrency.set(line.currency, max);
  }

  return <>
    {lines.length > 0 && <section className="pricing-visual" aria-label="Service line pricing">
      <div className="claim-kpis pricing-card-grid">
        {lines.map((line) => {
          const max = scaleByCurrency.get(line.currency);
          const pendingAmounts = [...new Set(rateRows.filter(({ item, codes }) =>
            item.review_status === "PENDING_REVIEW" && codes.includes(line.service_code)
          ).map(({ item }) => item.candidate_value))];
          return <button key={line.key} type="button" className="claim-kpi-card pricing-line-card"
            aria-expanded={selected?.key === line.key} aria-controls={selected?.key === line.key ? "pricing-line-context" : undefined}
            onClick={() => setSelectedLine((current) => current === line.key ? null : line.key)}>
            <span className="pricing-card-top">
              <span className="claim-kpi-label">{[line.service_code, ...line.modifiers].filter(Boolean).join("-") || `Line ${line.displayLine}`}</span>
              <span className={`claim-badge pricing-card-status${line.benchmark ? " completed" : " contract-status pending_review"}`}>{line.benchmark ? "Rate verified" : line.status}</span>
            </span>
            <strong className="claim-kpi-value">{line.title}</strong>
            {pendingAmounts.length > 0 && <span className="pricing-amount-label">
              <span className="claim-kpi-label">Extracted · Needs review</span>
              <strong>{pendingAmounts.join(" / ")}</strong>
            </span>}
            <AmountBar label="Verified contract rate" value={line.expected} currency={line.currency} max={max} tone="contract" />
            <AmountBar label="Payer allowed" value={line.allowed} currency={line.currency} max={max} tone="payer" />
          </button>;
        })}
      </div>
      {selected && <LineContext line={selected} rows={selectedRows} benchmarks={benchmarks}
        sourceNames={sourceNames} busy={busy} onReview={onReview} onOpenDocuments={onOpenDocuments} onUploadPricing={onUploadPricing} />}
    </section>}
    {unmatchedRows.length > 0 && <details className="contract-references">
      <summary>Other extracted rates ({unmatchedRows.length})</summary>
      <RateSources rows={unmatchedRows} benchmarks={benchmarks} busy={busy} onReview={onReview} />
    </details>}
  </>;
}
