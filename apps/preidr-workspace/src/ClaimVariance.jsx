import React, { useEffect, useState } from "react";
import { benchmarkSuggestions } from "./benchmarkSuggestions.js";
import { formatClaimId } from "./claimDisplay.js";
import ClaimPricingVisual from "./ClaimPricingVisual.jsx";
import PaymentVariance from "./PaymentVariance.jsx";

const pricingTab = "Contract & Pricing";
const varianceTab = "Payment Variance";
const tabs = [pricingTab, varianceTab];

const sourceTypes = ["PAYER_CONTRACT", "PROVIDER_CONTRACT", "CONTRACT_AMENDMENT", "OTHER_VERIFIED_CONTRACT"];

function humanize(value) {
  return value ? String(value).toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : "Unavailable";
}

function money(value, currency) {
  if (value == null) return "Unavailable";
  return currency ? `${value} ${currency}` : String(value);
}

function matchingCodes(passage, serviceCodes) {
  return serviceCodes.filter((code) => {
    const escaped = code.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(`(?<![A-Za-z0-9])${escaped}(?![A-Za-z0-9])`, "i").test(passage);
  });
}

function DetailsList({ title, items }) {
  if (!items?.length) return null;
  return <details><summary>{title}</summary><ul>{items.map((item, index) =>
    <li key={index}>{typeof item === "string" ? item : Object.entries(item || {}).map(([key, value]) =>
      `${humanize(key)}: ${typeof value === "object" ? JSON.stringify(value) : value}`).join(" · ")}</li>
  )}</ul></details>;
}

