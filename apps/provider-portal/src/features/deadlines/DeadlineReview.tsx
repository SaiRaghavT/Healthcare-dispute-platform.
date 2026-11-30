import { useEffect, useState } from 'react';
import { request } from '../../services/api';

const providerApi = '/api/v1/provider-preidr';
const deadlineApi = providerApi + '/deadline-intelligence';

export interface Claim {
  canonical_claim_id: string;
  provider_organization_id: string;
  external_claim_id: string;
  linked_dispute_id: string | null;
  linked_dispute_claim_id?: string | null;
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

export function DeadlineReview({ organizationId, claimId, onSelect }: {
  organizationId: string; claimId?: string; onSelect: (claimId: string) => void;
}) {
  const [term, setTerm] = useState('');
  const [search, setSearch] = useState({ term: '' });
  const [claims, setClaims] = useState<Claim[] | null>(null);
  const [selected, setSelected] = useState<Claim | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const pageSize = 25;

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({
      limit: String(pageSize), offset: String(offset), provider_organization_id: organizationId,
    });
    if (claimId) query.set('canonical_claim_id', claimId);
    else if (search.term) query.set('search', search.term);
    const options = { signal: controller.signal, cache: 'no-store' as const };

    async function loadClaims() {
      try {
        const registered = await request<{ total: number; items: Claim[] }>(`${providerApi}/registered-claims?${query}`, options);
        if (controller.signal.aborted) return;
        setClaims(registered.items);
        setTotal(registered.total);
        if (claimId) setSelected(registered.items[0] ?? null);
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadClaims();
    return () => controller.abort();
  }, [search, organizationId, claimId, offset]);

  return <section aria-labelledby="deadline-heading" className="space-y-4 rounded-xl bg-white p-5">
    <h2 id="deadline-heading" className="text-xl font-semibold text-slate-900">Federal IDR deadlines and batching</h2>
    {!claimId && <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
      event.preventDefault();
      setLoading(true);
      setError('');
      setSelected(null);
      setClaims(null);
      setOffset(0);
      setSearch({ term: term.trim() });
    }}>
      <label className="grid gap-1 text-sm">Claim reference
        <input className="rounded-lg border border-slate-300 p-2" value={term} maxLength={255}
          onChange={event => setTerm(event.target.value)} />
      </label>
      <button className={buttonStyle} disabled={loading}>Search claims</button>
    </form>}
    {loading && <p role="status">Searching claims…</p>}
    {error && <p role="alert">{error}</p>}
    {claims?.length === 0 && <p>No matching claims found in this organization.</p>}
    {!claimId && claims && <ul className="flex flex-wrap gap-2">
      {claims.map(claim => <li key={claim.canonical_claim_id}>
        <button type="button" className={buttonStyle} aria-pressed={selected?.canonical_claim_id === claim.canonical_claim_id}
          onClick={() => onSelect(claim.canonical_claim_id)}>{claim.external_claim_id}</button>
      </li>)}
    </ul>}
    {!claimId && claims && <div className="flex flex-wrap items-center gap-2 text-sm">
      <span>{total} registered claims</span>
      {[{ label: 'Previous', offset: offset - pageSize, disabled: offset === 0 },
        { label: 'Next', offset: offset + pageSize, disabled: offset + pageSize >= total }].map(action =>
        <button key={action.label} type="button" className={buttonStyle} disabled={loading || action.disabled}
          onClick={() => {
            setLoading(true);
            setError('');
            setSelected(null);
            setClaims(null);
                  setOffset(action.offset);
          }}>{action.label}</button>)}
    </div>}
    {selected && <>
      <p className="text-sm font-semibold">Claim {selected.external_claim_id}</p>
      <ClaimReview key={selected.canonical_claim_id} claim={selected} />
    </>}
  </section>;
}

interface BatchAssessmentResult {
  assessment_id: string;
  governing_framework: string;
  total_claims_evaluated: number;
  total_lines_evaluated: number;
  proposed_batches: {
    proposed_batch_id: string;
    group_index: number;
    claim_ids: string[];
    qualified_line_item_count: number;
    similarity_pathway: string;
    status: string;
    governing_rule_id: string;
    rule_version: string;
    validation_checks: { check_name: string; passed: boolean; details: string; statutory_citation?: string | null }[];
    failed_criteria: string[];
    unresolved_criteria: string[];
  }[];
  incompatible_claims: { claim_id: string; reason: string; statutory_violation: string }[];
  unresolved_claims: { claim_id: string; status: string; reason: string; required_action?: string | null }[];
}

