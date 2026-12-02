import { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { request } from '../../services/api';
import { SelectedClaimStudio, StagedClaimDetail, type PortalClaimItem } from './ClaimsWorkspace';

export type QueueKind = 'all' | 'exceptions' | 'staged' | 'registered' | 'disputes';
export type ClaimKind = 'inventory' | 'registered';
export type ClaimTarget = { id: string; kind: ClaimKind };
export const portalApi = '/api/v1/provider-preidr';
const pageSize = 25;
const button = 'rounded-lg border border-slate-300 px-3 py-2 font-semibold text-sm hover:bg-slate-100 disabled:opacity-45';
const primary = 'rounded-lg bg-portal-accent px-4 py-2 font-semibold text-sm text-white hover:bg-portal-ink disabled:opacity-50';
export const queueOptions: { id: QueueKind; label: string }[] = [
  { id: 'all', label: 'Claim inventory' },
  { id: 'exceptions', label: 'Intake exceptions' },
  { id: 'staged', label: 'Staged intake' },
  { id: 'registered', label: 'Intake-validated claims' },
  { id: 'disputes', label: 'Dispute-linked claims' },
];

interface RegisteredClaim {
  canonical_claim_id: string;
  external_claim_id: string;
  provider_organization_id: string;
  linked_dispute_id: string | null;
  payer_organization_id: string | null;
  registered_at: string | null;
  date_of_service: string | null;
  billed_amount: string | null;
  currency: string | null;
  a02_ready: boolean;
  analysis_status: string | null;
}

type Page<T> = { items: T[]; total: number };

function registeredItem(row: RegisteredClaim): PortalClaimItem {
  return {
    source_id: row.canonical_claim_id, source_type: 'CANONICAL',
    claim_reference: row.external_claim_id, dispute_id: row.linked_dispute_id,
    dispute_reference: null, patient_ref: null, provider_ref: row.provider_organization_id,
    payer_ref: row.payer_organization_id, payer_name: null, date_of_service: row.date_of_service,
    billed_amount: row.billed_amount == null ? null : Number(row.billed_amount),
    allowed_amount: null, paid_amount: null, currency: row.currency,
    validation_status: 'REGISTERED', reference_status: null, a02_eligible: row.a02_ready,
    a02_ineligible_reason: null, remittance_status: 'UNVERIFIED', last_updated: row.registered_at,
  };
}

function loadQueue(orgId: string, kind: QueueKind, search: string, offset: number, signal: AbortSignal) {
  const params = new URLSearchParams({ provider_organization_id: orgId, limit: String(pageSize), offset: String(offset) });
  if (search) params.set('search', search);
  if (kind === 'registered') {
    return request<Page<RegisteredClaim>>(`${portalApi}/registered-claims?${params}`, { signal })
      .then(data => ({ total: data.total, items: data.items.map(registeredItem) }));
  }
  if (kind === 'exceptions') params.set('exceptions_only', 'true');
  if (kind === 'staged') params.set('source_type', 'STAGED');
  if (kind === 'disputes') params.set('source_type', 'CANONICAL');
  return request<Page<PortalClaimItem>>(`${portalApi}/claims?${params}`, { signal });
}

function label(status: string) {
  if (status === 'REGISTERED' || status === 'CANONICAL_REGISTERED') return 'Intake validated';
  const lower = status.replaceAll('_', ' ').toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

function nextAction(claim: PortalClaimItem) {
  if (claim.source_type === 'STAGED') {
    switch (claim.validation_status) {
      case 'DUPLICATE_REVIEW': return 'Review duplicate candidates';
      case 'REFERENCE_FAILED': return 'Review unresolved references';
      case 'VALIDATION_FAILED': return 'Review validation findings';
      case 'PENDING_REVIEW':
      case 'READY_FOR_REVIEW': return 'Review staged intake';
      case 'RECEIVED': return 'Review intake processing';
      default: return 'Open intake history';
    }
  }
  return claim.a02_eligible ? 'Review payment analysis' : 'Review payment evidence';
}

export function WorkQueue({ orgId, kind, search, offset, canImport, onFilter, onOpen }: {
  orgId: string; kind: QueueKind; search: string; offset: number; canImport: boolean;
  onFilter: (kind: QueueKind, search: string, offset: number) => void;
  onOpen: (target: ClaimTarget) => void;
}) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ key: string; page?: Page<PortalClaimItem>; error?: string }>();
  const [importing, setImporting] = useState(false);
  const [feedback, setFeedback] = useState<{ message: string; error: boolean }>();
  const key = JSON.stringify([orgId, kind, search, offset, revision]);
  const current = result?.key === key ? result : undefined;

  useEffect(() => {
    const controller = new AbortController();
    void loadQueue(orgId, kind, search, offset, controller.signal).then(
      page => { if (!controller.signal.aborted) setResult({ key, page }); },
      error => { if (!controller.signal.aborted) setResult({ key, error: error.message }); },
    );
    return () => controller.abort();
  }, [key, orgId, kind, search, offset]);

  async function importClaim(form: HTMLFormElement) {
    const source = new FormData(form).get('claim');
    if (!(source instanceof File) || !source.size) return;
    setImporting(true);
    setFeedback(undefined);
    try {
      const saved = await request<{ intake_status: string; canonical_claim_id?: string | null }>(`${portalApi}/organizations/${orgId}/claim-imports`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: source,
      });
      form.reset();
      setFeedback({ message: saved.canonical_claim_id ? 'Intake validated. The claim is available in the queue.' : `Intake saved · ${label(saved.intake_status)}`, error: false });
      onFilter(saved.canonical_claim_id ? 'registered' : 'staged', '', 0);
      setRevision(value => value + 1);
    } catch (error) {
      setFeedback({ message: error instanceof Error ? error.message : 'Unable to submit the claim.', error: true });
    } finally {
      setImporting(false);
    }
  }

  const page = current?.page;
  return <section className="mx-auto max-w-6xl space-y-5">
    <div className="flex flex-wrap items-start justify-between gap-4">
      <div><h1 className="text-3xl font-bold text-portal-ink">Work Queue</h1>
        <p className="mt-1 text-sm text-slate-600">Find the claims that need your attention and open the next task.</p></div>
      {canImport && <details className="rounded-xl border border-slate-200 bg-white p-3 text-sm">
        <summary className="cursor-pointer font-semibold text-portal-accent">Import claim</summary>
        <form className="mt-3 space-y-3" onSubmit={event => { event.preventDefault(); void importClaim(event.currentTarget); }}>
          <label className="grid gap-1">Claim source file
            <input type="file" name="claim" accept=".json,application/json" required />
          </label>
          <p className="max-w-xs text-xs text-slate-600">Claims appear in the queue after they pass intake checks.</p>
          <button className={primary} disabled={importing}>{importing ? 'Importing…' : 'Import claim'}</button>
        </form>
      </details>}
    </div>
    {feedback && <p role={feedback.error ? 'alert' : 'status'} className="text-sm">{feedback.message}</p>}
    <nav aria-label="Work queues" className="flex flex-wrap gap-2">
      {queueOptions.map(option => <button key={option.id} type="button" aria-pressed={kind === option.id}
        className={kind === option.id ? primary : button} onClick={() => onFilter(option.id, search, 0)}>{option.label}</button>)}
    </nav>
    <form key={search} className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4"
      onSubmit={event => {
        event.preventDefault();
        onFilter(kind, String(new FormData(event.currentTarget).get('search') ?? '').trim(), 0);
      }}>
      <label className="grid flex-1 gap-1 text-sm font-medium">Claim reference
        <input name="search" defaultValue={search} maxLength={255} className="rounded-lg border border-slate-300 px-3 py-2" />
      </label>
      <button className={button}><Search className="mr-1 inline h-4 w-4" /> Search</button>
      {search && <button type="button" className={button} onClick={() => onFilter(kind, '', 0)}>Clear search</button>}
    </form>
    {!current && <p role="status">Loading claims…</p>}
    {current?.error && <div role="alert" className="space-y-2 rounded-xl border border-rose-200 bg-rose-50 p-4">
      <p>{current.error}</p><button className={button} onClick={() => setRevision(value => value + 1)}>Retry</button>
    </div>}
    {page && <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      {page.items.length === 0 ? <p className="p-5 text-sm text-slate-600">No claims on this page.</p> :
        <div className="overflow-x-auto"><table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-600"><tr>{['Claim', 'Service date', 'Status', 'Next action'].map(heading =>
            <th key={heading} scope="col" className="px-4 py-3">{heading}</th>)}</tr></thead>
          <tbody className="divide-y divide-slate-100">{page.items.map(claim => <tr key={claim.source_id}>
            <td className="px-4 py-3"><strong>{claim.claim_reference}</strong><span className="block text-xs text-slate-600">{claim.payer_name ?? 'Payer unavailable'}</span></td>
            <td className="px-4 py-3">{claim.date_of_service ?? 'Unavailable'}</td>
            <td className="px-4 py-3">{label(claim.validation_status)}</td>
            <td className="px-4 py-3"><button className={button} aria-label={`${nextAction(claim)} for ${claim.claim_reference}`}
              onClick={() => onOpen({ id: claim.source_id, kind: kind === 'registered' ? 'registered' : 'inventory' })}>
              {nextAction(claim)} <ArrowRight className="ml-1 inline h-4 w-4" />
            </button></td>
          </tr>)}</tbody>
        </table></div>}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 p-3 text-sm">
        <span>{page.total} claims</span>
        <div className="flex gap-2">
          <button className={button} disabled={offset === 0} onClick={() => onFilter(kind, search, Math.max(0, offset - pageSize))}><ChevronLeft className="inline h-4 w-4" /> Previous</button>
          <button className={button} disabled={offset + pageSize >= page.total} onClick={() => onFilter(kind, search, offset + pageSize)}>Next <ChevronRight className="inline h-4 w-4" /></button>
        </div>
      </div>
    </div>}
  </section>;
}

