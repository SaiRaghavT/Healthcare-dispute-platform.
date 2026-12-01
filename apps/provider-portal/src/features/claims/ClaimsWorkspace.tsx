import { useEffect, useState } from 'react';
import {
  FileText,
  Search,
  AlertTriangle,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  ShieldCheck,
  FileCheck2,
  Copy,
  Receipt,
  Layers,
} from 'lucide-react';
import { ApiError, request } from '../../services/api';
import { DocumentsEvidenceStudio } from './DocumentsEvidenceStudio';

const base = '/api/v1/provider-preidr';
const PAGE_SIZE = 50;

export interface PortalClaimItem {
  source_type: 'CANONICAL' | 'STAGED';
  source_id: string; // dispute_claim_id (canonical) or intake_id (staged)
  dispute_id: string | null;
  dispute_reference: string | null;
  claim_reference: string;
  patient_ref: string | null;
  provider_ref: string | null;
  payer_ref: string | null;
  payer_name: string | null;
  service_line_count?: number | null;
  date_of_service: string | null;
  billed_amount: number | null;
  allowed_amount: number | null;
  paid_amount: number | null;
  currency: string | null;
  validation_status: string; // Claim processing status (e.g. processed)
  dispute_status?: string;   // Dispute lifecycle status (e.g. ready_for_review)
  reference_status: string | null;
  a02_eligible: boolean;
  a02_ineligible_reason: string | null;
  remittance_status: string;
  last_updated: string | null;
}

export interface WorkspaceLineItem {
  line_item_id: string;
  line_number: number;
  service_code: string;
  service_description: string | null;
  place_of_service: string | null;
  modifiers: string[];
  units: number;
  billed_amount: number;
  allowed_amount: number;
  paid_amount: number;
  qpa_amount: number | null;
  qpa_methodology: string | null;
  qpa_source_type?: string | null;
  qpa_source_reference?: string | null;
}

export interface WorkspaceDetailData {
  claim: {
    dispute_claim_id: string;
    claim_number: string;
    claim_status: string;
    dispute_status: string;
    patient_reference: string;
    dispute_id: string;
    dispute_reference: string;
    service_date: string | null;
    payer_name: string;
    currency: string;
    status_dimensions?: {
      ingestion_status: string;
      remittance_status: string;
      regulatory_status: string;
      dispute_status: string;
    };
  };
  financials: {
    billed_amount: number;
    allowed_amount: number;
    patient_responsibility_amount?: number | null;
    paid_amount: number;
    qpa_amount: number | null;
    allowed_shortfall: number;
    qpa_underpayment: number;
    qpa_allowed_variance?: number;
    contractual_underpayment?: number;
    contractual_status?: string;
    total_unrecovered_charges: number;
    unrecovered_charges_notice?: string;
  };
  lines: WorkspaceLineItem[];
  qpa_verification?: {
    qpa_amount: number | null;
    methodology: string;
    is_verified_regulatory: boolean;
    benchmark_type: string;
    source_type: string;
    source_reference: string | null;
    geographic_region: string | null;
    qpa_year: number;
    statutory_applicability: string;
    applicability_status: string;
  };
  adjudication_provenance?: {
    adjudication_date: string | null;
    remittance_payment_date?: string | null;
    claim_control_number: string;
    transaction_type: string;
    source_system: string;
    payer_identifier: string;
    provider_identifier: string;
    coverage_identifier: string;
    reconciliation_status: string;
    reconciliation_notes: string;
    effective_sources: {
      billed: string;
      allowed: string;
      paid: string;
    };
  };
  a02_snapshot: {
    analysis_kind?: 'CANONICAL' | 'CANONICAL_CLAIM';
    analysis_id: string | null;
    analysis_version: number;
    analysis_status: string;
    source_snapshot_hash: string;
    created_at: string | null;
    canonical_integrity?: string;
    currency_consistent: boolean;
    effective_billed_source: string;
    effective_allowed_source: string;
    effective_paid_source: string;
  };
  a05_eligibility: {
    eligibility_id?: string;
    eligibility_status: string;
    determination_reason: string;
    ruleset_version?: string | null;
    unresolved_facts?: string[];
    statutory_regime?: string;
    coverage_type: string | null;
    service_category: string | null;
    emergency_service?: boolean | null;
    out_of_network?: boolean | null;
    open_negotiation_required?: boolean | null;
    statutory_framework?: string;
    assessed_at: string | null;
    is_versioned?: boolean;
  };
  status_dimensions?: {
    ingestion_status: string;
    remittance_status: string;
    regulatory_status: string;
    dispute_status: string;
  };
  adjustments: {
    group_code: string;
    reason_code: string;
    adjustment_amount: number | null;
    currency?: string | null;
    rarcs?: string[];
    service_line_adjudication_id?: string | null;
    procedure_code?: string | null;
  }[];
}

export interface AttachedDocument {
  document_id: string;
  filename: string;
  document_category: string;
  content_sha256: string;
  created_at?: string;
}

function formatCurrency(amount: number | string | null | undefined, currency: string | null = 'USD'): string {
  if (amount === null || amount === undefined) return 'Not reported';
  const val = typeof amount === 'string' ? Number(amount) : amount;
  if (String(amount).trim() === '' || !Number.isFinite(val)) return 'Not reported';
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return `${amount} (currency not reported)`;
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(val);
}

function positiveDifference(
  reference: number | null | undefined,
  paid: number | null | undefined,
): number | null {
  return reference == null || paid == null ? null : Math.max(0, reference - paid);
}

function getCptName(cpt: string | null): string {
  switch (cpt) {
    case '73721':
      return 'MRI Joint (CPT 73721)';
    case '70450':
      return 'CT Head/Brain (CPT 70450)';
    case '64483':
      return 'Epidural Inj (CPT 64483)';
    case '93010':
      return 'ECG Interpretation (CPT 93010)';
    case '43239':
      return 'Upper Endoscopy (CPT 43239)';
    case '71260':
      return 'CT Thorax (CPT 71260)';
    case '62323':
      return 'Lumbar Injection (CPT 62323)';
    case '74177':
      return 'CT Abdomen/Pelvis (CPT 74177)';
    case '93306':
      return 'Echocardiogram (CPT 93306)';
    default:
      return cpt ? `CPT ${cpt}` : 'Unspecified CPT';
  }
}

function getPosLabel(pos: string | null): string {
  if (pos === '22') return 'POS 22 (Outpatient Hospital)';
  if (pos === '23') return 'POS 23 (Emergency Room)';
  if (pos === '11') return 'POS 11 (Office)';
  return pos ? `POS ${pos}` : 'Unspecified';
}

function getDisputeStatusBadge(status: string | undefined) {
  const norm = (status || 'ready_for_review').toLowerCase();
  switch (norm) {
    case 'ready_for_review':
      return { label: 'Ready for Review', className: 'bg-emerald-50 text-emerald-700 border-emerald-200', dot: 'bg-emerald-500' };
    case 'deadline_risk':
      return { label: 'Deadline review flagged', className: 'bg-rose-50 text-rose-700 border-rose-200', dot: 'bg-rose-500' };
    case 'underpaid_candidate':
      return { label: 'Underpaid Candidate', className: 'bg-blue-50 text-blue-700 border-blue-200', dot: 'bg-blue-500' };
    case 'missing_evidence':
      return { label: 'Missing Evidence', className: 'bg-amber-50 text-amber-700 border-amber-200', dot: 'bg-amber-500' };
    case 'pathway_review':
      return { label: 'Pathway Review', className: 'bg-purple-50 text-purple-700 border-purple-200', dot: 'bg-purple-500' };
    case 'duplicate_candidate':
      return { label: 'Duplicate Review', className: 'bg-slate-100 text-slate-700 border-slate-300', dot: 'bg-slate-400' };
    default:
      return { label: norm.replaceAll('_', ' '), className: 'bg-slate-50 text-slate-700 border-slate-200', dot: 'bg-slate-400' };
  }
}

function getClaimProcessingBadge(status: string | undefined) {
  const norm = (status || 'processed').toLowerCase();
  switch (norm) {
    case 'processed':
      return { label: 'Adjudicated / Processed', className: 'bg-slate-100 text-slate-800 border-slate-200' };
    case 'adjudicated':
      return { label: 'Payer Adjudicated', className: 'bg-slate-100 text-slate-800 border-slate-200' };
    case 'staged':
      return { label: 'Staged Intake', className: 'bg-blue-50 text-blue-700 border-blue-200' };
    default:
      return { label: norm.replaceAll('_', ' '), className: 'bg-slate-50 text-slate-700 border-slate-200' };
  }
}

function getA05EligibilityBadge(status: string | undefined) {
  const norm = (status || 'PENDING').toUpperCase();
  switch (norm) {
    case 'ELIGIBLE':
      return { label: 'A05 Determination: Federal IDR Eligible', className: 'bg-indigo-50 text-indigo-700 border-indigo-200', isEligible: true };
    case 'INELIGIBLE':
      return { label: 'A05 Determination: Ineligible', className: 'bg-slate-100 text-slate-600 border-slate-200', isEligible: false };
    case 'PENDING':
    default:
      return { label: 'A05 Determination: Pending Review', className: 'bg-amber-50 text-amber-700 border-amber-200', isEligible: false };
  }
}

function getRemittanceStatusBadge(status: string | undefined) {
  const norm = (status || 'unverified').toLowerCase();
  switch (norm) {
    case 'reconciled':
      return { label: 'ERA / 835 Reconciled', className: 'bg-teal-50 text-teal-800 border-teal-200' };
    case 'accepted':
    case 'balanced':
      return { label: 'Remittance Accepted', className: 'bg-emerald-50 text-emerald-800 border-emerald-200' };
    case 'missing_accepted_remittance':
      return { label: 'Awaiting Remittance Link', className: 'bg-amber-50 text-amber-800 border-amber-200' };
    default:
      return { label: `Remittance: ${norm.replaceAll('_', ' ')}`, className: 'bg-slate-50 text-slate-700 border-slate-200' };
  }
}