export function ClaimReview({ claim }: { claim: Claim }) {
  const [evidence, setEvidence] = useState<Record<string, Fact> | null>(null);
  const [evidenceError, setEvidenceError] = useState('');
  const [evidenceRevision, setEvidenceRevision] = useState(0);
  const [receiptStatus, setReceiptStatus] = useState('');
  const [result, setResult] = useState<Evaluation | null>(null);
  const [history, setHistory] = useState<Assessment[] | null>(null);
  const [selectedAssessment, setSelectedAssessment] = useState<string | null>(null);
  const [batchResult, setBatchResult] = useState<BatchAssessmentResult | null>(null);
  const [batchError, setBatchError] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);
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
        const options = {
          method: 'POST', headers, body: JSON.stringify({
            claim_id: claim.canonical_claim_id, organization_id: org, dispute_id: dispute,
            remittance_date: receipt.event_date, receipt_evidence_ref: receipt.event_id,
          })
        };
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

  async function runBatching() {
    setBatchBusy(true);
    setBatchError('');
    try {
      const headers = { 'X-Provider-Organization-ID': org };
      const [wsDetail, a05Det] = await Promise.all([
        request<{
          claim: { service_date?: string | null; patient_reference?: string | null };
          adjudication_provenance?: { payer_identifier?: string | null };
          lines: { line_number: number; service_code: string; billed_amount: number; modifiers?: string[] }[];
        }>(`${providerApi}/claims/${claim.canonical_claim_id}/workspace-detail`, { headers, cache: 'no-store' }),
        request<{
          is_eligible?: boolean;
          status?: string;
          statutory_regime?: string;
        }>(`${providerApi}/federal-idr/claims/${claim.canonical_claim_id}/latest`, { headers, cache: 'no-store' }).catch(() => null),
      ]);
      const openNeg = result?.milestones.find(m => m.stage === 'OPEN_NEGOTIATION_INITIATION');
      const fallbackDos = wsDetail.claim.service_date || '2026-11-10';
      const batchPayload = {
        tenant_id: org,
        use_llm_assist: false,
        claims: [
          {
            claim_id: claim.canonical_claim_id,
            dispute_id: dispute,
            provider_npi: '1260582740',
            payer_id: wsDetail.adjudication_provenance?.payer_identifier || 'UNKNOWN_PAYER',
            patient_id: wsDetail.claim.patient_reference || `patient-${claim.canonical_claim_id}`,
            encounter_id: `enc-${claim.canonical_claim_id}`,
            open_negotiation_start_date: receipt?.event_date || null,
            open_negotiation_end_date: openNeg?.due_date || null,
            a06_assessment_id: selectedAssessment,
            is_idr_eligible: a05Det?.is_eligible ?? null,
            eligibility_status: a05Det?.status || (a05Det?.is_eligible ? 'ELIGIBLE' : 'UNASSESSED'),
            statutory_regime: a05Det?.statutory_regime || null,
            lines: (wsDetail.lines || []).map(ln => ({
              line_id: `${claim.canonical_claim_id}:${ln.line_number}`,
              claim_id: claim.canonical_claim_id,
              line_number: ln.line_number,
              service_code: ln.service_code,
              service_date: fallbackDos,
              billed_amount: ln.billed_amount,
              modifiers: ln.modifiers || [],
            })),
          },
        ],
      };
      const assessed = await request<BatchAssessmentResult>(`${providerApi}/batching/assess`, {
        method: 'POST',
        headers: { ...headers, 'X-Tenant-ID': org },
        body: JSON.stringify(batchPayload),
      });
      setBatchResult(assessed);
    } catch (failure) {
      setBatchError((failure as Error).message);
    } finally {
      setBatchBusy(false);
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

    <div className="space-y-2 border-t border-slate-200 pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold text-slate-900">A07 Batching Intelligence (CMS FY2026)</h3>
        <button type="button" className={buttonStyle} disabled={batchBusy} onClick={() => void runBatching()}>
          {batchBusy ? 'Assessing batching…' : 'Assess A07 Batching Compliance'}
        </button>
      </div>
      {batchError && <p role="alert" className="text-sm text-rose-700">{batchError}</p>}
      {batchResult && <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
        <p className="font-medium">
          Framework: <span className="font-mono">{batchResult.governing_framework}</span> · Claims: {batchResult.total_claims_evaluated} · Lines: {batchResult.total_lines_evaluated}
        </p>
        {batchResult.proposed_batches.map(batch => <div key={batch.proposed_batch_id} className="rounded border border-slate-200 bg-white p-2.5 space-y-1">
          <p className="font-semibold">
            Batch {batch.group_index + 1}: {batch.status} · Pathway: {batch.similarity_pathway} ({batch.qualified_line_item_count} line(s))
          </p>
          <p className="text-xs text-slate-600">Rule {batch.governing_rule_id} · Version {batch.rule_version}</p>
          {batch.failed_criteria.length > 0 && <p className="text-xs text-rose-700">Failed: {batch.failed_criteria.join('; ')}</p>}
          {batch.unresolved_criteria.length > 0 && <p className="text-xs text-amber-800">Unresolved: {batch.unresolved_criteria.join('; ')}</p>}
        </div>)}
        {batchResult.incompatible_claims.map(c => <p key={c.claim_id} className="text-xs text-rose-700">
          Incompatible ({c.statutory_violation}): {c.reason}
        </p>)}
        {batchResult.unresolved_claims.map(c => <p key={c.claim_id} className="text-xs text-amber-800">
          Unresolved ({c.status}): {c.reason}
        </p>)}
      </div>}
    </div>
  </div>;
}
