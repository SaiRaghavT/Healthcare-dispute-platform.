import { useEffect, useState } from 'react';
import { request } from '../../services/api';

const providerApi = '/api/v1/provider-preidr';
const deadlineApi = providerApi + '/deadline-intelligence';
const metroHealthOrganizationId = 'cfaf21d0-b6cf-5646-ab0c-e10f92b57cdd';

export interface Claim {
  canonical_claim_id: string;
  provider_organization_id: string;
  external_claim_id: string;
  linked_dispute_id: string | null;
  linked_dispute_claim_id?: string | null;
}

interface DisputeClaim {
  source_id: string;
  source_type: string;
  claim_reference: string;
}

interface Fact {
  event_id: string;
  event_date: string;
  document_version: number;
  source_reference: string;
}

interface Evaluation {
  next_deadline_name: string | null;
  next_deadline_date: string | null;
  unresolved_reason: string | null;
  milestones: {
    stage: string;
    milestone_name: string;
    due_date: string;
    window_start_date?: string | null;
    is_projected: boolean;
    applied_rule?: { rule_id: string; version: string; source_title: string; source_url: string };
    trigger_evidence?: Fact;
  }[];
}

interface Assessment {
  assessment_id: string;
  created_at: string;
  result: Evaluation;
}

const buttonStyle = 'rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium disabled:opacity-50';

export function DeadlineReview() {
  const [term, setTerm] = useState('');
  const [search, setSearch] = useState({ term: '' });
  const [claims, setClaims] = useState<Claim[] | null>(null);
  const [unregistered, setUnregistered] = useState<DisputeClaim[]>([]);
  const [selected, setSelected] = useState<Claim | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ search: search.term, limit: '100' });
    const scopedQuery = new URLSearchParams(query);
    scopedQuery.set('provider_organization_id', metroHealthOrganizationId);
    const options = { signal: controller.signal, cache: 'no-store' as const };

    async function loadClaims() {
      try {
        const [registered, workspace] = await Promise.all([
          request<{ items: Claim[] }>(`${providerApi}/registered-claims?${query}`, options),
          request<{ items: DisputeClaim[] }>(`${providerApi}/claims?${scopedQuery}`, options),
        ]);
        if (controller.signal.aborted) return;
        const owned = registered.items.filter(claim => claim.provider_organization_id === metroHealthOrganizationId);
        const linkedIds = new Set(owned.map(claim => claim.linked_dispute_claim_id));
        setClaims(owned);
        setUnregistered(workspace.items.filter(claim => claim.source_type === 'CANONICAL' && !linkedIds.has(claim.source_id)));
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadClaims();
    return () => controller.abort();
  }, [search]);

  return <section aria-labelledby="deadline-heading" className="space-y-4 rounded-xl bg-white p-5">
    <h1 id="deadline-heading" className="text-xl font-semibold text-slate-900">Federal IDR deadline review</h1>
    <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
      event.preventDefault();
      setLoading(true);
      setError('');
      setSelected(null);
      setClaims(null);
      setUnregistered([]);
      setSearch({ term: term.trim() });
    }}>
      <label className="grid gap-1 text-sm">Claim reference
        <input className="rounded-lg border border-slate-300 p-2" value={term} maxLength={255}
          onChange={event => setTerm(event.target.value)} />
      </label>
      <button className={buttonStyle} disabled={loading}>Search claims</button>
    </form>
    {loading && <p role="status">Searching claims…</p>}
    {error && <p role="alert">{error}</p>}
    {claims?.length === 0 && unregistered.length === 0 && <p>No matching Metro Health Center 5 claims found.</p>}
    {claims && <ul className="flex flex-wrap gap-2">
      {claims.map(claim => <li key={claim.canonical_claim_id}>
        <button type="button" className={buttonStyle} aria-pressed={selected?.canonical_claim_id === claim.canonical_claim_id}
          onClick={() => setSelected(claim)}>{claim.external_claim_id}</button>
      </li>)}
    </ul>}
    {unregistered.length > 0 && <div className="space-y-2">
      <h2 className="font-semibold">Dispute-linked claims without a matching registration</h2>
      <p className="text-sm text-slate-600">Deadline review requires a corresponding registered claim and reviewed receipt evidence.</p>
      <ul className="list-disc pl-5 text-sm">
        {unregistered.map(claim => <li key={claim.source_id}>{claim.claim_reference}</li>)}
      </ul>
    </div>}
    {selected && <ClaimReview key={selected.canonical_claim_id} claim={selected} />}
  </section>;
}