export function ClaimScreen({ orgId, target, canReview, permissions, onBack, onCase, onRegistered }: {
  orgId: string; target: ClaimTarget; canReview: boolean; permissions: string[]; onBack: () => void;
  onCase: () => void; onRegistered: (id: string) => void;
}) {
  const [claim, setClaim] = useState<PortalClaimItem>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ provider_organization_id: orgId, limit: '1' });
    query.set(target.kind === 'registered' ? 'canonical_claim_id' : 'source_id', target.id);
    const data = target.kind === 'registered'
      ? request<Page<RegisteredClaim>>(`${portalApi}/registered-claims?${query}`, { signal: controller.signal })
        .then(page => page.items.map(registeredItem))
      : request<Page<PortalClaimItem>>(`${portalApi}/claims?${query}`, { signal: controller.signal }).then(page => page.items);
    void data.then(
      items => { if (!controller.signal.aborted) { setClaim(items[0]); setError(items.length ? '' : 'Claim unavailable in this organization.'); } },
      failure => { if (!controller.signal.aborted) setError(failure.message); },
    );
    return () => controller.abort();
  }, [orgId, revision, target.id, target.kind]);

  function reload() { setError(''); setRevision(value => value + 1); }
  return <section className="mx-auto max-w-6xl space-y-4">
    <button type="button" onClick={onBack} className={button}><ArrowLeft className="mr-1 inline h-4 w-4" /> Work Queue</button>
    <h1 className="text-3xl font-bold text-portal-ink">Claim Workspace</h1>
    {!claim && !error && <p role="status">Loading claim…</p>}
    {error && <div role="alert" className="rounded-xl bg-rose-50 p-4"><p>{error}</p><button onClick={reload} className={button}>Retry</button></div>}
    {claim && !error && <>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-blue-200 bg-blue-50 p-4">
        <div><p className="text-xs font-semibold uppercase tracking-wide text-portal-accent">Next action</p>
          <h2 className="mt-1 text-lg font-semibold">{nextAction(claim)}</h2>
          <p className="text-sm text-slate-700">{claim.claim_reference} · <span title={target.kind === 'registered' ? 'Passed Pre-IDR intake checks and is available for review.' : undefined}>{label(claim.validation_status)}</span></p>
        </div>
        {target.kind === 'registered' && <button className={button} onClick={onCase}>Open case review</button>}
      </div>
      <div className="rounded-xl border border-slate-200 bg-white">
        {claim.source_type === 'STAGED'
          ? <StagedClaimDetail claim={claim} organizationId={orgId} canReview={canReview} onReviewed={reload}
              onOpenCanonical={onRegistered}
              onStatusChange={status => setClaim(current => current ? { ...current, validation_status: status } : current)} />
          : <SelectedClaimStudio claim={claim} organizationId={orgId} onReload={reload} permissions={permissions} />}
      </div>
    </>}
  </section>;
}