export function ClaimsWorkspace({ hospital, canReviewIntake }: {
  hospital: { id: string; name: string };
  canReviewIntake: boolean;
}) {
  const [claims, setClaims] = useState<PortalClaimItem[]>([]);
  const [total, setTotal] = useState(0);
  const [selectedClaim, setSelectedClaim] = useState<PortalClaimItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [sourceFilter, setSourceFilter] = useState('ALL');
  const [payerFilter, setPayerFilter] = useState('');
  const [offset, setOffset] = useState(0);
  const [payers, setPayers] = useState<{ id: string | null; name: string | null }[]>([]);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [filterError, setFilterError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [importing, setImporting] = useState(false);
  const [importFeedback, setImportFeedback] = useState<{ text: string; error: boolean } | null>(null);

  async function submitIntake(form: HTMLFormElement) {
    const source = new FormData(form).get('claim');
    if (!(source instanceof File) || !source.size) return;
    setImporting(true);
    setImportFeedback(null);
    try {
      const response = await request<{ intake_status: string; canonical_claim_id: string | null }>(
        `${base}/organizations/${hospital.id}/claim-imports`,
        { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: source },
      );
      setImportFeedback({
        text: response.canonical_claim_id ? `Processed claim ${response.canonical_claim_id}` :
          `Intake saved with status ${response.intake_status.replaceAll('_', ' ')}.`, error: false,
      });
      form.reset();
      setOffset(0);
      setRevision(value => value + 1);
    } catch (failure) {
      setImportFeedback({ text: failure instanceof Error ? failure.message : 'Unable to submit claim.', error: true });
    } finally {
      setImporting(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void request<{
      claim_inventory?: { payers: typeof payers; staged_status_counts: Record<string, number> };
      claims: { validation_status: string }[];
    }>(`${base}/organizations/${hospital.id}/dashboard-summary`, { signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return;
        setPayers(data.claim_inventory?.payers ?? []);
        setStatuses([...new Set([
          ...Object.keys(data.claim_inventory?.staged_status_counts ?? {}),
          ...data.claims.map(claim => claim.validation_status),
        ])].sort());
      })
      .catch(() => { if (!controller.signal.aborted) setFilterError(true); });
    return () => controller.abort();
  }, [hospital.id, revision]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');

    const params = new URLSearchParams({
      provider_organization_id: hospital.id,
      limit: String(PAGE_SIZE),
      offset: String(offset),
    });
    if (sourceFilter !== 'ALL') params.set('source_type', sourceFilter);
    if (statusFilter === 'EXCEPTIONS') params.set('exceptions_only', 'true');
    else if (statusFilter !== 'ALL') params.set('intake_status', statusFilter);
    if (payerFilter) params.set('payer_organization_id', payerFilter);
    if (searchQuery.trim()) {
      params.set('search', searchQuery.trim());
    }

    const fetchPortalClaims = request<{ total: number; items: PortalClaimItem[] }>(`${base}/claims?${params}`, {
      signal: controller.signal,
      cache: 'no-store',
    });

    const fetchRegisteredCanonical = sourceFilter === 'CANONICAL' && statusFilter === 'ALL' && !payerFilter
      ? request<{
        items: {
          canonical_claim_id: string;
          source_claim_id: string;
          registered_at: string | null;
          service_line_count?: number | null;
          date_of_service?: string | null;
          billed_amount?: number | string | null;
          allowed_amount?: number | string | null;
          paid_amount?: number | string | null;
          remittance_status?: string | null;
          claim?: {
            date_of_service?: string | null;
            billed_amount?: number | null;
            allowed_amount?: number | null;
            paid_amount?: number | null;
            currency?: string | null;
            payer_name?: string | null;
            patient_id?: string | null;
            payer_organization_id?: string | null;
            lines?: unknown[];
            service_lines?: unknown[];
          };
        }[];
      }>(`${base}/organizations/${hospital.id}/canonical-claims`, {
        signal: controller.signal,
        cache: 'no-store',
      }).catch(() => ({ items: [] }))
      : Promise.resolve({ items: [] });

    Promise.all([fetchPortalClaims, fetchRegisteredCanonical])
      .then(([data, canonicalData]) => {
        if (controller.signal.aborted) return;
        const existingRefs = new Set(data.items.map(i => i.claim_reference));
        const payerNameById = new Map(
          payers.filter(p => p.id && p.name).map(p => [p.id as string, p.name as string]),
        );
        const query = searchQuery.trim().toLowerCase();
        const extraCanonical: PortalClaimItem[] = canonicalData.items
          .filter(c => !existingRefs.has(c.source_claim_id))
          .filter(c => !query || c.source_claim_id.toLowerCase().includes(query))
          .map(c => ({
            source_type: 'CANONICAL',
            source_id: c.canonical_claim_id,
            dispute_id: null,
            dispute_reference: 'CANONICAL',
            claim_reference: c.source_claim_id,
            patient_ref: c.claim?.patient_id ?? null,
            provider_ref: hospital.id,
            payer_ref: c.claim?.payer_organization_id ?? null,
            payer_name:
              c.claim?.payer_name ??
              (c.claim?.payer_organization_id ? payerNameById.get(c.claim.payer_organization_id) : undefined) ??
              'Canonical Payer',
            service_line_count:
              c.service_line_count ??
              (Array.isArray(c.claim?.service_lines)
                ? c.claim.service_lines.length
                : Array.isArray(c.claim?.lines)
                  ? c.claim.lines.length
                  : null),
            date_of_service: c.date_of_service ?? c.claim?.date_of_service ?? null,
            billed_amount: (() => { const v = c.billed_amount ?? c.claim?.billed_amount; return v != null && v !== '' ? Number(v) : null; })(),
            allowed_amount: (() => { const v = c.allowed_amount ?? c.claim?.allowed_amount; return v != null && v !== '' ? Number(v) : null; })(),
            paid_amount: (() => { const v = c.paid_amount ?? c.claim?.paid_amount; return v != null && v !== '' ? Number(v) : null; })(),
            currency: c.claim?.currency ?? 'USD',
            validation_status: 'APPROVED',
            dispute_status: 'CANONICAL_REGISTERED',
            reference_status: 'RESOLVED',
            a02_eligible: true,
            a02_ineligible_reason: null,
            remittance_status: c.remittance_status ?? 'UNVERIFIED',
            last_updated: c.registered_at,
          }));

        const mergedItems = [...extraCanonical, ...data.items];
        setClaims(mergedItems);
        setTotal(data.total + extraCanonical.length);
        setSelectedClaim(previous => mergedItems.find(item =>
          item.source_type === previous?.source_type && item.source_id === previous.source_id
        ) ?? mergedItems[0] ?? null);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Failed to fetch claims.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [hospital.id, offset, payerFilter, payers, revision, searchQuery, sourceFilter, statusFilter]);

  return (
    <div className="mx-auto max-w-7xl space-y-5 text-slate-900 pb-12">
      {/* 1. TOP HEADER & FACILITY SCOPE */}
      <header className="rounded-2xl bg-white border border-slate-200/90 p-5 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl sm:text-2xl font-extrabold text-portal-ink tracking-tight">Claims Workspace</h1>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-50 text-blue-700 border border-blue-200">
              {hospital.name}
            </span>
          </div>
          <p className="mt-1 text-xs sm:text-sm text-slate-500">
            Review claim amounts, service lines, and available payer adjudication details.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <span className="text-xs font-semibold text-slate-600 bg-slate-100 px-3 py-1.5 rounded-xl border border-slate-200">
            {total} Claims in Database
          </span>
          <button
            type="button"
            onClick={() => setRevision((v) => v + 1)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 transition-colors shadow-2xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </header>

      {/* Error alert */}
      {error && (
        <div role="alert" className="p-4 rounded-xl border border-rose-200 bg-rose-50 text-rose-800 text-sm flex items-center gap-2">
          <AlertCircle className="w-4 h-4 text-rose-600 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {canReviewIntake && <details className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
        <summary className="cursor-pointer font-semibold text-portal-ink">Import claim</summary>
        <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={event => {
          event.preventDefault(); void submitIntake(event.currentTarget);
        }}>
          <label className="grid gap-1">A01 JSON envelope with source_system and claim
            <input type="file" name="claim" accept=".json,application/json" required />
          </label>
          <button type="submit" disabled={importing} className="rounded bg-portal-accent px-3 py-1.5 text-white">
            {importing ? 'Processing…' : 'Submit claim'}
          </button>
        </form>
        {importFeedback && <p className="mt-2" role={importFeedback.error ? 'alert' : 'status'}>{importFeedback.text}</p>}
      </details>}
      {/* 2. MASTER-DETAIL SPLIT VIEW (Preserving current layout) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* LEFT COLUMN: Claims Master List (5 cols on lg) */}
        <section aria-labelledby="claim-list-heading" className="lg:col-span-5 rounded-2xl bg-white border border-slate-200/90 shadow-xs overflow-hidden flex flex-col">
          {/* List Controls */}
          <div className="p-3.5 border-b border-slate-200/80 bg-slate-50/50 space-y-2.5">
            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => { setOffset(0); setSearchQuery(e.target.value); }}
                placeholder="Search claim reference…"
                maxLength={255}
                className="w-full pl-9 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-portal-accent"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select aria-label="Source type" value={sourceFilter}
                onChange={event => { setOffset(0); setSourceFilter(event.target.value); }}>
                <option value="ALL">All sources</option>
                <option value="STAGED">Staged intake</option>
                <option value="CANONICAL">Canonical</option>
              </select>
              <select
                aria-label="Processing status"
                value={statusFilter}
                onChange={(e) => { setOffset(0); setStatusFilter(e.target.value); }}
                className="text-xs bg-white border border-slate-200 rounded-lg px-2.5 py-1 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-portal-accent"
              >
                <option value="ALL">All processing statuses</option>
                <option value="EXCEPTIONS">Exception review queue</option>
                {statuses.filter(Boolean).map(status => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}
              </select>
              <select aria-label="Payer" value={payerFilter}
                onChange={event => { setOffset(0); setPayerFilter(event.target.value); }}>
                <option value="">All payers</option>
                {payers.map(payer => payer.id && <option key={payer.id} value={payer.id}>{payer.name ?? payer.id}</option>)}
              </select>
            </div>
            {filterError && <p role="alert" className="text-xs text-rose-700">Payer and status filters could not be loaded.</p>}

            <div className="flex items-center justify-between gap-2 text-xs">
              <button type="button" disabled={loading || offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>Previous</button>
              <span className="text-slate-400 text-[11px] font-medium">
                {error ? 'Count unavailable' : loading ? 'Loading…' : claims.length ? `${offset + 1}–${offset + claims.length} of ${total}` : `0 of ${total}`}
              </span>
              <button type="button" disabled={Boolean(error) || loading || offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
            </div>
          </div>

          {/* Claims Cards Scrollable List */}
          <div className="max-h-[720px] overflow-y-auto divide-y divide-slate-100">
            {loading && (
              <div className="p-8 text-center text-xs text-slate-500">
                <RefreshCw className="w-5 h-5 text-slate-400 animate-spin mx-auto mb-2" />
                Loading claims...
              </div>
            )}

            {!loading && !error && claims.length === 0 && (
              <div className="p-8 text-center text-xs text-slate-500">
                No claims matched your search filter.
              </div>
            )}

            {!loading && !error &&
              claims.map((item) => {
                const staged = item.source_type === 'STAGED';
                const isSelected = selectedClaim?.source_id === item.source_id;
                const allowedShortfall = positiveDifference(item.allowed_amount, item.paid_amount);
                const disputeBadge = getDisputeStatusBadge(item.dispute_status || item.validation_status);

                return (
                  <button
                    key={`${item.source_type}:${item.source_id}`}
                    type="button"
                    onClick={() => setSelectedClaim(item)}
                    className={`w-full text-left p-3.5 transition-all text-xs flex flex-col gap-1.5 ${isSelected
                      ? 'bg-blue-50/70 border-l-4 border-l-portal-accent ring-1 ring-portal-accent/10'
                      : 'hover:bg-slate-50/80'
                      }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <FileText className={`w-3.5 h-3.5 ${isSelected ? 'text-portal-accent' : 'text-slate-400'}`} />
                        <span className="font-bold text-slate-900">{item.claim_reference}</span>
                      </div>
                      <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border ${disputeBadge.className}`}>
                        <span className={`w-1 h-1 rounded-full ${disputeBadge.dot}`} />
                        {staged ? item.validation_status : `Canonical · ${disputeBadge.label}`}
                      </span>
                    </div>

                    <div className="flex items-center justify-between text-slate-600">
                      <span className="font-medium text-slate-700 truncate max-w-[170px]">
                        {item.payer_name || 'Payer not reported'}
                      </span>
                      <span className="text-[11px] font-bold text-emerald-700 tabular-nums">
                        {staged ? `Billed: ${formatCurrency(item.billed_amount, item.currency)}` : `Allowed-to-paid shortfall: ${formatCurrency(allowedShortfall)}`}
                      </span>
                    </div>

                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      {/* Fixed Service Date */}
                      <span className="font-medium text-slate-500">
                        DOS: <strong className="text-slate-700">{item.date_of_service || 'Not reported'}</strong>
                      </span>
                      <span>{staged
                        ? item.service_line_count == null ? 'Submitted line count unavailable' : `${item.service_line_count} submitted lines`
                        : `Allowed: ${formatCurrency(item.allowed_amount)} · Paid: ${formatCurrency(item.paid_amount)}`}</span>
                    </div>
                  </button>
                );
              })}
          </div>
        </section>

        {/* RIGHT COLUMN: Selected Claim Detail Studio (7 cols on lg) */}
        <section aria-labelledby="claim-detail-heading" className="lg:col-span-7 rounded-2xl bg-white border border-slate-200/90 shadow-xs overflow-hidden">
          {!loading && !error && selectedClaim ? (
            selectedClaim.source_type === 'STAGED'
              ? <StagedClaimDetail key={selectedClaim.source_id} claim={selectedClaim} organizationId={hospital.id}
                canReview={canReviewIntake} onReviewed={() => setRevision(value => value + 1)}
                onStatusChange={status => {
                  const id = selectedClaim.source_id;
                  setClaims(items => items.map(item => item.source_id === id && item.source_type === 'STAGED'
                    ? { ...item, validation_status: status } : item));
                  setSelectedClaim(item => item?.source_id === id ? { ...item, validation_status: status } : item);
                }} />
              : <SelectedClaimStudio key={selectedClaim.source_id} claim={selectedClaim} organizationId={hospital.id} onReload={() => setRevision((v) => v + 1)} />
          ) : (
            <div className="p-12 text-center text-slate-400 text-sm">
              Select a claim from the list to view its complete analysis and evidence workspace.
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

// ==============================================================
// 3. SELECTED CLAIM DETAIL STUDIO COMPONENT
// ==============================================================
interface ValidationIssue {
  code: string;
  field: string;
  message: string;
}

interface A01ValidationResult {
  intake_status: string;
  validation_profile: string;
  validation_status: string;
  business_validation: { errors: ValidationIssue[]; warnings: ValidationIssue[] };
  reference_validation: { patient_status: string; provider_status: string; payer_status: string } | null;
  duplicate_detection: {
    is_duplicate: boolean;
    candidates: { existing_claim_id: string; match_type: string; confidence: string; reasons: string[] }[];
  } | null;
  normalized_claim: Record<string, unknown> | null;
  findings: Record<'required' | 'format' | 'other' | 'warnings', ValidationIssue[]>;
  review: IntakeReviewState;
}

interface IntakeReviewState {
  can_validate: boolean;
  is_exception: boolean;
}

function A01ValidationFindings({ result }: { result: A01ValidationResult }) {
  const { required, format, other, warnings } = result.findings;
  const incompleteDuplicateCheck = warnings.some(issue => issue.code === 'DUPLICATE_CHECK_INCOMPLETE');
  return <div className="space-y-3">
    <p role="status"><strong>Validation status</strong> {result.validation_status.replaceAll('_', ' ')}</p>
    <p className="text-slate-600">Profile {result.validation_profile}</p>
    {result.reference_validation && <dl className="grid grid-cols-3 gap-2">
      {(['patient', 'provider', 'payer'] as const).map(entity => <div key={entity}>
        <dt className="capitalize font-semibold">{entity} reference</dt>
        <dd>{result.reference_validation?.[`${entity}_status`].replaceAll('_', ' ')}</dd>
      </div>)}
    </dl>}
    {[
      { label: 'Required-field errors', issues: required },
      { label: 'Format errors', issues: format },
      { label: 'Other validation errors', issues: other },
      { label: 'Warnings', issues: warnings },
    ].map(({ label, issues }) => <div key={label}>
      <h4 className="font-semibold">{label} ({issues.length})</h4>
      {issues.length > 0 && <ul className="list-disc pl-5">
        {issues.map((issue, index) => <li key={`${issue.code}:${issue.field}:${index}`}>
          <strong>{issue.field}</strong> · {issue.message} ({issue.code})
        </li>)}
      </ul>}
    </div>)}
    <div>
      <h4 className="font-semibold">Duplicate detection</h4>
      <p>{result.duplicate_detection === null ? 'Duplicate check did not run.' :
        result.duplicate_detection.is_duplicate ? 'Potential duplicate found.' :
          incompleteDuplicateCheck ? 'No duplicate candidates among comparable receipts.' : 'No duplicate candidates found.'}</p>
      {result.duplicate_detection && <ul className="list-disc pl-5">
        {result.duplicate_detection.candidates.map((candidate, index) =>
          <li key={`${candidate.existing_claim_id}:${candidate.match_type}:${index}`}>
            {candidate.existing_claim_id} · {candidate.match_type.replaceAll('_', ' ')} · {candidate.confidence}
            <div>{candidate.reasons.join(' · ')}</div>
          </li>)}
      </ul>}
    </div>
    {result.normalized_claim && <details>
      <summary className="cursor-pointer font-semibold">Normalized claim information</summary>
      <pre className="mt-1 max-h-72 overflow-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify(result.normalized_claim, null, 2)}</pre>
    </details>}
  </div>;
}

export function StagedClaimDetail({ claim, organizationId, canReview, onReviewed, onStatusChange, onOpenCanonical }: {
  claim: PortalClaimItem;
  organizationId: string;
  canReview: boolean;
  onReviewed: () => void;
  onStatusChange: (status: string) => void;
  onOpenCanonical?: (claimId: string) => void;
}) {
  const [lines, setLines] = useState<{
    intake_line_id: string;
    line_number: number;
    service_code: string | null;
    service_date: string | null;
    source_net_amount: string | null;
    currency: string | null;
  }[] | null>(null);
  const [adjudicatedCount, setAdjudicatedCount] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [reviewError, setReviewError] = useState('');
  const [reviewPending, setReviewPending] = useState(false);
  const [validation, setValidation] = useState<A01ValidationResult | null>(null);
  const [validationError, setValidationError] = useState('');
  const [validating, setValidating] = useState(false);
  const [review, setReview] = useState<IntakeReviewState | null>(null);
  const [canonicalId, setCanonicalId] = useState<string | null>(null);
  const [workflowMessage, setWorkflowMessage] = useState('');
  const [previousCanonicalId, setPreviousCanonicalId] = useState<string | null>(null);
  const [history, setHistory] = useState<{ status: string; evaluated_at: string }[]>([]);
  const [audit, setAudit] = useState<{ event_type: string; occurred_at: string }[]>([]);
  const intakePath = `${base}/organizations/${organizationId}/claim-intakes/${claim.source_id}`;
  useEffect(() => {
    const controller = new AbortController();
    void request<{
      intake: { lines: NonNullable<typeof lines> };
      adjudicated_service_line_count?: number | null;
      review: IntakeReviewState;
      saved_validation: A01ValidationResult | null;
      registrations: { canonical_claim_id: string; intake_id: string }[];
      processing_history?: typeof history;
      review_events?: typeof audit;
    }>(
      `${base}/claim-intake-monitor/${claim.source_id}`, { signal: controller.signal },
    ).then(data => {
      if (controller.signal.aborted) return;
      setLines(data.intake.lines);
      setAdjudicatedCount(data.adjudicated_service_line_count ?? null);
      setReview(data.review);
      setValidation(data.saved_validation);
      setCanonicalId(data.registrations.find(row => row.intake_id === claim.source_id)?.canonical_claim_id ?? null);
      setPreviousCanonicalId(data.registrations.find(row => row.intake_id !== claim.source_id)?.canonical_claim_id ?? null);
      setHistory(data.processing_history ?? []);
      setAudit(data.review_events ?? []);
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Unable to load service lines.');
    });
    return () => controller.abort();
  }, [claim.source_id]);

  async function reviewDuplicate(form: HTMLFormElement) {
    const values = new FormData(form);
    const reason = String(values.get('reason') ?? '').trim();
    if (!reason) {
      setReviewError('Enter a review reason.');
      return;
    }
    setReviewError('');
    setReviewPending(true);
    try {
      const decision = values.get('decision');
      await request(`${intakePath}/exception-review`, {
        method: 'POST',
        body: JSON.stringify({
          decision, reason,
          ...(decision === 'ACCEPT_REVISION' ? { expected_previous_claim_id: previousCanonicalId } : {}),
        }),
      });
      onReviewed();
    } catch (failure) {
      setReviewError(failure instanceof Error ? failure.message : 'Duplicate review could not be saved.');
    } finally {
      setReviewPending(false);
    }
  }

  async function runValidation() {
    setValidationError('');
    setWorkflowMessage('');
    setValidating(true);
    try {
      const saved = await request<A01ValidationResult & { canonical_claim_id?: string }>(`${intakePath}/validation`, { method: 'POST' });
      setValidation(saved);
      setReview(saved.review);
      if (saved.canonical_claim_id) {
        setCanonicalId(saved.canonical_claim_id);
      }
      onStatusChange(saved.intake_status);
      setWorkflowMessage(saved.intake_status === 'APPROVED' ? 'Claim automatically validated and canonicalized.' : 'A01 revalidation complete.');
    } catch (failure) {
      setValidationError(failure instanceof Error ? failure.message : 'A01 validation could not run.');
    } finally {
      setValidating(false);
    }
  }
  return <div className="p-5 space-y-4">
    <h2 id="claim-detail-heading" className="font-bold text-portal-ink">{claim.claim_reference}</h2>
    <dl className="grid grid-cols-2 gap-3 text-sm">
      {[
        ['Source', 'Staged intake'], ['Intake status', claim.validation_status],
        ['Patient reference', claim.patient_ref], ['Payer', claim.payer_name],
        ['Service date', claim.date_of_service], ['Billed', formatCurrency(claim.billed_amount, claim.currency)],
        ['Allowed amount', formatCurrency(claim.allowed_amount, claim.currency)],
        ['Paid amount', formatCurrency(claim.paid_amount, claim.currency)],
        ['Submitted service lines', lines?.length ?? claim.service_line_count ?? (error ? 'Unavailable' : 'Loading…')],
        ['Adjudicated service lines', adjudicatedCount ?? (error ? 'Unavailable' : lines === null ? 'Loading…' : 'Not reported')],
      ].map(([label, value]) => <div key={label}><dt className="font-semibold">{label}</dt><dd>{value ?? 'Not reported'}</dd></div>)}
    </dl>
    <section aria-label="A01 Processing Outcome" className="space-y-3 rounded-lg border border-slate-200 p-3 text-sm">
      {canonicalId ? (
        <div className="rounded-md bg-emerald-50 border border-emerald-200 p-3 text-emerald-800">
          <div className="flex items-center gap-2 font-semibold text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
            <span>Automatically Processed & Canonical Claim Created</span>
          </div>
          <p className="mt-1 text-xs text-emerald-700 break-all">
            Canonical Claim Reference: <span className="font-mono font-medium">{canonicalId}</span>
          </p>
        </div>
      ) : review?.is_exception ? (
        <div className="rounded-md bg-amber-50 border border-amber-200 p-3 text-amber-900">
          <div className="flex items-center gap-2 font-semibold">
            <AlertCircle className="h-4 w-4 text-amber-600" />
            <span>Exception Requires Review</span>
          </div>
          <p className="mt-1 text-xs text-amber-700">
            This claim encountered validation or reference issues and requires human review or correction before automatic processing can complete.
          </p>
        </div>
      ) : null}

      {canReview && review?.can_validate && !canonicalId && (
        <div className="space-y-1">
          <p className="text-xs text-slate-700">The current intake service can register this claim automatically if revalidation passes.</p>
          <button type="button" onClick={() => void runValidation()} disabled={validating || reviewPending}
          className="rounded bg-slate-900 text-white px-3 py-1.5 font-semibold text-sm hover:bg-slate-800 disabled:opacity-50">
          {validating ? 'Revalidating claim…' : 'Revalidate Claim'}
          </button>
        </div>
      )}

      {validating && <p role="status">Checking the submitted claim…</p>}
      {validationError && <p role="alert" className="text-red-600 font-medium">{validationError}</p>}
      {workflowMessage && <p role="status" className="text-emerald-700 font-medium">{workflowMessage}</p>}
      {validation && <A01ValidationFindings result={validation} />}
      {(history.length > 0 || audit.length > 0) && <details>
        <summary className="cursor-pointer font-semibold">Processing history</summary>
        <ul className="list-disc pl-5">
          {history.map((event, index) => <li key={`${event.evaluated_at}:${index}`}>
            {event.status.replaceAll('_', ' ')} · {event.evaluated_at}
          </li>)}
          {audit.map((event, index) => <li key={`${event.occurred_at}:${index}`}>
            {event.event_type.replaceAll('_', ' ')} · {event.occurred_at}
          </li>)}
        </ul>
      </details>}
    </section>
    {canReview && review?.is_exception && <form
      className="space-y-2 rounded-lg border border-slate-200 p-3 text-sm"
      onSubmit={event => { event.preventDefault(); void reviewDuplicate(event.currentTarget); }}>
      <h3 className="font-semibold">A01 Exception Review</h3>
      <label className="block">Decision
        <select name="decision" required className="ml-2 rounded border border-slate-300">
          <option value="">Select a decision</option>
          <option value="RETURN_FOR_CORRECTION">Return for correction</option>
          <option value="REJECT">Reject</option>
          {previousCanonicalId && validation?.duplicate_detection?.candidates.some(item => item.match_type === 'RESOURCE_REVISION') &&
            <option value="ACCEPT_REVISION">Accept source revision</option>}
        </select>
      </label>
      <label className="block">Review reason
        <textarea name="reason" required maxLength={2000} className="mt-1 block w-full rounded border border-slate-300 p-2" />
      </label>
      {reviewError && <p role="alert">{reviewError}</p>}
      <button type="submit" disabled={reviewPending} className="rounded border border-slate-300 px-3 py-1.5">
        {reviewPending ? 'Saving…' : 'Save duplicate review'}
      </button>
    </form>}
    <h3 className="font-semibold">Submitted service lines</h3>
    {error ? <p role="alert">{error}</p> : lines === null ? <p role="status">Loading service lines…</p> :
      lines.length === 0 ? <p>No service lines recorded.</p> : <ul className="divide-y divide-slate-100">
        {lines.map(line => <li key={line.intake_line_id} className="py-2 text-sm">
          Line {line.line_number} · {line.service_code ?? 'Code not reported'} · {line.service_date ?? 'Date not reported'} · {formatCurrency(line.source_net_amount, line.currency)}
        </li>)}
      </ul>}
    {canonicalId && (
      <section aria-label="Documents and Evidence" className="pt-4 border-t border-slate-200">
        {onOpenCanonical && <button type="button" className="mb-3 font-semibold text-portal-accent underline"
          onClick={() => onOpenCanonical(canonicalId)}>Open registered claim</button>}
        <DocumentsEvidenceStudio
          claimId={canonicalId}
          organizationId={organizationId}
        />
      </section>
    )}
  </div>;
}

interface A03UnderpaymentAssessment {
  assessment_id: string;
  analysis_id: string;
  assessment_version: number;
  assessment_status: string;
  total_potential_underpayment: string | number | null;
  currency?: string | null;
  summary: string;
  limitations?: string[];
  assessed_at: string;
  findings?: Array<{
    finding_type?: string;
    line_number?: number | null;
    service_code?: string | null;
    potential_underpayment?: string | number | null;
    summary?: string | null;
  }>;
}

interface A04AssessmentRecord {
  assessment_id: string;
  claim_id: string;
  execution_status?: string;
  assessment_status?: string;
  executed_at?: string;
  created_at?: string;
  denial_category?: string | null;
  overall_denial_category?: string | null;
  primary_disallowance_reason?: string | null;
  clinical_rebuttal?: string | null;
  recommended_dispute_arguments?: string[];
  available_evidence?: string[];
  missing_evidence?: string[];
  limitations?: string[];
  evidence_references?: Array<{ source_type?: string; source_id?: string; detail?: string }>;
  code_assessments?: Array<{
    code?: string;
    group_code?: string;
    reason_code?: string;
    title?: string;
    explanation?: string;
    rebuttal?: string;
  }>;
  result?: Record<string, unknown> & {
    assessment_status?: string;
    execution_status?: string;
    clinical_rebuttal?: string;
    overall_denial_category?: string;
    primary_disallowance_reason?: string;
    available_evidence?: string[];
    missing_evidence?: string[];
    limitations?: string[];
    evidence_references?: Array<{ source_type?: string; source_id?: string; detail?: string }>;
  };
}

interface A05DeterminationRecord {
  determination_id?: string;
  eligibility_id?: string;
  claim_id: string;
  status?: string;
  eligibility_status?: string;
  is_eligible?: boolean;
  statutory_regime?: string;
  service_type?: string;
  coverage_type?: string;
  ruleset_version?: string;
  rule_version?: string;
  unresolved_facts?: string[];
  eligibility_rationale?: string[];
  determination_reason?: string;
  reason?: string;
  executed_at?: string;
  created_at?: string;
  result?: Record<string, unknown>;
}

interface A10ReadinessRecord {
  assessment_id: string;
  stage: string;
  readiness_status: string;
  total_requirements: number;
  satisfied_requirements: number;
  missing_requirements: number;
  incomplete_requirements: number;
  review_required_count: number;
  checklist_version: string;
  assessed_at: string;
  evaluated_document_ids: string[];
  limitations: string[];
  findings: {
    requirement_code: string;
    category: string;
    status: string;
    severity?: string;
    description?: string;
    explanation?: string;
  }[];
}

export function SelectedClaimStudio({
  claim,
  organizationId,
  permissions,
  onReload: _onReload,
}: {
  claim: PortalClaimItem;
  organizationId: string;
  permissions?: string[];
  onReload: () => void;
}) {
  const [detail, setDetail] = useState<WorkspaceDetailData | null>(null);
  const [documents, setDocuments] = useState<AttachedDocument[]>([]);
  const [activeTab, setActiveTab] = useState<'line-items' | 'a02-analysis' | 'a03-underpayment' | 'a05-eligibility' | 'carc-rarc' | 'a10-readiness' | 'documents'>('line-items');
  const [loadingDetail, setLoadingDetail] = useState(true);
  const [detailError, setDetailError] = useState('');
  const [documentsError, setDocumentsError] = useState('');
  const [detailRevision, setDetailRevision] = useState(0);
  const [runningAnalysis, setRunningAnalysis] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [analysisNotice, setAnalysisNotice] = useState<string | null>(null);
  const [a03Assessment, setA03Assessment] = useState<A03UnderpaymentAssessment | null>(null);
  const [runningA03, setRunningA03] = useState(false);
  const [a03Error, setA03Error] = useState<string | null>(null);
  const [a04Assessment, setA04Assessment] = useState<A04AssessmentRecord | null>(null);
  const [runningA04, setRunningA04] = useState(false);
  const [a04Error, setA04Error] = useState<string | null>(null);
  const [a05Determination, setA05Determination] = useState<A05DeterminationRecord | null>(null);
  const [runningA05, setRunningA05] = useState(false);
  const [a05Error, setA05Error] = useState<string | null>(null);
  const [a05Coverage, setA05Coverage] = useState('UNKNOWN');
  const [a05Network, setA05Network] = useState('UNKNOWN');
  const [a05Pos, setA05Pos] = useState('UNKNOWN');
  const [a10Readiness, setA10Readiness] = useState<A10ReadinessRecord | null>(null);
  const [a10Stage, setA10Stage] = useState<'INITIATION' | 'ENTITY_SELECTION' | 'OFFER_SUBMISSION'>('INITIATION');
  const [runningA10, setRunningA10] = useState(false);
  const [a10Error, setA10Error] = useState<string | null>(null);
  const [copiedHash, setCopiedHash] = useState(false);
  const [copiedSnapshotId, setCopiedSnapshotId] = useState(false);
  const [copiedDetId, setCopiedDetId] = useState(false);

  const orgId = organizationId;
  const headers = { 'X-Provider-Organization-ID': orgId };

  // Fetch complete granular workspace detail and documents
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setLoadingDetail(true);
    setDetailError('');
    setDocumentsError('');

    const claimId = claim.source_id;

    // 1. Fetch complete granular workspace detail
    const options = { headers: { 'X-Provider-Organization-ID': orgId }, cache: 'no-store' as const, signal: controller.signal };
    const fetchDetail = request<WorkspaceDetailData>(`${base}/claims/${claimId}/workspace-detail`, options)
      .catch(error => {
        if (active) { setDetailError(error.message); setDetail(null); }
        return null;
      });

    // 2. Fetch attached documents
    const fetchDocs = request<{ documents: AttachedDocument[] }>(`${base}/documents/claim/${claimId}`, options)
      .then((res) => res.documents ?? [])
      .catch(error => {
        if (active) setDocumentsError(error.message);
        return [];
      });

    const fetchA04 = request<A04AssessmentRecord>(`${base}/carc-rarc/claims/${claimId}/latest`, options)
      .catch(error => {
        if (active && !(error instanceof ApiError && error.status === 404)) setA04Error(error.message);
        return null;
      });
    void Promise.all([fetchDetail, fetchDocs, fetchA04]).then(async ([wsDetail, docs, latestA04]) => {
      if (!active) return;
      if (latestA04) setA04Assessment(latestA04);
      if (wsDetail) {
        setDetail(wsDetail);
        const c = wsDetail.claim as Record<string, unknown>;
        setA05Coverage(typeof c.coverage_type === 'string' && c.coverage_type ? c.coverage_type : 'UNKNOWN');
        setA05Network(typeof c.network_status === 'string' && c.network_status ? c.network_status : 'UNKNOWN');
        setA05Pos(typeof c.place_of_service === 'string' && c.place_of_service ? c.place_of_service : 'UNKNOWN');
        if (wsDetail.a02_snapshot?.analysis_id) {
          const latestA03 = await request<A03UnderpaymentAssessment>(
            `${base}/${wsDetail.a02_snapshot.analysis_kind === 'CANONICAL' ? 'analysis' : 'canonical-analysis'}/${wsDetail.a02_snapshot.analysis_id}/underpayment/latest`,
            options,
          ).catch(error => {
            if (active && !(error instanceof ApiError && error.status === 404)) setA03Error(error.message);
            return null;
          });
          if (active) setA03Assessment(latestA03);
        } else {
          setA03Assessment(null);
        }
      }
      setDocuments(docs);
      setLoadingDetail(false);
    });

    return () => {
      active = false;
      controller.abort();
    };
  }, [claim.source_id, detailRevision, orgId]);

  // Financial values: Separating Allowed Amount vs. QPA Benchmark vs. Underpayment
  const billed = detail?.financials.billed_amount ?? claim.billed_amount;
  const allowed = detail?.financials.allowed_amount ?? claim.allowed_amount;
  const paid = detail?.financials.paid_amount ?? claim.paid_amount;
  const qpa = detail?.lines.length && detail.lines.every(line => line.qpa_amount != null)
    ? detail.financials.qpa_amount
    : null;
  const allowedShortfall = positiveDifference(allowed, paid);
  const qpaShortfall = positiveDifference(qpa, paid);

  // Status separation: 4 distinct dimensions (Priority 6)
  const ingestionBadge = getClaimProcessingBadge(
    detail?.status_dimensions?.ingestion_status || detail?.claim.claim_status || claim.validation_status
  );
  const remittanceBadge = getRemittanceStatusBadge(
    detail?.status_dimensions?.remittance_status || claim.remittance_status
  );
  const disputeLifecycleBadge = getDisputeStatusBadge(
    detail?.status_dimensions?.dispute_status || detail?.claim.dispute_status || claim.dispute_status
  );
  const a05Badge = getA05EligibilityBadge(
    detail?.status_dimensions?.regulatory_status || detail?.a05_eligibility.eligibility_status
  );

  function copyText(val: string, setter: (b: boolean) => void) {
    void navigator.clipboard.writeText(val);
    setter(true);
    setTimeout(() => setter(false), 2000);
  }

  async function handleRunAnalysis() {
    setRunningAnalysis(true);
    setAnalysisError(null);
    setAnalysisNotice(null);
    try {
      const res = await request<{
        analysis_id?: string;
        analysis_version?: number;
        created_at?: string;
      }>(`${base}/organizations/${orgId}/canonical-claims/${claim.source_id}/analysis`, {
        method: 'POST',
        headers,
      });
      setDetailRevision((prev) => prev + 1);
      setAnalysisNotice(
        res?.analysis_id
          ? `A02 Completed (Version ${res.analysis_version ?? 1}) • Snapshot ${res.analysis_id}`
          : 'A02 analysis completed.'
      );
    } catch (err) {
      setAnalysisError(err instanceof Error ? err.message : 'Unable to run A02 analysis.');
    } finally {
      setRunningAnalysis(false);
    }
  }

  async function handleRunUnderpayment() {
    const snapshot = detail?.a02_snapshot;
    if (!snapshot?.analysis_id) return;
    setRunningA03(true);
    setA03Error(null);
    try {
      const res = await request<A03UnderpaymentAssessment>(
        `${base}/${snapshot.analysis_kind === 'CANONICAL' ? 'analysis' : 'canonical-analysis'}/${snapshot.analysis_id}/underpayment`,
        {
          method: 'POST',
          headers,
          body: JSON.stringify({}),
        },
      );
      setA03Assessment(res);
    } catch (err) {
      setA03Error(err instanceof Error ? err.message : 'Unable to run A03 underpayment detection.');
    } finally {
      setRunningA03(false);
    }
  }

  async function handleRunA04() {
    setRunningA04(true);
    setA04Error(null);
    try {
      const res = await request<A04AssessmentRecord>(
        `${base}/carc-rarc/claims/${claim.source_id}`,
        {
          method: 'POST',
          headers,
          body: JSON.stringify({
            claim_id: claim.source_id,
            organization_id: orgId,
          }),
        },
      );
      setA04Assessment(res);
    } catch (err) {
      setA04Error(err instanceof Error ? err.message : 'Unable to run A04 CARC/RARC assessment.');
    } finally {
      setRunningA04(false);
    }
  }

  async function handleRunA05() {
    setRunningA05(true);
    setA05Error(null);
    try {
      const res = await request<A05DeterminationRecord>(
        `${base}/federal-idr/claims/${claim.source_id}?persist=false`,
        {
          method: 'POST',
          headers,
          body: JSON.stringify({
            claim_id: claim.source_id,
            organization_id: orgId,
            coverage_type: a05Coverage,
            network_status: a05Network,
            place_of_service: a05Pos,
          }),
        },
      );
      setA05Determination(res);
    } catch (err) {
      setA05Error(err instanceof Error ? err.message : 'Unable to run A05 Federal IDR eligibility.');
    } finally {
      setRunningA05(false);
    }
  }

  async function handleRunA10() {
    setRunningA10(true);
    setA10Error(null);
    try {
      const res = await request<A10ReadinessRecord>(
        `${base}/evidence-readiness/assess/claim/${claim.source_id}?stage=${a10Stage}`,
        { method: 'POST', headers },
      );
      setA10Readiness(res);
    } catch (err) {
      setA10Error(err instanceof Error ? err.message : 'Unable to run A10 Evidence Readiness.');
    } finally {
      setRunningA10(false);
    }
  }

  return (
    <div className="p-5 sm:p-6 space-y-5">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3 pb-4 border-b border-slate-100">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-black text-portal-ink tracking-tight">{claim.claim_reference}</h2>
            <span className="font-mono text-xs font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-600">
              {detail?.claim.dispute_reference || claim.dispute_reference || 'DIS-CASE'}
            </span>
          </div>

          <p className="mt-1.5 text-xs text-slate-500 font-medium">
            Payer: <strong className="text-slate-800">{claim.payer_name}</strong> • Patient Ref:{' '}
            <span className="font-mono text-slate-700">{detail?.claim.patient_reference || claim.patient_ref || 'MBR-001'}</span> • Service Date:{' '}
            <strong className="text-slate-800">{detail?.claim.service_date || claim.date_of_service || 'Not reported'}</strong>
          </p>

          {/* 4 DISTINCT STATUS DIMENSIONS (Priority 6) */}
          <div className="flex flex-wrap items-center gap-1.5 mt-2.5">
            <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight mr-0.5">Status Dimensions:</span>
            {/* Dimension 1: Claim Ingestion */}
            <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-bold border ${ingestionBadge.className}`} title="Claim Intake / Ingestion Status">
              {ingestionBadge.label}
            </span>
            {/* Dimension 2: Remittance Reconciliation */}
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold border ${remittanceBadge.className}`} title="ERA / 835 Remittance Reconciliation Status">
              <Receipt className="w-3 h-3" />
              {remittanceBadge.label}
            </span>
            {/* Dimension 3: Dispute Lifecycle */}
            <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold border ${disputeLifecycleBadge.className}`} title="Dispute Case Stage">
              <span className={`w-1.5 h-1.5 rounded-full ${disputeLifecycleBadge.dot}`} />
              {disputeLifecycleBadge.label}
            </span>
            {/* Dimension 4: Regulatory IDR Eligibility */}
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-bold border ${a05Badge.className}`} title="A05 Federal IDR Statutory Determination (45 CFR § 149)">
              <ShieldCheck className="w-3 h-3" />
              {a05Badge.label}
            </span>
          </div>
        </div>

        {/* Right side facility badge */}
        <div className="flex items-center gap-2 self-start">
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-bold border border-slate-200 bg-slate-50 text-slate-700">
            <Layers className="w-3.5 h-3.5 text-portal-accent" />
            D1 / D2 Monolith Studio
          </span>
        </div>
      </div>

      {/* 5 FINANCIAL & BENCHMARK KPI CHIPS: SEPARATING ALLOWED vs QPA vs UNDERPAYMENT (Priority 1) */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
        {/* Chip 1: Billed Charge */}
        <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
          <span className="text-[10px] font-bold text-slate-500 uppercase tracking-tight block">Billed Charge</span>
          <span className="text-base font-black text-slate-800 tabular-nums">{formatCurrency(billed)}</span>
          <span className="text-[10px] text-slate-400 block mt-0.5">Facility List Rate</span>
        </div>

        {/* Chip 2: Payer Allowed Amount (SEPARATED FROM QPA) */}
        <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
          <span className="text-[10px] font-bold text-slate-600 uppercase tracking-tight block">Payer Allowed</span>
          <span className="text-base font-black text-slate-800 tabular-nums">{formatCurrency(allowed)}</span>
          <span className="text-[10px] text-slate-500 block mt-0.5">Remittance EOB Rate</span>
        </div>

        {/* Chip 3: QPA Statutory Benchmark (SEPARATED FROM ALLOWED) */}
        <div className="p-2.5 rounded-xl bg-indigo-50/70 border border-indigo-200">
          <span className="text-[10px] font-bold text-indigo-700 uppercase tracking-tight block">Reported QPA</span>
          <span className="text-base font-black text-indigo-900 tabular-nums">{formatCurrency(qpa)}</span>
          <span className="text-[10px] text-indigo-600 block mt-0.5">45 CFR § 149 Median</span>
        </div>

        {/* Chip 4: Payer Remitted Paid */}
        <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
          <span className="text-[10px] font-bold text-slate-500 uppercase tracking-tight block">Payer Paid</span>
          <p className="text-xs text-slate-600">Patient responsibility: {formatCurrency(detail?.financials.patient_responsibility_amount, claim.currency)}</p>
          <span className="text-base font-black text-emerald-700 tabular-nums">{formatCurrency(paid)}</span>
          <span className="text-[10px] text-slate-500 block mt-0.5">Actual Remitted</span>
        </div>

        {/* Chip 5: Corrected Underpayment Calculation */}
        <div className="p-2.5 rounded-xl bg-emerald-50/80 border border-emerald-200">
          <span className="text-[10px] font-bold text-emerald-800 uppercase tracking-tight block">QPA-to-paid shortfall</span>
          <span className="text-base font-black text-emerald-900 tabular-nums">{formatCurrency(qpaShortfall)}</span>
          <span className="text-[10px] text-emerald-700 font-semibold block mt-0.5">
            Allowed-to-paid shortfall: {formatCurrency(allowedShortfall)}
          </span>
        </div>
      </div>

      {/* Navigation Tabs (Including dedicated A03 tab and A02 provenance) */}
      <div className="flex border-b border-slate-200 text-xs font-bold overflow-x-auto">
        {[
          { id: 'line-items', label: 'Service Line Items' },
          { id: 'a02-analysis', label: 'A02 Snapshot & ERA Provenance' },
          { id: 'a03-underpayment', label: 'A03 Underpayment Assessment' },
          { id: 'a05-eligibility', label: 'A05 Federal IDR Eligibility' },
          { id: 'carc-rarc', label: 'A04 CARC / RARC Denial Codes' },
          { id: 'a10-readiness', label: 'A10 Evidence Readiness' },
          { id: 'documents', label: documentsError || loadingDetail ? 'Documents & Evidence' : `Documents & Evidence (${documents.length})` },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id as typeof activeTab)}
            className={`py-2 px-3 sm:px-4 border-b-2 font-bold whitespace-nowrap transition-colors ${activeTab === tab.id
              ? 'border-portal-accent text-portal-accent'
              : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {detailError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm">
        <p>Could not load claim detail. {detailError}</p>
        <button type="button" className="mt-1 font-semibold underline" onClick={() => setDetailRevision(value => value + 1)}>Retry claim detail</button>
      </div>}

      {/* TAB 1: Service Line Items Table */}
      {activeTab === 'line-items' && (
        <div className="space-y-3">
          {loadingDetail && <p className="text-xs text-slate-500">Loading service lines...</p>}
          {!loadingDetail && detail && detail.lines.length === 0 && (
            <p className="text-xs text-slate-500">No individual line items recorded for this claim.</p>
          )}
          {detail?.lines && detail.lines.length > 0 && (
            <div className="overflow-x-auto border border-slate-200 rounded-xl">
              <table className="w-full text-left text-xs whitespace-nowrap">
                <thead className="bg-slate-50 text-slate-600 font-bold border-b border-slate-200">
                  <tr>
                    <th className="py-2.5 px-3">Line #</th>
                    <th className="py-2.5 px-3">CPT & Procedure</th>
                    <th className="py-2.5 px-3">Setting</th>
                    <th className="py-2.5 px-3">Modifiers</th>
                    <th className="py-2.5 px-3 text-right">Billed</th>
                    <th className="py-2.5 px-3 text-right">Payer Allowed</th>
                    <th className="py-2.5 px-3 text-right">Reported QPA</th>
                    <th className="py-2.5 px-3 text-right">Payer Paid</th>
                    <th className="py-2.5 px-3 text-right">QPA-to-paid shortfall</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {detail.lines.map((line) => {
                    const lineBilled = line.billed_amount;
                    const lineAllowed = line.allowed_amount;
                    const linePaid = line.paid_amount;
                    const lineQpa = line.qpa_amount;
                    const lineQpaShortfall = positiveDifference(lineQpa, linePaid);

                    return (
                      <tr key={line.line_item_id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-3 font-mono font-bold text-slate-600">{line.line_number}</td>
                        <td className="py-2.5 px-3 font-semibold text-slate-800">{getCptName(line.service_code)}</td>
                        <td className="py-2.5 px-3 text-slate-600">{getPosLabel(line.place_of_service)}</td>
                        <td className="py-2.5 px-3 text-slate-600">
                          {line.modifiers && line.modifiers.length > 0 ? (
                            <span className="font-mono bg-slate-100 px-1.5 py-0.5 rounded text-[11px]">
                              {line.modifiers.join(', ')}
                            </span>
                          ) : (
                            'None'
                          )}
                        </td>
                        <td className="py-2.5 px-3 text-right text-slate-700">{formatCurrency(lineBilled)}</td>
                        {/* Separate Allowed and QPA */}
                        <td className="py-2.5 px-3 text-right text-slate-700 font-semibold">{formatCurrency(lineAllowed)}</td>
                        <td className="py-2.5 px-3 text-right font-bold text-indigo-800">{formatCurrency(lineQpa)}</td>
                        <td className="py-2.5 px-3 text-right text-emerald-700 font-bold">{formatCurrency(linePaid)}</td>
                        {/* Corrected Underpayment Calculation */}
                        <td className="py-2.5 px-3 text-right font-black text-emerald-800">{formatCurrency(lineQpaShortfall)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: A02 SNAPSHOT PROVENANCE & ERA / 835 PROVENANCE (Priorities 3 & 4) */}
      {activeTab === 'a02-analysis' && (
        <div className="space-y-4 text-xs">
          {/* Card 1: A02 Analysis Snapshot Integrity */}
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="font-bold text-portal-ink flex items-center gap-1.5 uppercase tracking-wider">
                <FileCheck2 className="w-4 h-4 text-portal-accent" />
                A02 Analysis Snapshot Provenance
              </h4>
              <div className="flex items-center gap-2">
                {detail?.a02_snapshot.analysis_id ? (
                  <span className="text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2.5 py-1 rounded-full border border-emerald-200 flex items-center gap-1">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                    {detail.a02_snapshot.analysis_status || 'Saved analysis'} (v{detail.a02_snapshot.analysis_version})
                  </span>
                ) : (
                  <span className="text-[11px] font-bold text-amber-800 bg-amber-50 px-2.5 py-1 rounded-full border border-amber-200">
                    A02 Pending / Not Run
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => void handleRunAnalysis()}
                  disabled={runningAnalysis || (permissions != null && !permissions.includes('analysis:execute'))}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-portal-accent text-white hover:bg-portal-accent-hover disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
                >
                  {runningAnalysis ? 'Running Analysis...' : 'Run Analysis'}
                </button>
              </div>
            </div>
            {analysisNotice && (
              <p className="text-xs font-medium text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2">
                {analysisNotice}
              </p>
            )}
            {analysisError && (
              <p className="text-xs font-medium text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                {analysisError}
              </p>
            )}

            {detail?.a02_snapshot.analysis_id && (
              <dl aria-label="Claim payment summary" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  ['Billed', billed],
                  ['Payer allowed', allowed],
                  ['Payer paid', paid],
                  ['Patient responsibility (remittance)', detail.financials.patient_responsibility_amount],
                ].map(([label, amount]) => (
                  <div key={label} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                    <dt className="text-slate-600">{label}</dt>
                    <dd className="mt-1 text-base font-semibold tabular-nums text-portal-ink">
                      {formatCurrency(amount, detail.claim.currency ?? claim.currency)}
                    </dd>
                  </div>
                ))}
              </dl>
            )}

            <p className="text-slate-600 leading-relaxed">
              Agent A02 establishes immutable financial calculation integrity. All downstream evaluations in A03 and A12 strictly consume this persisted snapshot without independent recalculation.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">A02 Snapshot Analysis ID (UUID)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a02_snapshot.analysis_id || 'Not analyzed yet'}</span>
                  {detail?.a02_snapshot.analysis_id && (
                    <button
                      type="button"
                      onClick={() => copyText(detail?.a02_snapshot.analysis_id || '', setCopiedSnapshotId)}
                      className="p-1 hover:bg-slate-100 rounded text-slate-500"
                      title="Copy Snapshot ID"
                    >
                      <Copy className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                {copiedSnapshotId && <span className="text-[10px] text-emerald-600 font-bold">Copied ID to clipboard!</span>}
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Snapshot Version, Status & Timestamp</span>
                <div className="bg-white p-1.5 rounded border border-slate-200 flex flex-wrap items-center justify-between gap-2 font-bold text-slate-700">
                  <span>{detail?.a02_snapshot.analysis_id ? `Version ${detail.a02_snapshot.analysis_version} (Canonical)` : 'No persisted A02 snapshot'}</span>
                  <span className={detail?.a02_snapshot.analysis_id ? 'text-emerald-700 font-semibold' : 'text-slate-500 font-semibold'}>
                    {detail?.a02_snapshot.canonical_integrity || detail?.a02_snapshot.analysis_status || 'NOT_ANALYZED'}
                  </span>
                </div>
                <span className="text-[10px] text-slate-500 font-mono block">
                  Executed: {detail?.a02_snapshot.created_at ? new Date(detail.a02_snapshot.created_at).toLocaleString() : 'Not run yet'}
                </span>
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1 sm:col-span-2">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Source Snapshot Hash (SHA-256)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a02_snapshot.source_snapshot_hash || 'Unavailable until A02 snapshot is persisted'}</span>
                  {detail?.a02_snapshot.source_snapshot_hash && (
                    <button
                      type="button"
                      onClick={() => copyText(detail?.a02_snapshot.source_snapshot_hash || '', setCopiedHash)}
                      className="p-1 hover:bg-slate-100 rounded text-slate-500"
                      title="Copy SHA-256 Hash"
                    >
                      <Copy className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                {copiedHash && <span className="text-[10px] text-emerald-600 font-bold">Copied hash to clipboard!</span>}
              </div>
            </div>
          </div>

          {/* Card 2: ERA / 835 Remittance & Adjudication Provenance (Priority 3) */}
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
            <div className="flex items-center justify-between">
              <h4 className="font-bold text-portal-ink flex items-center gap-1.5 uppercase tracking-wider">
                <Receipt className="w-4 h-4 text-teal-700" />
                ERA / 835 Remittance Advice & Adjudication Provenance
              </h4>
              <span className="text-[11px] font-bold text-teal-800 bg-teal-50 px-2.5 py-1 rounded-full border border-teal-200">
                {detail?.adjudication_provenance?.reconciliation_status || 'UNVERIFIED'}
              </span>
            </div>

            <p className="text-slate-600 leading-relaxed">
              Authoritative financial values originate directly from primary electronic remittance advice (ERA 835) and payer adjudication history, establishing end-to-end evidentiary lineage.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Remittance Transaction Type</span>
                <strong className="text-slate-800 font-semibold">{detail?.adjudication_provenance?.transaction_type || 'Not reported'}</strong>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Adjudication Date</span>
                <strong className="text-slate-800 font-semibold">{detail?.adjudication_provenance?.adjudication_date || 'Not reported'}</strong>
                <span className="block text-slate-500">Remittance payment date: {detail?.adjudication_provenance?.remittance_payment_date || 'Not reported'}</span>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Claim Control Number</span>
                <span className="font-mono text-slate-800 font-semibold">{detail?.adjudication_provenance?.claim_control_number || 'Not reported'}</span>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Ingestion Source System</span>
                <span className="font-mono text-slate-800 font-semibold">{detail?.adjudication_provenance?.source_system || 'Not reported'}</span>
              </div>
            </div>

            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/50 space-y-2">
              <span className="text-[11px] font-bold text-slate-700 block">Monetary Calculation Sources & Field Traceability:</span>
              <ul className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-slate-600 font-medium">
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Billed Source</span>
                  <strong>{detail?.a02_snapshot.effective_billed_source || 'Not reported'}</strong>
                </li>
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Allowed Source</span>
                  <strong>{detail?.a02_snapshot.effective_allowed_source || 'Not reported'}</strong>
                </li>
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Paid Source</span>
                  <strong>{detail?.a02_snapshot.effective_paid_source || 'Not reported'}</strong>
                </li>
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: DEDICATED A03 UNDERPAYMENT ASSESSMENT TAB (Priorities 1 & 2) */}
      {activeTab === 'a03-underpayment' && (
        <div className="space-y-4 text-xs">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="font-bold text-portal-ink uppercase tracking-wider">A03 Underpayment Assessment</h4>
              <div className="flex items-center gap-2">
                <span className={`text-[11px] font-bold px-2.5 py-1 rounded-full border ${a03Assessment
                  ? 'text-emerald-700 bg-emerald-50 border-emerald-200'
                  : 'text-amber-800 bg-amber-50 border-amber-200'
                  }`}>
                  {a03Assessment ? `${a03Assessment.assessment_status} (v${a03Assessment.assessment_version})` : 'A03 Not Run'}
                </span>
                <button
                  type="button"
                  onClick={() => void handleRunUnderpayment()}
                  disabled={runningA03 || !detail?.a02_snapshot.analysis_id || (permissions != null && !permissions.includes('underpayment:execute'))}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-portal-accent text-white hover:bg-portal-accent-hover disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                >
                  {runningA03 ? 'Running A03...' : 'Run Underpayment Detection'}
                </button>
              </div>
            </div>

            {!detail?.a02_snapshot.analysis_id && (
              <p className="text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                Run A02 Analysis first to persist a verified snapshot before running A03 Underpayment Detection.
              </p>
            )}
            {a03Error && (
              <p className="text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                {a03Error}
              </p>
            )}

            {a03Assessment ? (
              <div className="space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Potential Underpayment</span>
                    <strong className="text-sm text-slate-800">
                      {a03Assessment.total_potential_underpayment != null
                        ? formatCurrency(Number(a03Assessment.total_potential_underpayment), a03Assessment.currency || 'USD')
                        : 'Not determined'}
                    </strong>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Assessment ID</span>
                    <span className="font-mono text-[11px] text-slate-700 break-all">{a03Assessment.assessment_id}</span>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Assessed At</span>
                    <span className="font-mono text-[11px] text-slate-700">
                      {new Date(a03Assessment.assessed_at).toLocaleString()}
                    </span>
                  </div>
                </div>
                <p className="text-slate-700 leading-relaxed bg-slate-50 p-3 rounded-lg border border-slate-200">
                  {a03Assessment.summary}
                </p>
                {a03Assessment.findings && a03Assessment.findings.length > 0 && (
                  <ul className="space-y-2">
                    {a03Assessment.findings.map((f, i) => (
                      <li key={i} className="p-2.5 rounded-lg border border-slate-200 bg-white flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-800">
                          {f.finding_type || 'Finding'} {f.line_number != null ? `· Line ${f.line_number}` : ''} {f.service_code ? `(${f.service_code})` : ''}
                        </span>
                        <span className="font-mono text-slate-700">
                          {f.potential_underpayment != null ? formatCurrency(Number(f.potential_underpayment), a03Assessment.currency || 'USD') : '—'}
                        </span>
                        {f.summary && <p className="w-full text-slate-600">{f.summary}</p>}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-slate-600">
                A03 uses a saved A02 analysis and an applicable verified contractual benchmark.
                The QPA-to-paid shortfall in the claim summary is an informational comparison.
              </p>
            )}
          </div>
          {qpa != null && detail?.qpa_verification?.source_reference && (
            <div className="rounded-xl border border-indigo-200 bg-white p-4 space-y-2">
              <h4 className="font-bold text-portal-ink">QPA Source</h4>
              <p className="text-slate-600">{detail.qpa_verification.source_reference}</p>
              {detail.qpa_verification.methodology && (
                <p className="text-slate-600">{detail.qpa_verification.methodology}</p>
              )}
            </div>
          )}
        </div>
      )}

      {/* TAB 4: A05 DETERMINISTIC & VERSIONED ELIGIBILITY (Priority 5) */}
      {activeTab === 'a05-eligibility' && (
        <div className="space-y-4 text-xs">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="font-bold text-portal-ink flex items-center gap-1.5 uppercase tracking-wider">
                <ShieldCheck className="w-4 h-4 text-indigo-700" />
                Agent A05 Federal IDR Eligibility Determination
              </h4>
              <span className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold border ${a05Badge.className}`}>
                <ShieldCheck className="w-3.5 h-3.5" />
                {a05Determination ? `Preview: ${a05Determination.status ?? 'Unresolved'}` : a05Badge.label}
              </span>
            </div>

            <p className="text-slate-600 leading-relaxed">
              The saved status reflects the recorded A05 determination. A preview uses the facts entered below and is not saved.
            </p>

            {/* Explicit A05 Evaluation Inputs */}
            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-2.5">
              <span className="text-[11px] font-bold text-slate-700 block">Preview Federal IDR eligibility</span>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <label className="block">
                  <span className="text-[10px] font-bold text-slate-500 uppercase block mb-1">Coverage Type</span>
                  <select
                    value={a05Coverage}
                    onChange={(e) => setA05Coverage(e.target.value)}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="UNKNOWN">Unknown / Not Reported</option>
                    <option value="COMMERCIAL_FULLY_INSURED">Commercial Fully Insured</option>
                    <option value="COMMERCIAL_SELF_INSURED">Commercial Self-Insured</option>
                    <option value="FEDERAL_EMPLOYEE">Federal Employee (FEHB)</option>
                    <option value="MEDICARE">Medicare</option>
                    <option value="MEDICAID">Medicaid</option>
                    <option value="TRICARE_VA">TRICARE / VA</option>
                    <option value="WORKERS_COMP">Workers Comp</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[10px] font-bold text-slate-500 uppercase block mb-1">Network Status</span>
                  <select
                    value={a05Network}
                    onChange={(e) => setA05Network(e.target.value)}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="UNKNOWN">Unknown / Not Reported</option>
                    <option value="OUT_OF_NETWORK">Out-of-Network</option>
                    <option value="IN_NETWORK">In-Network</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[10px] font-bold text-slate-500 uppercase block mb-1">Place of Service (POS)</span>
                  <select
                    value={a05Pos}
                    onChange={(e) => setA05Pos(e.target.value)}
                    className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="UNKNOWN">Unknown / Not Reported</option>
                    <option value="23">23 — Emergency Room</option>
                    <option value="22">22 — Outpatient Hospital</option>
                    <option value="21">21 — Inpatient Hospital</option>
                    <option value="24">24 — Ambulatory Surgical Center</option>
                    <option value="11">11 — Office</option>
                  </select>
                </label>
              </div>
              <div className="flex items-center justify-end">
                <button
                  type="button"
                  onClick={() => void handleRunA05()}
                  disabled={runningA05}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-portal-accent text-white hover:bg-portal-accent-hover disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
                >
                  {runningA05 ? 'Evaluating...' : 'Preview eligibility'}
                </button>
              </div>
            </div>

            {a05Error && (
              <p className="text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                {a05Error}
              </p>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Determination Record ID (UUID)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a05_eligibility.eligibility_id || 'No saved determination'}</span>
                  {detail?.a05_eligibility.eligibility_id && (
                    <button
                      type="button"
                      onClick={() => copyText(detail.a05_eligibility.eligibility_id || '', setCopiedDetId)}
                      className="p-1 hover:bg-slate-100 rounded text-slate-500"
                      title="Copy Determination ID"
                    >
                      <Copy className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                {copiedDetId && <span className="text-[10px] text-emerald-600 font-bold">Copied ID to clipboard!</span>}
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Statutory Ruleset & Regime</span>
                <div className="bg-white p-1.5 rounded border border-slate-200 flex items-center justify-between font-bold text-slate-700">
                  <span className="font-mono">{a05Determination?.rule_version || a05Determination?.ruleset_version || detail?.a05_eligibility.ruleset_version || 'Not reported'}</span>
                  <span className="text-indigo-700 font-semibold">{a05Determination?.statutory_regime || detail?.a05_eligibility.statutory_regime || 'Not determined'}</span>
                </div>
              </div>
            </div>

            {/* Statutory Evaluation Criteria Grid */}
            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/50 space-y-2">
              <span className="text-[11px] font-bold text-slate-700 block">Statutory Eligibility Criteria & Evaluated Facts:</span>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Service Category</span>
                  <strong>{a05Determination?.service_type || detail?.a05_eligibility.service_category || 'Not reported'}</strong>
                </div>
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Coverage Type</span>
                  <strong>{a05Determination?.coverage_type || detail?.a05_eligibility.coverage_type || 'Not reported'}</strong>
                </div>
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">IDR Eligible</span>
                  <strong>
                    {(a05Determination?.status ?? detail?.a05_eligibility.eligibility_status ?? 'PENDING').replaceAll('_', ' ')}
                  </strong>
                </div>
              </div>
            </div>

            {/* Determination Rationale */}
            <div className="p-3.5 rounded-lg border border-slate-200 bg-slate-50/60 space-y-1.5">
              <span className="font-bold text-slate-800 text-[11px] block">Statutory Determination Rationale:</span>
              <p className="text-slate-700 leading-relaxed">
                {a05Determination?.determination_reason ||
                  a05Determination?.eligibility_rationale?.join(' ') ||
                  a05Determination?.reason ||
                  detail?.a05_eligibility.determination_reason ||
                  'Awaiting eligibility assessment under 45 CFR § 149.'}
              </p>
              {(a05Determination?.unresolved_facts ?? detail?.a05_eligibility.unresolved_facts ?? []).map((fact, index) => (
                <p key={index} className="text-slate-700">Unresolved: {fact}</p>
              ))}
              <div className="pt-2 border-t border-slate-200/80 flex items-center gap-1.5 text-[11px] text-slate-500 font-medium">
                <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                <span>{a05Determination ? 'Preview based on entered facts.' : 'Recorded assessment when available.'}</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: CARC / RARC Denial Codes (A04) */}
      {activeTab === 'carc-rarc' && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-700 flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4 text-amber-600" />
                A04 CARC & RARC Denial Code Assessment
              </h4>
              <div className="flex items-center gap-2">
                <span className="text-[11px] font-bold text-slate-700 bg-slate-100 px-2 py-0.5 rounded border border-slate-200">
                  {a04Assessment ? `A04 ${a04Assessment.execution_status || 'COMPLETED'}` : (detail?.adjustments?.length ? `${detail.adjustments.length} Code(s)` : 'A04 Not Run')}
                </span>
                <button
                  type="button"
                  onClick={() => void handleRunA04()}
                  disabled={runningA04}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-portal-accent text-white hover:bg-portal-accent-hover disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
                >
                  {runningA04 ? 'Running A04...' : 'Run CARC/RARC Assessment'}
                </button>
              </div>
            </div>

            {a04Error && (
              <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                {a04Error}
              </p>
            )}

            {a04Assessment && (() => {
              const a04Status = a04Assessment.assessment_status || a04Assessment.result?.assessment_status || a04Assessment.execution_status || a04Assessment.result?.execution_status || 'COMPLETED';
              const a04Rebuttal = a04Assessment.clinical_rebuttal || a04Assessment.result?.clinical_rebuttal;
              const a04Category = a04Assessment.denial_category || a04Assessment.overall_denial_category || a04Assessment.result?.overall_denial_category;
              const a04Missing = a04Assessment.missing_evidence || a04Assessment.result?.missing_evidence || [];
              const a04Limits = a04Assessment.limitations || a04Assessment.result?.limitations || [];
              const a04Refs = a04Assessment.evidence_references || a04Assessment.result?.evidence_references || [];
              const isWarning = ['INSUFFICIENT_EVIDENCE', 'LIMITED_INTERPRETATION', 'NEEDS_REVIEW', 'STALE_UNSUPPORTED'].includes(a04Status);
              return (
                <div className={`p-3 rounded-lg border space-y-2 text-xs ${isWarning ? 'border-amber-200 bg-amber-50/70' : 'border-emerald-200 bg-emerald-50/60'
                  }`}>
                  <div className="flex flex-wrap items-center justify-between gap-2 font-bold text-slate-900">
                    <span>
                      Status: <span className="font-mono">{a04Status}</span> · ID: <span className="font-mono">{a04Assessment.assessment_id}</span>
                    </span>
                    <span>{a04Assessment.executed_at || a04Assessment.created_at ? new Date(a04Assessment.executed_at || a04Assessment.created_at || '').toLocaleString() : ''}</span>
                  </div>
                  {a04Category && (
                    <p className="text-slate-700">Denial Category: <strong>{a04Category}</strong></p>
                  )}
                  {a04Rebuttal && <p className="text-slate-700 whitespace-pre-line">{a04Rebuttal}</p>}
                  {a04Missing.length > 0 && (
                    <p className="text-amber-900"><strong>Missing Evidence:</strong> {a04Missing.join(', ')}</p>
                  )}
                  {a04Limits.length > 0 && (
                    <p className="text-amber-900"><strong>Limitations:</strong> {a04Limits.join(' ')}</p>
                  )}
                  {a04Refs.length > 0 && (
                    <p className="text-slate-600 font-mono text-[11px]">
                      Evidence Refs: {a04Refs.map((r) => `${r.source_type}:${r.source_id}`).join(', ')}
                    </p>
                  )}
                </div>
              );
            })()}

            {detail?.adjustments && detail.adjustments.length > 0 ? (
              <div className="space-y-3">
                {detail.adjustments.map((adj, idx) => {
                  const fullCode = `${adj.group_code}-${adj.reason_code}`;
                  return (
                    <div key={`${fullCode}-${idx}`} className="p-3.5 rounded-xl border border-slate-200 bg-slate-50/50 space-y-2 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-portal-ink font-mono text-sm">{fullCode}</span>
                        <span className="text-slate-600 font-semibold">{formatCurrency(adj.adjustment_amount, adj.currency ?? claim.currency)}</span>
                      </div>
                      <p>{adj.service_line_adjudication_id
                        ? `Remittance line ${adj.service_line_adjudication_id}${adj.procedure_code ? ` ? ${adj.procedure_code}` : ''}`
                        : 'Claim-level adjustment'}</p>
                      <p>Remark codes: {adj.rarcs?.length ? adj.rarcs.join(', ') : 'Not reported'}</p>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="text-xs text-slate-600">
                No CARC or RARC denial/adjustment codes are reported for this claim yet.
              </p>
            )}
          </div>
        </div>
      )}

      {/* TAB 6: A10 EVIDENCE READINESS */}
      {activeTab === 'a10-readiness' && (
        <div className="space-y-4 text-xs">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="font-bold text-portal-ink uppercase tracking-wider">A10 Evidence Readiness Assessment</h4>
              <div className="flex items-center gap-2">
                <select
                  value={a10Stage}
                  onChange={(e) => setA10Stage(e.target.value as typeof a10Stage)}
                  className="rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                >
                  <option value="INITIATION">IDR Initiation</option>
                  <option value="ENTITY_SELECTION">Entity Selection</option>
                  <option value="OFFER_SUBMISSION">Offer Submission</option>
                </select>
                <button
                  type="button"
                  onClick={() => void handleRunA10()}
                  disabled={runningA10}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-portal-accent text-white hover:bg-portal-accent-hover disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
                >
                  {runningA10 ? 'Evaluating...' : 'Run A10 Readiness'}
                </button>
              </div>
            </div>

            {a10Error && (
              <p className="text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">{a10Error}</p>
            )}

            {a10Readiness ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Readiness Status</span>
                    <strong className="text-slate-800">{a10Readiness.readiness_status}</strong>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Satisfied</span>
                    <strong className="text-slate-800">{a10Readiness.satisfied_requirements} / {a10Readiness.total_requirements}</strong>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Missing / Incomplete</span>
                    <strong className="text-slate-800">{a10Readiness.missing_requirements} / {a10Readiness.incomplete_requirements}</strong>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/70">
                    <span className="text-[10px] font-bold text-slate-400 uppercase block">Checklist Version</span>
                    <span className="font-mono text-[11px] text-slate-700">{a10Readiness.checklist_version}</span>
                  </div>
                </div>
                {a10Readiness.limitations.length > 0 && (
                  <p className="text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                    {a10Readiness.limitations.join(' ')}
                  </p>
                )}
                {a10Readiness.findings.length > 0 && (
                  <ul className="space-y-2">
                    {a10Readiness.findings.map((f, idx) => (
                      <li key={`${f.requirement_code}-${idx}`} className="p-2.5 rounded-lg border border-slate-200 bg-slate-50/40 space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-slate-800">{f.requirement_code} · {f.category}</span>
                          <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-slate-100 text-slate-700">{f.status}</span>
                        </div>
                        {(f.explanation || f.description) && (
                          <p className="text-slate-600">{f.explanation || f.description}</p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-slate-600">
                Run A10 Evidence Readiness to audit claim-linked evidence against the federal IDR checklist for the selected stage.
              </p>
            )}
          </div>
        </div>
      )}

      {/* TAB 7: Documents & Evidence (A08 Intake & A09 Intelligence) */}
      {activeTab === 'documents' && (
        <DocumentsEvidenceStudio
          claimId={claim.source_id}
          disputeId={claim.dispute_id}
          organizationId={organizationId}
          onDocumentChange={() => {
            setDetailRevision((v) => v + 1);
          }}
        />
      )}
    </div>
  );
}
