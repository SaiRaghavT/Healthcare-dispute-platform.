import React, { useEffect, useState } from "react";

export default function Dashboard({ providerId, onSessionExpired, onOpenQueue }) {
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const url = "/api/v1/provider-preidr/organizations/" + encodeURIComponent(providerId) + "/dashboard-summary";
    fetch(url, { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (controller.signal.aborted) return;
        if (response.status === 401) return onSessionExpired();
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!data.registered_claim_summary) throw new Error();
        if (!controller.signal.aborted) setSummary(data.registered_claim_summary);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("Could not load the dashboard summary.");
      });
    return () => controller.abort();
  }, [providerId, onSessionExpired, attempt]);

  return <div className="dashboard-card">
    <h2>Claims Queue</h2>
    {summary ? <dl className="dashboard-counts">
      <div><dt>Intake-validated claims</dt><dd>{summary.total}</dd></div>
      <div><dt>With accepted remittance</dt><dd>{summary.with_accepted_remittance}</dd></div>
      <div><dt>Without accepted remittance</dt><dd>{summary.total - summary.with_accepted_remittance}</dd></div>
    </dl> : error ? <p role="alert">{error} <button type="button" onClick={() => { setError(""); setAttempt((value) => value + 1); }}>Retry</button></p>
      : <p role="status">Loading dashboard summary...</p>}
    <button className="primary-action" type="button" onClick={onOpenQueue}>Open Claims Queue</button>
  </div>;
}
