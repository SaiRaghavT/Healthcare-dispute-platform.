import { useState } from "react";
import { canonicalClaimService, parseExternalClaimFile } from "../../services/canonicalClaimService";

export function ClaimImportPanel() {
  const [provider, setProvider] = useState("");
  const [source, setSource] = useState("");
  const [claim, setClaim] = useState<unknown>(null);
  const [originalText, setOriginalText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  async function submit() {
    setBusy(true); setError(""); setNotice("");
    try {
      const receipt = await canonicalClaimService.importClaimText(provider.trim(), source.trim(), originalText);
      setNotice(`Imported intake ${receipt.intake_id}: ${receipt.intake_status}. Ready for registration and A02 analysis.`);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Import failed."); }
    finally { setBusy(false); }
  }
  return <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5" aria-label="Import existing hospital claim">
    <h2 className="text-lg font-semibold">Import an existing hospital or EHR claim</h2>
    <p className="text-sm text-slate-600">Import a FHIR Claim JSON export. A01 validates and checks duplicates before registration. No dispute is required.</p>
    <label className="block text-sm">Provider organization ID
      <input className="ml-2 rounded border p-2" value={provider} onChange={event => setProvider(event.target.value)} disabled={busy} />
    </label>
    <label className="block text-sm">Source billing system or EHR
      <input className="ml-2 rounded border p-2" value={source} maxLength={80} onChange={event => setSource(event.target.value)} disabled={busy} />
    </label>
    <label className="block text-sm">FHIR Claim JSON file
      <input type="file" accept="application/json,.json" disabled={busy} className="ml-2" onChange={async event => {
        setClaim(null); setOriginalText(""); setError(""); setNotice("");
        const file = event.target.files?.[0];
        if (!file) return;
        try {
          if (file.size > 2 * 1024 * 1024) throw new Error("Choose a file smaller than 2 MB.");
          const text = await file.text();
          setClaim(parseExternalClaimFile(text));
          setOriginalText(text);
        } catch (cause) { setError(cause instanceof Error ? cause.message : "Invalid claim file."); }
      }} />
    </label>
    <button type="button" disabled={busy || !claim || !provider.trim() || !source.trim()} onClick={() => void submit()} className="rounded bg-blue-800 px-4 py-2 text-white disabled:opacity-50">Import into A01</button>
    {error && <p role="alert" className="text-red-800">{error}</p>}
    {notice && <p role="status" className="text-green-800">{notice}</p>}
  </section>;
}
