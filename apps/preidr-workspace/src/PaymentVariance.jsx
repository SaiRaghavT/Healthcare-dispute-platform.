import React, { useState } from "react";

const label = (value) => value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : "Unavailable";
function amount(value, currency) {
  if (value == null) return "—";
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return String(value);
  return new Intl.NumberFormat("en-US", { style: "currency", currency, currencyDisplay: "code" }).format(value);
}

export default function PaymentVariance({
  analysis, analysisId, assessments = [], claimLines, loading, loadFailed, running, blocked, onRun, onOpenAnalysis, onOpenPricing, onOpenPathway,
  pricingVerifiedAt = 0,
}) {
  const [selectedId, setSelectedId] = useState("");
  const latest = assessments.find((item) => item.is_latest) || assessments[0];
  const selected = assessments.find((item) => item.assessment_id === selectedId) || latest;
  const findings = selected?.findings || [];
  const assessmentOutdated = Boolean(latest?.created_at && Date.parse(latest.created_at) < pricingVerifiedAt);
  const noUnderpayment = selected?.assessment_status === "COMPLETED"
    && selected.finding_counts?.POTENTIAL_UNDERPAYMENT === 0;
  const financial = analysis?.financial;
  const needsBenchmark = findings.some((finding) => finding.finding_type === "INSUFFICIENT_EVIDENCE" && !finding.benchmark_id);

  return <section className="payment-variance" aria-labelledby="payment-variance-title" aria-busy={loading || running}>
    <header className="queue-panel claim-panel payment-header">
      <div>
        <h2 id="payment-variance-title">Payment Variance</h2>
        <p>Review what the payer paid, why it adjusted the claim, and any shortfall the evidence supports.</p>
      </div>
      {analysisId ? <button className="primary-action" type="button" disabled={blocked || loading} onClick={() => {
        setSelectedId("");
        onRun();
      }}>
        {running ? "Running check…" : latest ? "Re-run underpayment check" : "Run underpayment check"}
      </button> : <button type="button" onClick={onOpenAnalysis}>Go to Claim &amp; Analysis</button>}
    </header>

    <div className="payment-overview">
      <section className="queue-panel claim-panel payment-outcome" aria-label="Underpayment outcome">
        <div className="payment-outcome-heading">
          <h3>Potential underpayment</h3>
          {selected && <span className={`claim-badge payment-status ${selected.assessment_status?.toLowerCase() || ""}`}>{label(selected.assessment_status)}</span>}
        </div>
        {selected ? <>
          <strong className={noUnderpayment || selected.total_potential_underpayment == null ? "payment-value" : "payment-value payment-underpayment-text"}>
            {noUnderpayment ? "None detected" : selected.total_potential_underpayment != null ? amount(selected.total_potential_underpayment, selected.currency) : needsBenchmark ? "Benchmark required" : "Not calculated"}
          </strong>
          {assessmentOutdated && <p role="status">Rates were verified after this assessment. Re-run the underpayment check to use the current rates.</p>}
          {noUnderpayment ? <p className="payment-summary-note">No potential underpayment was found on the assessed service lines.</p>
            : selected.summary && (() => {
              const totalLines = findings.length;
              const underpaidLines = selected.finding_counts?.POTENTIAL_UNDERPAYMENT
                ?? findings.filter((f) => Number(f.potential_underpayment_amount) > 0).length;
              const missingLines = selected.finding_counts?.INSUFFICIENT_EVIDENCE
                ?? findings.filter((f) => f.finding_type === "INSUFFICIENT_EVIDENCE").length;
              const assessedLines = totalLines - missingLines;
              const cleanSummary = selected.summary.replace(/\s*Total service lines:.*$/i, "").trim();
              return <>
                {cleanSummary && <p className="payment-summary-note">{cleanSummary}</p>}
                {totalLines > 0 && <dl className="payment-line-stats">
                  <div><dt>Total service lines</dt><dd>{totalLines}</dd></div>
                  <div><dt>Assessed lines</dt><dd>{assessedLines}</dd></div>
                  <div><dt>Potential underpayment lines</dt><dd>{underpaidLines}</dd></div>
                  <div><dt>Lines with insufficient evidence</dt><dd>{missingLines}</dd></div>
                </dl>}
              </>;
            })()}
          <p className="payment-version">Assessment v{selected.assessment_version} · A02 analysis v{selected.analysis_version}</p>
          {needsBenchmark && <button type="button" className="text-action" disabled={running} onClick={onOpenPricing}>Review contract pricing</button>}
        </> : <>
          <strong className="payment-value">{running ? "Checking…" : loading ? "Loading…" : loadFailed ? "Unavailable" : analysisId ? "Not assessed" : "Analysis required"}</strong>
          {!loading && !running && !loadFailed && <p>{analysisId
            ? "Run the underpayment check when the contract rate is ready for comparison."
            : "Run Claim Analysis in Stage 1 to save the claim and remittance amounts."}</p>}
        </>}
        {running && <p role="status">Checking the saved analysis for potential underpayment…</p>}
        {!running && <div className="payment-outcome-actions">
          {!selected && analysisId && !loading && !loadFailed && (
            <button type="button" className="text-action" onClick={onOpenPricing}>Review contract pricing</button>
          )}
          <button type="button" className="text-action" onClick={onOpenPathway}>Continue to Pathway &amp; Evidence</button>
        </div>}
      </section>

      <section className="queue-panel claim-panel payment-remittance" aria-label="Underpayment calculation breakdown">
        <div className="payment-outcome-heading">
          <h3>Contract expected allowed − Payer allowed</h3>
          {analysis?.analysis_version != null && <span className="payment-version">A02 v{analysis.analysis_version}</span>}
        </div>
        {financial ? (() => {
          const expectedVals = findings.map((f) => Number(f.expected_allowed_amount)).filter(Number.isFinite);
          const expectedTotal = expectedVals.length ? expectedVals.reduce((sum, v) => sum + v, 0) : null;
          const allowedNum = financial.allowed_amount_effective != null ? Number(financial.allowed_amount_effective) : null;
          const paidNum = financial.paid_amount_effective != null ? Number(financial.paid_amount_effective) : null;
          const billedNum = financial.billed_amount_effective != null ? Number(financial.billed_amount_effective) : null;
          const ccy = selected?.currency || financial.currency;
          const maxAmt = Math.max(expectedTotal || 0, allowedNum || 0, paidNum || 0, billedNum || 0, 1);
          const pct = (val) => (val != null && Number.isFinite(val) ? `${Math.max(4, Math.min(100, (val / maxAmt) * 100))}%` : "0%");
          return <dl className="payment-line-stats payment-amounts">
            <div className="is-expected">
              <div className="payment-bar-row"><dt>Contract expected allowed</dt><dd>{amount(expectedTotal, ccy)}</dd></div>
              <div className="payment-bar-track"><span style={{ width: pct(expectedTotal) }} /></div>
            </div>
            <div className="is-allowed">
              <div className="payment-bar-row"><dt>Payer allowed</dt><dd>{amount(financial.allowed_amount_effective, financial.currency)}</dd></div>
              <div className="payment-bar-track"><span style={{ width: pct(allowedNum) }} /></div>
            </div>
            <div className="is-paid">
              <div className="payment-bar-row"><dt>Payer paid</dt><dd>{amount(financial.paid_amount_effective, financial.currency)}</dd></div>
              <div className="payment-bar-track"><span style={{ width: pct(paidNum) }} /></div>
            </div>
            <div className="is-billed">
              <div className="payment-bar-row"><dt>Provider billed</dt><dd>{amount(financial.billed_amount_effective, financial.currency)}</dd></div>
              <div className="payment-bar-track"><span style={{ width: pct(billedNum) }} /></div>
            </div>
          </dl>;
        })() : <p>{analysisId ? "Saved financial amounts are unavailable here." : "No saved claim analysis yet."}</p>}
        {analysisId && <button type="button" className="text-action" onClick={onOpenAnalysis}>Open claim analysis</button>}
      </section>
    </div>

    {selected && <section className="queue-panel claim-panel payment-result" aria-label="Assessment findings">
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
      {findings.length ? <div className="queue-table era-table" tabIndex={0} role="region" aria-label="Line-by-line payment findings">
        <table>
          <thead><tr>
            <th scope="col">Line</th>
            {["Expected allowed", "Actual allowed", "Underpayment (Expected − Actual)", "Actual paid", "Patient owes"].map((heading) => <th key={heading} scope="col" className="era-number">{heading}</th>)}
          </tr></thead>
          <tbody>{findings.map((finding) => {
            const currency = finding.currency || selected.currency;
            const lineInfo = claimLines?.find((line) => line.line_number === finding.line_number);
            const service = lineInfo?.service_code;
            const desc = lineInfo?.service_description;
            const hasUnderpay = Number(finding.potential_underpayment_amount) > 0;
            const allowedNum = finding.actual_allowed_amount != null ? Number(finding.actual_allowed_amount) : NaN;
            const paidNum = finding.actual_paid_amount != null ? Number(finding.actual_paid_amount) : NaN;
            const patientOwes = Number.isFinite(allowedNum) && Number.isFinite(paidNum) ? Math.max(0, allowedNum - paidNum) : null;
            return <tr key={finding.finding_id}>
              <th scope="row">
                Line {finding.line_number ?? "Claim"}
                {service && <small className="payment-service-code">{desc ? `${desc} (${service})` : `CPT ${service}`}</small>}
                {finding.finding_type === "INSUFFICIENT_EVIDENCE" && finding.explanation && <details className="payment-line-reason">
                  <summary>Why this line could not be assessed</summary>
                  <small>{finding.explanation}</small>
                </details>}
              </th>
              <td className="era-number">{amount(finding.expected_allowed_amount, currency)}</td>
              <td className="era-number">{amount(finding.actual_allowed_amount, currency)}</td>
              <td className={`era-number${hasUnderpay ? " payment-underpayment-text" : ""}`}><strong>{amount(finding.potential_underpayment_amount, currency)}</strong></td>
              <td className="era-number">{amount(finding.actual_paid_amount, currency)}</td>
              <td className="era-number">{amount(patientOwes, currency)}</td>
            </tr>;
          })}</tbody>
          <tfoot><tr>
            <th scope="row">Total</th>
            {["expected_allowed_amount", "actual_allowed_amount", "potential_underpayment_amount", "actual_paid_amount"].map((field) => {
              const vals = findings.map((f) => f[field])
                .filter((value) => value != null && value !== "")
                .map(Number).filter(Number.isFinite);
              const totalVal = vals.length ? vals.reduce((sum, v) => sum + v, 0) : null;
              const isUnderpay = field === "potential_underpayment_amount" && Number(totalVal) > 0;
              return <td key={field} className={`era-number${isUnderpay ? " payment-underpayment-text" : ""}`}>{amount(totalVal, selected.currency)}</td>;
            })}
            {(() => {
              const vals = findings.map((f) => {
                const a = f.actual_allowed_amount != null ? Number(f.actual_allowed_amount) : NaN;
                const p = f.actual_paid_amount != null ? Number(f.actual_paid_amount) : NaN;
                return Number.isFinite(a) && Number.isFinite(p) ? Math.max(0, a - p) : NaN;
              }).filter(Number.isFinite);
              return <td className="era-number">{amount(vals.length ? vals.reduce((sum, v) => sum + v, 0) : null, selected.currency)}</td>;
            })()}
          </tr></tfoot>
        </table>
      </div> : <p>{noUnderpayment ? "No service lines were flagged for review." : "The assessment returned no line-level findings."}</p>}
    </section>}
  </section>;
}