export function ClaimReview({ claim }: { claim: Claim }) {
  const [evidence, setEvidence] = useState<Record<string, Fact> | null>(null);
  const [evidenceError, setEvidenceError] = useState('');
  const [evidenceRevision, setEvidenceRevision] = useState(0);
  const [receiptStatus, setReceiptStatus] = useState('');
  const [result, setResult] = useState<Evaluation | null>(null);
  const [history, setHistory] = useState<Assessment[] | null>(null);
  const [selectedAssessment, setSelectedAssessment] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const claimPath = `${deadlineApi}/claims/${claim.canonical_claim_id}`;
  const org = claim.provider_organization_id;
  const dispute = claim.linked_dispute_id;
  const receipt = evidence?.remittance_date;

  useEffect(() => {
    const controller = new AbortController();
    const query = dispute ? `?dispute_id=${encodeURIComponent(dispute)}` : '';
    void request<{ facts: Record<string, Fact> }>(`${claimPath}/evidence${query}`, {
      headers: { 'X-Provider-Organization-ID': org }, signal: controller.signal,
    }).then(data => setEvidence(data.facts), failure => {
      if (!controller.signal.aborted) setEvidenceError((failure as Error).message);
    });
    return () => controller.abort();
  }, [claimPath, dispute, org, evidenceRevision]);

  async function run(action: 'preview' | 'save' | 'history') {
    const headers = { 'X-Provider-Organization-ID': org };
    setError('');
    setBusy(true);
    try {
      if (action === 'history') {
        setHistory(await request<Assessment[]>(`${claimPath}/assessments`, { headers, cache: 'no-store' }));
      } else if (receipt) {
        const options = { method: 'POST', headers, body: JSON.stringify({
          claim_id: claim.canonical_claim_id, organization_id: org, dispute_id: dispute,
          remittance_date: receipt.event_date, receipt_evidence_ref: receipt.event_id,
        }) };
        if (action === 'save') {
          const saved = await request<Assessment>(`${deadlineApi}/assessments?require_reviewed_receipt=true`, options);
          setSelectedAssessment(saved.assessment_id);
          setResult(saved.result);
        } else {
          setResult(await request<Evaluation>(`${deadlineApi}/evaluate?require_reviewed_receipt=true`, options));
          setSelectedAssessment(null);
        }
      }
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="space-y-3 border-t border-slate-200 pt-4">
    <h2 className="font-semibold">Supporting evidence for {claim.external_claim_id}</h2>
    {evidenceError && <p role="alert">{evidenceError}</p>}
    {!evidence && !evidenceError && <p role="status">Loading reviewed evidence?</p>}
    {evidence && !receipt && <p>A reviewed payment or denial receipt is required.</p>}
    {evidence && <ul>{Object.values(evidence).map(fact => <li key={fact.event_id}>
      {fact.source_reference} ? {fact.event_date} ? Document version {fact.document_version}
    </li>)}</ul>}
    {!receipt && <details className="rounded-lg border border-slate-200 p-3">
      <summary className="cursor-pointer text-sm font-medium">Record reviewed receipt</summary>
      <form className="mt-3 grid gap-2 sm:grid-cols-2" onSubmit={async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setBusy(true);
        setError('');
        setReceiptStatus('');
        try {
          await request(`${claimPath}/events`, {
            method: 'POST', headers: { 'X-Provider-Organization-ID': org },
            body: JSON.stringify({
              event_type: form.get('event_type'), event_date: form.get('event_date'),
              dispute_id: dispute, document_id: form.get('document_id'),
              document_version: Number(form.get('document_version')),
              document_sha256: String(form.get('document_sha256')).trim().toLowerCase(),
              source_reference: form.get('source_reference'),
            }),
          });
          setEvidenceError('');
          setEvidenceRevision(value => value + 1);
          setReceiptStatus('Reviewed receipt recorded.');
        } catch (failure) {
          setError((failure as Error).message);
        } finally {
          setBusy(false);
        }
      }}>
        <label className="grid gap-1 text-sm">Receipt type<select name="event_type" className="rounded border p-2">
          <option value="INITIAL_PAYMENT_RECEIVED">Initial payment received</option>
          <option value="DENIAL_NOTICE_RECEIVED">Denial notice received</option>
        </select></label>
        <label className="grid gap-1 text-sm">Date received<input name="event_date" type="date" required className="rounded border p-2" /></label>
        <label className="grid gap-1 text-sm">Uploaded document ID<input name="document_id" required className="rounded border p-2" /></label>
        <label className="grid gap-1 text-sm">Document version<input name="document_version" type="number" min={1} step={1} required className="rounded border p-2" /></label>
        <label className="grid gap-1 text-sm">Document SHA-256<input name="document_sha256" pattern="[a-fA-F0-9]{64}" required className="rounded border p-2" /></label>
        <label className="grid gap-1 text-sm">Source reference<input name="source_reference" maxLength={256} required className="rounded border p-2" /></label>
        <label className="flex items-center gap-2 text-sm sm:col-span-2">
          <input type="checkbox" required /> I verified the receipt date against this document.
        </label>
        <button className={buttonStyle} disabled={busy}>Record verified receipt</button>
      </form>
    </details>}
    {receiptStatus && <p role="status" className="text-sm">{receiptStatus}</p>}
    <div className="flex flex-wrap gap-2">
      <button className={buttonStyle} disabled={!receipt || busy} onClick={() => void run('preview')}>Preview deadlines</button>
      <button className={buttonStyle} disabled={!receipt || busy} onClick={() => void run('save')}>Save assessment</button>
      <button className={buttonStyle} disabled={busy} onClick={() => void run('history')}>Load saved assessments</button>
    </div>
    {busy && <p role="status">Loading assessment?</p>}
    {error && <p role="alert">{error}</p>}
    {history && <div>
      <h3 className="font-semibold">Assessment history</h3>
      {history.length === 0 && <p>No saved assessments.</p>}
      <ul>{history.map(assessment => <li key={assessment.assessment_id}>
        <button className="break-all text-left text-blue-800 underline" onClick={() => {
          setResult(assessment.result);
          setSelectedAssessment(assessment.assessment_id);
        }}>Open assessment {assessment.assessment_id} ? {new Date(assessment.created_at).toLocaleString()}</button>
      </li>)}</ul>
    </div>}
    {selectedAssessment && <p role="status" className="break-all">Saved assessment {selectedAssessment}</p>}
    {result && <div aria-live="polite">
      <h3 className="font-semibold">{result.unresolved_reason || (result.next_deadline_date
        ? `${result.next_deadline_name} ? ${result.next_deadline_date}` : 'No upcoming deadline')}</h3>
      <ul className="divide-y divide-slate-200">{result.milestones.map(item => <li key={item.stage} className="py-2">
        <p>{item.milestone_name} ? {item.due_date}{item.is_projected ? ' ? Projected' : ''}</p>
        {item.window_start_date && <p>Filing window opens {item.window_start_date}</p>}
        {item.applied_rule && <p>Rule {item.applied_rule.rule_id} ? Version {item.applied_rule.version}
          {item.applied_rule.source_url?.startsWith('https://') && <> ? <a className="text-blue-800 underline"
            href={item.applied_rule.source_url} target="_blank" rel="noreferrer">{item.applied_rule.source_title}</a></>}
        </p>}
        {item.trigger_evidence && <p>Evidence: {item.trigger_evidence.source_reference}</p>}
      </li>)}</ul>
    </div>}
  </div>;
}
