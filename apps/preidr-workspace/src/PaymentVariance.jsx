import React, { useState } from "react";

const assessmentDate = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });
const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : "Unavailable";
function amount(value, currency) {
  if (value == null) return "Unavailable";
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return String(value);
  return new Intl.NumberFormat("en-US", { style: "currency", currency, currencyDisplay: "code" }).format(value);
}

export default function PaymentVariance({
  analysis, analysisId, assessments = [], claimLines, loading, loadFailed, running, onRun, onOpenAnalysis, onOpenPricing,
}) {
  const [selectedId, setSelectedId] = useState("");
  const latest = assessments.find((item) => item.is_latest) || assessments[0];
  const selected = assessments.find((item) => item.assessment_id === selectedId) || latest;
  const findings = selected?.findings || [];
  const noUnderpayment = selected?.assessment_status === "COMPLETED"
    && selected.finding_counts?.POTENTIAL_UNDERPAYMENT === 0;
  const financial = analysis?.financial;
  const needsBenchmark = findings.some((finding) => finding.finding_type === "INSUFFICIENT_EVIDENCE" && !finding.benchmark_id);

  return <section className="payment-variance" aria-labelledby="payment-variance-title" aria-busy={loading || running}>
    <header className="queue-panel payment-header">
      <div>
        <h2 id="payment-variance-title">Payment Variance</h2>
        <p>Compare the payer’s remittance with the applicable contract rate.</p>
      </div>
      {analysisId ? <button className="primary-action" type="button" disabled={running || loading} onClick={() => {
        setSelectedId("");
        onRun();
      }}>
        {running ? "Running check…" : latest ? "Re-run underpayment check" : "Run underpayment check"}
      </button> : <button type="button" onClick={onOpenAnalysis}>Go to Claim &amp; Analysis</button>}
    </header>

    <div className="payment-overview">
      <section className="queue-panel payment-outcome" aria-label="Underpayment outcome">
        <div className="payment-outcome-heading">
          <h3>Potential underpayment</h3>
          {selected && <span className={`claim-badge payment-status ${selected.assessment_status?.toLowerCase() || ""}`}>{label(selected.assessment_status)}</span>}
        </div>
        {selected ? <>
          <strong className="payment-value">{noUnderpayment ? "None detected" : amount(selected.total_potential_underpayment, selected.currency)}</strong>
          {noUnderpayment ? <p>No potential underpayment was found on the assessed service lines.</p>
            : selected.summary && <p>{selected.summary}</p>}
          <p className="payment-version">Assessment v{selected.assessment_version} · A02 analysis v{selected.analysis_version}</p>
          {needsBenchmark && <button type="button" className="text-action" disabled={running} onClick={onOpenPricing}>Review contract pricing</button>}
        </> : <>
          <strong className="payment-value">{running ? "Checking…" : loading ? "Loading…" : loadFailed ? "Unavailable" : analysisId ? "Not assessed" : "Analysis required"}</strong>
          {!loading && !running && !loadFailed && <p>{analysisId
            ? "Run the underpayment check when the contract rate is ready for comparison."
            : "Run Claim Analysis in Stage 1 to save the claim and remittance amounts."}</p>}
          {analysisId && !loading && !running && !loadFailed && <button type="button" className="text-action" onClick={onOpenPricing}>Review contract pricing</button>}
        </>}
        {running && <p role="status">Checking the saved analysis for potential underpayment…</p>}
      </section>

      <section className="queue-panel payment-remittance" aria-label="Saved claim analysis">
        <div className="payment-outcome-heading">
          <h3>Saved claim analysis</h3>
          {analysis?.analysis_version != null && <span className="payment-version">A02 v{analysis.analysis_version}</span>}
        </div>
        {financial ? <dl className="payment-amounts">
          <div><dt>Provider billed</dt><dd>{amount(financial.billed_amount_effective, financial.currency)}</dd></div>
          <div><dt>Payer allowed</dt><dd>{amount(financial.allowed_amount_effective, financial.currency)}</dd></div>
          <div><dt>Payer paid</dt><dd>{amount(financial.paid_amount_effective, financial.currency)}</dd></div>
        </dl> : <p>{analysisId ? "Saved financial amounts are unavailable here." : "No saved claim analysis yet."}</p>}
        {analysisId && <button type="button" className="text-action" onClick={onOpenAnalysis}>Open claim analysis</button>}
      </section>
    </div>

    {selected && <section className="queue-panel payment-result" aria-label="Assessment findings">
      <div className="claim-panel-heading">
        <h3>Service-line findings</h3>
        {assessments.length > 1 && <label>
          Assessment version{" "}
          <select value={selected.assessment_id} disabled={running || loading} onChange={(event) => setSelectedId(event.target.value)}>
            {assessments.map((item) => <option key={item.assessment_id} value={item.assessment_id}>
              Version {item.assessment_version}{item === latest ? " (latest)" : ""}
            </option>)}
          </select>
        </label>}
      </div>
      {findings.length ? <div className="queue-table" tabIndex={0} role="region" aria-label="Line-by-line payment findings">
        <table>
          <thead><tr>{["Line", "Expected allowed", "Actual allowed", "Actual paid", "Potential underpayment", "Finding"].map((heading) => <th key={heading} scope="col">{heading}</th>)}</tr></thead>
          <tbody>{findings.map((finding) => {
            const currency = finding.currency || selected.currency;
            const service = claimLines?.find((line) => line.line_number === finding.line_number)?.service_code;
            return <tr key={finding.finding_id}>
              <th scope="row">{finding.line_number ?? "Claim"}{service && <small className="payment-service-code">CPT / HCPCS {service}</small>}</th>
              <td>{amount(finding.expected_allowed_amount, currency)}</td>
              <td>{amount(finding.actual_allowed_amount, currency)}</td>
              <td>{amount(finding.actual_paid_amount, currency)}</td>
              <td>{amount(finding.potential_underpayment_amount, currency)}</td>
              <td>
                <strong>{label(finding.finding_type)}</strong>
                <p>{finding.explanation}</p>
                {finding.benchmark_id && <details className="payment-source">
                  <summary>Benchmark v{finding.benchmark_version}</summary>
                  <code>{finding.benchmark_id}</code>
                </details>}
              </td>
            </tr>;
          })}</tbody>
        </table>
      </div> : <p>{noUnderpayment ? "No service lines were flagged for review." : "The assessment returned no line-level findings."}</p>}
      {selected.limitations?.length > 0 && <details>
        <summary>Assessment limitations</summary>
        <ul>{selected.limitations.map((item, index) => <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>)}</ul>
      </details>}
      <details className="payment-source">
        <summary>Assessment source and version</summary>
        <dl className="claim-facts">
          <div><dt>Assessment version</dt><dd>{selected.assessment_version}</dd></div>
          <div><dt>Assessed at</dt><dd>{assessmentDate.format(new Date(selected.assessed_at))}</dd></div>
          <div><dt>Saved A02 analysis</dt><dd>{selected.analysis_id}</dd></div>
        </dl>
      </details>
    </section>}
  </section>;
}
