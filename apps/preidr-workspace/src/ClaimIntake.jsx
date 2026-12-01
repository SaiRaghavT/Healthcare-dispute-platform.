import React, { useEffect, useState } from "react";

const api = "/api/v1/provider-preidr";
const limit = 2 * 1024 * 1024;
const reviewMessages = {
  DUPLICATE_REVIEW: "Review the possible duplicate before registering this claim.",
  VALIDATION_FAILED: "Correct the reported fields in the source export, then import the corrected file.",
  REFERENCE_FAILED: "Verify the claim’s provider, payer, and patient references against the configured source.",
};

export default function ClaimIntake({ onSubmitClaim, onCancel, onOpen, onSessionExpired }) {
  const [organizations, setOrganizations] = useState(null);
  const [sources, setSources] = useState([]);
  const [provider, setProvider] = useState("");
  const [source, setSource] = useState("");
  const [file, setFile] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(api + "/provider-organizations", { signal: controller.signal });
        if (response.status === 401 && !controller.signal.aborted) return onSessionExpired();
        if (!response.ok) throw new Error();
        const { items } = await response.json();
        if (controller.signal.aborted) return;
        setOrganizations(items);
        if (items.length === 1) setProvider(items[0].id);
      } catch {
        if (!controller.signal.aborted) setLoadError("Could not load provider organizations. Return to the queue and try again.");
      }
    }
    load();
    fetch(api + "/claim-intake-monitor?limit=1", { signal: controller.signal })
      .then((response) => response.ok ? response.json() : null)
      .then((data) => { if (data && !controller.signal.aborted) setSources(data.sources.filter((item) => item.configured)); })
      .catch(() => {});
    return () => controller.abort();
  }, [onSessionExpired]);

  const providerSources = sources.filter((item) => item.provider_organization_id === provider);
  const selectedSource = providerSources.some((item) => item.source_system === source) || !providerSources.length
    ? source : providerSources.length === 1 ? providerSources[0].source_system : "";
  const canSubmit = provider && selectedSource.trim() && file && !fileError && !busy;
  const findings = Object.values(receipt?.validation?.findings || {}).flat();
  const result = receipt?.result;

  function selectFile(event) {
    const next = event.target.files[0] || null;
    setFile(next);
    setReceipt(null);
    setFileError(next && (!next.size || next.size > limit || !next.name.toLowerCase().endsWith(".json"))
      ? "Choose a non-empty JSON file up to 2 MB." : "");
  }

  async function submit(event) {
    event.preventDefault();
    if (!canSubmit) return;
    setError("");
    setReceipt(null);
    setBusy(true);
    try {
      const rawClaim = (await file.text()).trim();
      let claim;
      try { claim = JSON.parse(rawClaim); } catch {
        setFileError("The selected file is not valid JSON.");
        return;
      }
      if (claim?.resourceType !== "Claim") {
        setFileError("The file must contain a FHIR Claim resource.");
        return;
      }
      const body = '{"source_system":' + JSON.stringify(selectedSource.trim()) + ',"claim":' + rawClaim + '}';
      if (new Blob([body]).size > limit) {
        setFileError("The file and import metadata exceed the 2 MB request limit.");
        return;
      }
      const imported = await onSubmitClaim(provider, body);
      setReceipt({ result: imported });
      if (!imported.canonical_claim_id) {
        const details = await fetch(api + "/claim-intake-monitor/" + encodeURIComponent(imported.intake_id), { cache: "no-store" })
          .then((response) => response.ok ? response.json() : null).catch(() => null);
        setReceipt({ result: imported, validation: details?.saved_validation });
      }
    } catch (failure) {
      setError(failure.message || "Claim import failed. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <p className="intake-description">Add an existing billing claim for validation and registration in Provider Pre-IDR.</p>
    <div className="queue-panel intake-panel">
      <form onSubmit={submit} aria-busy={busy}>
        <fieldset disabled={busy}>
          <label htmlFor="intake-provider">Provider organization</label>
          <select id="intake-provider" value={provider} required onChange={(event) => { setProvider(event.target.value); setSource(""); setReceipt(null); }}>
            <option value="">{organizations ? "Select a provider organization" : "Loading provider organizations..."}</option>
            {organizations?.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select>
          {organizations?.length === 0 && <p className="intake-help">No provider organizations are available for this account.</p>}
          {loadError && <p className="error" role="alert">{loadError}</p>}

          <label htmlFor="intake-source">Source system</label>
          {providerSources.length ? <select id="intake-source" required value={selectedSource} onChange={(event) => { setSource(event.target.value); setReceipt(null); }}>
            <option value="">Select a source system</option>
            {providerSources.map(({ source_system }) => <option key={source_system} value={source_system}>{source_system}</option>)}
          </select> : <input id="intake-source" required maxLength={80} value={source} onChange={(event) => { setSource(event.target.value); setReceipt(null); }} placeholder="Enter configured source system" />}

          <label htmlFor="intake-claim">Claim file</label>
          <input id="intake-claim" type="file" accept=".json,application/json" required onChange={selectFile}
            aria-invalid={Boolean(fileError)} aria-describedby={fileError ? "intake-file-help intake-file-error" : "intake-file-help"}/>
          <p id="intake-file-help" className="intake-help">FHIR Claim JSON export · Maximum 2 MB</p>
          {fileError && <p id="intake-file-error" className="error" role="alert">{fileError}</p>}
        </fieldset>
        <div className="intake-actions">
          <button type="button" onClick={onCancel}>Cancel</button>
          <button className="primary-action" type="submit" disabled={!canSubmit}>{busy ? "Importing..." : "Import claim"}</button>
        </div>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {result && <section className="intake-result" aria-labelledby="import-result" aria-live="polite">
        <h2 id="import-result">{result.canonical_claim_id ? "Registered" : "Needs review"}</h2>
        {result.canonical_claim_id ? <>
          <p>Registered claim ID: {result.canonical_claim_id}</p>
          <button className="primary-action" type="button" onClick={() => onOpen(result.canonical_claim_id)}>Open claim</button>
        </> : <>
          <p>Intake ID: {result.intake_id}</p>
          <p>{reviewMessages[result.intake_status] || "Review the intake before continuing to the claim workspace."}</p>
          {findings.length > 0 && <ul>{findings.map((issue, index) => <li key={index}>{issue.message || issue.code}</li>)}</ul>}
        </>}
      </section>}
    </div>
  </>;
}