function BenchmarkForm({ candidate, benchmark, confirmPayerScope, documentRun, payerIdentifier, payerName, serviceCodes, busy, error, onVerify, onCancel }) {
  const drawer = React.useRef(null);
  const [editing, setEditing] = useState(Boolean(benchmark));
  const suggested = benchmarkSuggestions(candidate, documentRun);
  const serviceCode = benchmark?.service_code || (serviceCodes.length === 1 ? serviceCodes[0] : "");
  const unitRate = /\bper\s+(?:service\s+)?unit\b/i.test(candidate.source_text);
  useEffect(() => {
    const dialog = drawer.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={drawer} className="document-drawer benchmark-drawer" aria-labelledby="benchmark-title" onCancel={(event) => {
    event.preventDefault();
    if (!busy) onCancel();
  }}>
    <form className="claim-action-form document-upload" aria-busy={busy} onSubmit={(event) => {
      event.preventDefault();
      if (unitRate) return;
      const fields = new FormData(event.currentTarget);
      const payerWideConfirmed = !confirmPayerScope || fields.has("confirm_payer_scope");
      fields.delete("confirm_payer_scope");
      const values = Object.fromEntries([...fields].map(([key, value]) => [key, value.trim()]));
      onVerify({
        ...values,
        effective_to: values.effective_to || null,
        modifiers: values.modifiers.split(",").map((value) => value.trim()).filter(Boolean),
        payer_wide_applicability_confirmed: payerWideConfirmed,
      });
    }}>
      <div className="document-drawer-body">
        <div className="claim-panel-heading">
          <h2 id="benchmark-title">{benchmark ? "Correct verified rate" : "Verify pricing candidate"}</h2>
          <button className="text-action document-close" type="button" aria-label="Close verification" onClick={onCancel} disabled={busy}>×</button>
        </div>
        <p>Review the suggested terms against the source. Fill in any missing details.</p>
        {benchmark && <p>Saving a correction creates a new version. Prior assessments retain version {benchmark.benchmark_version}.</p>}
        {!editing && <dl className="claim-facts benchmark-summary">
          {payerIdentifier && <div><dt>Payer</dt><dd>{payerName || payerIdentifier}</dd></div>}
          {serviceCode && <div><dt>Service code</dt><dd>{serviceCode}</dd></div>}
          {suggested.amount && <div><dt>Expected allowed</dt><dd>{money(suggested.amount, suggested.currency)}</dd></div>}
          <div><dt>Amount basis</dt><dd>{unitRate ? "Per unit · unsupported for Payment Variance" : "Complete service line"}</dd></div>
          {suggested.effectiveFrom && <div><dt>Effective dates</dt><dd>{suggested.effectiveFrom} to {suggested.effectiveTo || "no end date entered"}</dd></div>}
          {suggested.sourceType && <div><dt>Source type</dt><dd>{humanize(suggested.sourceType)}</dd></div>}
        </dl>}
        <section className="benchmark-source" aria-label="Contract excerpt">
          <strong>{candidate.file_name || "Source document"}{candidate.page_number && ` · Page ${candidate.page_number}`}</strong>
          <blockquote>{candidate.source_text}</blockquote>
          {suggested.supportingLines.length > 0 && <ul>{suggested.supportingLines.map((line) => <li key={line}>{line}</li>)}</ul>}
        </section>
        {!editing && <button className="text-action" type="button" disabled={busy} onClick={() => setEditing(true)}>Edit details</button>}
        <fieldset className="benchmark-fields" disabled={busy}>
          <label hidden={!editing && Boolean(suggested.sourceType)}>Source type <select name="source_type" required defaultValue={benchmark?.source_type || suggested.sourceType}>
            <option value="" disabled>Select source type</option>
            {sourceTypes.map((type) => <option key={type} value={type}>{humanize(type)}</option>)}
          </select></label>
          <label hidden={!editing && Boolean(payerIdentifier)}>Payer identifier <input name="payer_identifier" defaultValue={payerIdentifier || ""} readOnly={Boolean(payerIdentifier)} required maxLength={255} pattern=".*\S.*" /></label>
          <label hidden={!editing && Boolean(serviceCode)}>Service code {serviceCodes.length > 0 ? <select name="service_code" required defaultValue={serviceCode}>
            <option value="" disabled>Select a service code</option>
            {serviceCodes.map((code) => <option key={code} value={code}>{code}</option>)}
          </select> : <input name="service_code" required maxLength={50} pattern=".*\S.*" />}</label>
          <label>Modifiers (comma separated) <input name="modifiers" defaultValue={suggested.modifier || benchmark?.modifiers?.join(", ") || ""} /></label>
          <label hidden={!editing && Boolean(suggested.currency)}>Currency <input name="currency" defaultValue={benchmark?.currency || suggested.currency} required pattern="[A-Z]{3}" maxLength={3} placeholder="USD" /></label>
          <label hidden={!editing && Boolean(suggested.amount)}>Expected allowed amount <input name="expected_allowed_amount" defaultValue={benchmark?.expected_allowed_amount ?? suggested.amount} type="number" min="0" step="any" required /></label>
          <input type="hidden" name="expected_amount_basis" value="PER_SERVICE_LINE" />
          {unitRate && <p role="status">This passage gives a per-unit rate. Use a contract passage that states the complete service-line amount.</p>}
          <label hidden={!editing && Boolean(suggested.effectiveFrom)}>Effective from <input name="effective_from" defaultValue={benchmark?.effective_from || suggested.effectiveFrom} type="date" required /></label>
          <label hidden={!editing && Boolean(suggested.effectiveTo)}>Effective to (optional) <input name="effective_to" defaultValue={benchmark ? benchmark.effective_to || "" : suggested.effectiveTo} type="date" /></label>
        </fieldset>
        {confirmPayerScope && <label>
          <input type="checkbox" name="confirm_payer_scope" required disabled={busy} />{" "}
          I confirmed the rate and its payer-wide applicability against the source.
        </label>}
        {error && <p className="error" role="alert">{error}</p>}
      </div>
      <div className="document-drawer-actions">
        <button type="button" onClick={onCancel} disabled={busy}>Cancel</button>
        <button className="primary-action" type="submit" disabled={busy || unitRate}>{busy ? "Saving…" : benchmark ? "Save corrected version" : "Verify benchmark"}</button>
      </div>
    </form>
  </dialog>;
}

export default function ClaimVariance({ claim, analysis, activeRemittance, payerName, providerName, serviceDate, claimLines, request, tab = pricingTab, onSelectTab, onGoToStage1, onOpenPathway, onUploadDocument, documentRevision }) {
  const [saved, setSaved] = useState(null);
  const [paymentSaved, setPaymentSaved] = useState(null);
  const [denialSaved, setDenialSaved] = useState(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [candidate, setCandidate] = useState(null);
  const [documentRun, setDocumentRun] = useState(null);
  const [verifiedBenchmark, setVerifiedBenchmark] = useState(null);
  const [pricingVerifiedAt, setPricingVerifiedAt] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const analysisId = analysis?.analysis_id || claim.analysis_id;
  const disputeId = claim.dispute_id;
  const paymentPath = analysisId && `/canonical-analysis/${analysisId}/underpayment`;
  const denialPath = `/carc-rarc/canonical-claims/${claim.canonical_claim_id}`;
  const candidatesPath = disputeId && `/contract-pricing/candidates?dispute_id=${disputeId}`;
  const claimPricingPath = `/contract-pricing/canonical-claims/${claim.canonical_claim_id}`;
  const scanningClaim = !disputeId;
  const path = tab === pricingTab ? candidatesPath || claimPricingPath + "/analyze" : null;
  const historyPath = paymentPath && paymentPath + "/history";
  const paymentHistory = paymentSaved?.path === historyPath ? paymentSaved : null;
  const current = saved?.path === path ? saved : null;
  const loading = Boolean(path && !current);
  const result = current?.data;
  const verifiedBenchmarks = disputeId
    ? (verifiedBenchmark ? [verifiedBenchmark] : [])
    : (result?.verified_benchmarks || []);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    request(path, { signal: controller.signal, method: scanningClaim ? "POST" : "GET" }).then((data) => {
      if (controller.signal.aborted) return;
      setSaved({ path, data });
      if (scanningClaim) {
        const benchmarks = [...(data.verified_benchmarks || []), ...(data.line_benchmarks || []).map((line) => line.benchmark)];
        setPricingVerifiedAt(Math.max(0, ...benchmarks.map((benchmark) => Date.parse(benchmark?.verified_at) || 0)));
      }
    }).catch((error) => {
      if (!controller.signal.aborted) setSaved({ path, error: error.message });
    });
    return () => controller.abort();
  }, [path, refresh, request, scanningClaim, documentRevision]);

  useEffect(() => {
    if (!historyPath) return;
    const controller = new AbortController();
    request(historyPath, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setPaymentSaved({ path: historyPath, data });
    }).catch((error) => {
      if (!controller.signal.aborted) setPaymentSaved({ path: historyPath, error: error.message });
    });
    return () => controller.abort();
  }, [historyPath, refresh, request]);

  useEffect(() => {
    const controller = new AbortController();
    const latestDenialPath = denialPath + "/latest";
    request(latestDenialPath, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setDenialSaved({ path: latestDenialPath, data });
    }).catch((error) => {
      if (controller.signal.aborted) return;
      const notFound = /not found|no carc\/rarc assessment/i.test(error.message || "");
      setDenialSaved(notFound ? { path: latestDenialPath, data: null } : { path: latestDenialPath, error: error.message });
    });
    return () => controller.abort();
  }, [denialPath, refresh, request]);

  function reload() {
    setSaved(null);
    setPaymentSaved(null);
    setDenialSaved(null);
    setRefresh((previous) => previous + 1);
  }

  function uploadPricing() {
    onUploadDocument({
      title: "Upload contract or fee schedule", category: "CONTRACT_DOCUMENT",
      description: "Choose the agreement or fee schedule showing the allowed rate, applicable payer and provider, and effective dates.",
    });
  }

  function selectTab(next) {
    setActionError("");
    setCandidate(null);
    onSelectTab(next);
  }

  async function act(action, area = "pricing") {
    setBusy(area);
    setActionError("");
    try {
      await action();
    } catch (error) {
      setActionError(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function openCandidate(item) {
    setDocumentRun(null);
    if (scanningClaim) {
      await act(async () => {
        try {
          const response = await request("/documents/claim/" + claim.canonical_claim_id);
          const document = response.documents.find(({ document_id }) => document_id === item.document_id);
          const run = document?.metadata?.document_intelligence_runs?.at(-1);
          setDocumentRun(run?.result || run || null);
        } finally {
          setCandidate(item);
        }
      });
    } else {
      setActionError("");
      setCandidate(item);
    }
  }

  const lineBenchmarks = scanningClaim ? result?.line_benchmarks || [] : [];
  const serviceCodes = [...new Set([...(claimLines || []), ...lineBenchmarks].map((line) => line.service_code).filter(Boolean))];
  const pricingRows = (result?.candidates || []).map((item) => ({
    item,
    codes: matchingCodes(item.source_text, serviceCodes),
    hasAmount: /\$\s*\d/.test(item.candidate_value || ""),
  })).sort((left, right) =>
    Number(right.hasAmount && right.codes.length > 0) - Number(left.hasAmount && left.codes.length > 0)
  );
  const rateRows = scanningClaim ? pricingRows.filter(({ hasAmount }) => hasAmount) : pricingRows;
  const referenceRows = scanningClaim ? pricingRows.filter(({ hasAmount }) => !hasAmount) : [];
  const modifyingBenchmark = candidate && scanningClaim && verifiedBenchmarks.find(
    ({ benchmark_id }) => benchmark_id === candidate.candidate_id,
  );
  const candidateCodes = candidate && scanningClaim ? matchingCodes(candidate.source_text, serviceCodes) : [];
  const denial = denialSaved?.path === denialPath + "/latest" ? denialSaved?.data?.result : null;
  const lineDenialCodes = Object.entries(denial?.line_level_codes || {}).flatMap(([line, entries]) =>
    entries.map((code) => ({ scope: `Line ${line}`, code })));
  const lineCodeKeys = new Set(lineDenialCodes.map(({ code }) => `${code.code_type}:${code.code}`));
  const rawDenialCodes = [
    ...(denial?.claim_level_codes || [])
      .filter((code) => !lineCodeKeys.has(`${code.code_type}:${code.code}`))
      .map((code) => ({ scope: "Remittance", code })),
    ...lineDenialCodes,
  ];
  const denialCodes = [];
  const denialMap = new Map();
  for (const { scope, code } of rawDenialCodes) {
    const key = `${code.code_type}:${code.code}`;
    if (!denialMap.has(key)) {
      const entry = { scopes: [], code };
      denialMap.set(key, entry);
      denialCodes.push(entry);
    }
    denialMap.get(key).scopes.push(scope);
  }

  return <>
    <nav className="claim-tabs" aria-label="Variance and root cause">
      {tabs.map((name) => <button key={name} type="button" aria-pressed={tab === name}
        disabled={Boolean(busy) || Boolean(candidate)} onClick={() => selectTab(name)}>{name}</button>)}
    </nav>
    {actionError && !candidate && <p className="error" role="alert">{actionError}</p>}
    <div hidden={tab !== varianceTab}>
    {paymentHistory?.error && <p className="error" role="alert">{paymentHistory.error} <button type="button" disabled={busy} onClick={reload}>Retry</button></p>}
      <PaymentVariance key={analysisId} analysis={analysis} analysisId={analysisId}
        assessments={paymentHistory?.data?.items} claimLines={claimLines} loading={Boolean(historyPath && !paymentHistory)} loadFailed={Boolean(paymentHistory?.error)}
        running={busy === "payment"} blocked={Boolean(busy)} onOpenAnalysis={onGoToStage1} onOpenPricing={() => selectTab(pricingTab)}
        onOpenPathway={onOpenPathway}
        pricingVerifiedAt={pricingVerifiedAt}
        onRun={() => act(async () => {
          await request(paymentPath, { method: "POST", body: {} });
          reload();
        }, "payment")} />
      <section className="queue-panel claim-panel" aria-label="Denial and adjustment reasons">
        <div className="claim-panel-heading">
          <h2>Denial &amp; adjustment reasons (A04)</h2>
          <button className="primary-action" type="button" disabled={busy || !activeRemittance} onClick={() => act(async () => {
            await request(denialPath, { method: "POST" });
            reload();
          }, "denial")}>{busy === "denial" ? "Interpreting…" : denial ? "Re-interpret codes" : "Interpret CARC/RARC"}</button>
        </div>
        <p>{activeRemittance ? "Interpret the adjustment and remark codes from the linked remittance." : "Link an accepted remittance in Stage 1 to interpret its codes."}</p>
        <p>If the remittance leaves the reason unclear, add the payer’s denial letter or appeal response for this claim.</p>
        <button className="primary-action evidence-upload-action" type="button" disabled={busy} onClick={() => onUploadDocument({
          title: "Upload payer denial or appeal response", categories: ["DENIAL_LETTER", "APPEAL_RESPONSE", "ADDITIONAL_SUPPORTING_EVIDENCE"],
          description: "Choose the payer letter or portal notice that identifies this claim and states why the payer denied or adjusted the payment.",
        })}>Upload payer denial or appeal response</button>
        {denialSaved?.error && <p className="error" role="alert">{denialSaved.error}</p>}
        {denialSaved && !denialSaved.error && !denial && <p>Click <strong>Explain adjustment reasons</strong> to see why the payer reduced payment and what to submit to recover the underpayment.</p>}
        {denial && <>
          {denial.primary_disallowance_reason && <p className="denial-summary"><strong>Main reason:</strong> {denial.primary_disallowance_reason}</p>}
          {denialCodes.length ? <div className="queue-table denial-codes-table" tabIndex={0} role="region" aria-label="Adjustment and recovery steps">
            <table>
              <thead><tr>{["Service line", "Why it was adjusted or denied", "What to provide to recover"].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
              <tbody>{denialCodes.map(({ scopes: entryScopes, code }, index) => {
                const lineNums = entryScopes.filter((s) => s.startsWith("Line ")).map((s) => Number(s.slice(5)));
                const scopeLabel = lineNums.length > 1
                  ? `Lines ${lineNums.join(", ")}`
                  : lineNums.length === 1 ? `Line ${lineNums[0]}` : "Entire claim";
                const cpts = lineNums
                  .map((n) => claimLines?.find((line) => line.line_number === n)?.service_code)
                  .filter(Boolean);
                const singleDesc = lineNums.length === 1
                  ? claimLines?.find((line) => line.line_number === lineNums[0])?.service_description
                  : null;
                return <tr key={index}>
                  <th scope="row" className="denial-scope-cell">
                    {scopeLabel}
                    {cpts.length > 0 && <small className="payment-service-code">
                      {singleDesc ? `${singleDesc} (${cpts[0]})` : `CPT ${[...new Set(cpts)].join(", ")}`}
                    </small>}
                  </th>
                  <td className="denial-text-cell">
                    <div>{code.plain_language_meaning || "—"}</div>
                    <small className="denial-code-meta">{code.code_type} {code.code}</small>
                  </td>
                  <td className="denial-text-cell">{code.actionable_next_step || "—"}</td>
                </tr>;
              })}</tbody>
            </table>
          </div> : <p>No adjustment or denial codes were recorded on this remittance.</p>}
        </>}
      </section>
    </div>

    {tab === pricingTab && <section className="claim-summary" aria-label="Claim details">
      <dl className="claim-kpis">
        {!scanningClaim && <div><dt>Claim</dt><dd>{formatClaimId(claim.external_claim_id || claim.source_claim_id) || claim.canonical_claim_id}</dd></div>}
        <div><dt>Payer</dt><dd>{payerName || "Unavailable"}</dd></div>
        <div><dt>Provider</dt><dd>{providerName || "Unavailable"}</dd></div>
        <div><dt>Service date</dt><dd>{serviceDate}</dd></div>
      </dl>
    </section>}
    {tab === pricingTab && <section className="queue-panel claim-panel contract-pricing" aria-label="Contract and pricing">
      {loading && <p role="status">Checking linked pricing sources?</p>}
      {current?.error && <p className="error" role="alert">{current.error} <button type="button" disabled={busy} onClick={reload}>Retry</button></p>}
      <div className="claim-panel-heading">
        <h2>Contract &amp; Pricing</h2>
        <button className="primary-action" type="button" disabled={busy || loading || Boolean(candidate)} onClick={() => act(async () => {
          if (disputeId) {
            await request("/contract-pricing/analyze", { method: "POST", body: { dispute_id: disputeId } });
            reload();
          } else reload();
        })}>{busy === "pricing" && !candidate ? "Working…" : result ? "Find pricing candidates again" : "Find pricing candidates"}</button>
      </div>
      <button className="primary-action evidence-upload-action" type="button" disabled={busy} onClick={uploadPricing}>Upload contract or fee schedule</button>
      {scanningClaim && result && <ClaimPricingVisual lineBenchmarks={lineBenchmarks} claimLines={claimLines}
        analysis={analysis} rateRows={rateRows} verifiedBenchmarks={verifiedBenchmarks}
        busy={busy} onReview={openCandidate} onUploadPricing={uploadPricing} />}
      {result && !rateRows.length && !lineBenchmarks.length && !verifiedBenchmarks.length && <div className="contract-empty">
        <h3>Pricing benchmark unavailable</h3>
        <p>To calculate a payment variance, upload the applicable contract or fee schedule showing the expected rate for this service and date.</p>
        <DetailsList title="Pricing search details" items={result.limitations} />
        <button className="text-action" type="button" onClick={() => selectTab(varianceTab)}>Open Payment Variance</button>
        <button className="text-action" type="button" onClick={onOpenPathway}>Continue to Pathway &amp; Evidence</button>
      </div>}
      {!scanningClaim && verifiedBenchmarks.length > 0 && <div className="queue-panel claim-panel contract-verified">
        {verifiedBenchmarks.map((benchmark) => <p key={benchmark.benchmark_id} role="status">
          <strong>{benchmark.expected_amount_basis?.trim().toUpperCase() === "PER_SERVICE_LINE" ? "Verified benchmark" : "Historical benchmark · unsupported amount basis"}</strong> · {benchmark.service_code} · {money(benchmark.expected_allowed_amount, benchmark.currency)} · Effective {benchmark.effective_from}
        </p>)}
      </div>}
      {!scanningClaim && rateRows.length > 0 && <div className="queue-table contract-candidates-table" tabIndex={0} role="region" aria-label="Pricing candidates">
        <table>
          <thead><tr>
            {["Extracted rate", "Contract excerpt", "Review status", "Actions"].map((name) => <th key={name} scope="col">{name}</th>)}
          </tr></thead>
          <tbody>{rateRows.map(({ item, codes, hasAmount }) => <tr key={item.candidate_id}>
            <th scope="row" className="contract-candidate-cell">
              <strong className="contract-candidate-value">{item.candidate_value || "No amount quoted"}</strong>
              <span className="contract-candidate-kind">{humanize(item.term_kind)}</span>
              {codes.length > 0 && <small className="contract-candidate-codes">Matches CPT {codes.join(", ")}</small>}
            </th>
            <td className="contract-source-cell">
              <details open={hasAmount && codes.length > 0 ? true : undefined}>
                <summary>{item.file_name || item.document_id}{item.page_number ? ` · Page ${item.page_number}` : ""}</summary>
                <blockquote className="contract-quote">{item.source_text}</blockquote>
              </details>
            </td>
            <td className="contract-status-cell">
              <span className={`claim-badge contract-status ${item.review_status === "VERIFIED" ? "completed" : item.review_status?.toLowerCase() || ""}`}>{humanize(item.review_status)}</span>
            </td>
            <td className="contract-actions-cell">{item.review_status === "PENDING_REVIEW" ? <div className="contract-row-actions">
              <button type="button" className="text-action" disabled={busy} onClick={() => openCandidate(item)}>Verify rate</button>
              {disputeId && <button type="button" className="text-action" disabled={busy} onClick={() => act(async () => {
                await request(`/contract-pricing/candidates/${item.candidate_id}/reject?dispute_id=${disputeId}`, { method: "POST" });
                setCandidate(null);
                reload();
              })}>Reject</button>}
            </div> : "—"}</td>
          </tr>)}</tbody>
        </table>
      </div>}
      {pricingRows.length > 0 && <DetailsList title="Contract review notes" items={result?.limitations} />}
      {candidate && <BenchmarkForm key={candidate.candidate_id} candidate={candidate} benchmark={modifyingBenchmark} confirmPayerScope={scanningClaim} documentRun={documentRun} payerName={payerName} payerIdentifier={result?.payer_identifier} serviceCodes={candidateCodes} busy={busy} error={actionError} onCancel={() => {
        setCandidate(null);
        setActionError("");
      }} onVerify={(values) => act(async () => {
        if (disputeId) {
          const response = await request("/contract-pricing/benchmarks/verify", { method: "POST", body: {
            ...values, dispute_id: disputeId, candidate_id: candidate.candidate_id,
          } });
          setVerifiedBenchmark(response.benchmark);
          reload();
        } else {
          const benchmark = await request(claimPricingPath + "/benchmarks/verify", { method: "POST", body: {
            ...values, source_document_id: candidate.document_id, candidate_id: candidate.candidate_id,
            ...(modifyingBenchmark ? { supersedes_version: modifyingBenchmark.benchmark_version } : {}),
          } });
          setPricingVerifiedAt((current) => Math.max(current, Date.parse(benchmark.verified_at) || 0));
          reload();
        }
        setCandidate(null);
      })} />}
    </section>}
  </>;
}
