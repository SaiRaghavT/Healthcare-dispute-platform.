import { useEffect, useState } from 'react';
import {
  Building2,
  DollarSign,
  FileCheck2,
  AlertTriangle,
  Clock,
  Layers,
  ArrowRight,
  RefreshCw,
  Search,
  CheckCircle2,
  AlertCircle,
  FileText,
  Activity,
  ArrowUpRight,
} from 'lucide-react';
import type { NavTab } from '../../components/layout/AppShell';
import { request } from '../../services/api';

const base = '/api/v1/provider-preidr';

interface ClaimInventory {
  total: number;
  staged: number;
  canonical: number;
  staged_billed: { currency: string | null; amount: string }[];
  staged_status_counts: Record<string, number>;
  monthly_intake: { month: string; count: number }[];
  payers: { id: string | null; name: string | null; count: number }[];
}

export interface HospitalMetrics {
  currency: string | null;
  comparable_claims: number;
  missing_comparison_claims: number;
  total_claims: number;
  total_billed: number | null;
  total_allowed: number | null;
  total_paid: number | null;
  total_allowed_shortfall: number | null;
  deadline_risk_count: number | null;
  deadline_coverage?: { assessed_count: number; stale_count: number; unavailable_count: number } | null;
  missing_evidence_count: number;
  ready_for_review_count: number;
}

export interface HospitalClaim {
  currency: string | null;
  dispute_claim_id: string;
  claim_number: string;
  dispute_id: string | null;
  dispute_reference: string;
  payer_name: string;
  service_date: string | null;
  cpt_code: string | null;
  place_of_service: string | null;
  billed_amount: number | null;
  allowed_amount: number | null;
  paid_amount: number | null;
  allowed_shortfall: number | null;
  status: string;
  eligibility_status?: string | null;
}

export interface PayerDistribution {
  currency: string | null;
  payer_name: string;
  claim_count: number;
  total_allowed_shortfall: number | null;
}

export interface OrganizationInfo {
  organization_id: string;
  organization_name: string;
  organization_type: string;
  tax_id: string | null;
  npi: string | null;
  contact_email: string | null;
  address: Record<string, unknown> | null;
}

export interface HospitalDashboardData {
  claim_inventory?: ClaimInventory;
  organization: OrganizationInfo;
  metrics: HospitalMetrics;
  status_counts: Record<string, number>;
  payer_breakdown: PayerDistribution[];
  claims: HospitalClaim[];
  available_organizations: { organization_id: string; organization_name: string }[];
}

function formatCurrency(amount: number | null, currency: string | null): string {
  if (amount == null || !currency || !/^[A-Z]{3}$/.test(currency)) return 'Unavailable';
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    maximumFractionDigits: 0,
  }).format(amount);
}

function formatCurrencyExact(amount: number | null, currency: string | null): string {
  if (amount == null || !currency || !/^[A-Z]{3}$/.test(currency)) return 'Unavailable';
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(amount);
}

function getEligibilityLabel(status: string | null | undefined): string {
  switch (status) {
    case 'ELIGIBLE':
      return 'Eligible';
    case 'INELIGIBLE':
      return 'Ineligible';
    case 'PENDING':
      return 'Pending assessment';
    case 'UNRESOLVED':
      return 'Unresolved';
    case 'INSUFFICIENT_DATA':
      return 'Insufficient data';
    default:
      return 'Assessment unavailable';
  }
}

function getStatusBadge(status: string) {
  const normalized = status.toLowerCase();
  switch (normalized) {
    case 'ready_for_review':
      return {
        label: 'Ready for Review',
        className: 'bg-emerald-50 text-emerald-700 border-emerald-200',
        dot: 'bg-emerald-500',
      };
    case 'deadline_risk':
      return {
        label: 'Deadline review flagged',
        className: 'bg-rose-50 text-rose-700 border-rose-200',
        dot: 'bg-rose-500',
      };
    case 'underpaid_candidate':
      return {
        label: 'Underpaid Candidate',
        className: 'bg-blue-50 text-blue-700 border-blue-200',
        dot: 'bg-blue-500',
      };
    case 'missing_evidence':
      return {
        label: 'Missing Evidence',
        className: 'bg-amber-50 text-amber-700 border-amber-200',
        dot: 'bg-amber-500',
      };
    case 'pathway_review':
      return {
        label: 'Pathway Review',
        className: 'bg-purple-50 text-purple-700 border-purple-200',
        dot: 'bg-purple-500',
      };
    case 'duplicate_candidate':
      return {
        label: 'Duplicate Review',
        className: 'bg-slate-100 text-slate-700 border-slate-300',
        dot: 'bg-slate-400',
      };
    default:
      return {
        label: status.replaceAll('_', ' '),
        className: 'bg-slate-50 text-slate-700 border-slate-200',
        dot: 'bg-slate-400',
      };
  }
}

function getPosDescription(pos: string | null) {
  if (pos === '22') return 'POS 22 (Outpatient)';
  if (pos === '23') return 'POS 23 (Emergency)';
  if (pos === '11') return 'POS 11 (Office)';
  return pos ? `POS ${pos}` : 'Unspecified';
}

function getCptDescription(cpt: string | null) {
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

function ClaimCountChart({ title, rows }: { title: string; rows: { id: string; label: string; count: number }[] }) {
  const max = Math.max(1, ...rows.map(row => row.count));
  return <section aria-label={title} className="rounded-2xl bg-white border border-slate-200 p-4">
    <h3 className="font-semibold text-portal-ink mb-3">{title}</h3>
    {rows.length === 0 ? <p className="text-sm text-slate-500">No data available.</p> :
      <ul className="space-y-2">{rows.map(row => <li key={row.id}>
        <div className="flex justify-between gap-2 text-xs"><span>{row.label}</span><strong>{row.count}</strong></div>
        <div aria-hidden="true" className="h-1.5 rounded-full bg-slate-100">
          <div className="h-full rounded-full bg-portal-accent" style={{ width: `${row.count / max * 100}%` }} />
        </div>
      </li>)}</ul>}
  </section>;
}

export function DashboardView({ onNavigate, selectedHospitalId }: {
  onNavigate: (tab: NavTab, claimId?: string) => void;
  selectedHospitalId: string;
}) {
  const [data, setData] = useState<HospitalDashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchFilter, setSearchFilter] = useState('');
  const [selectedStatusFilter, setSelectedStatusFilter] = useState<string>('ALL');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);

    request<HospitalDashboardData>(
      `${base}/organizations/${encodeURIComponent(selectedHospitalId)}/dashboard-summary`,
      { signal: controller.signal, cache: 'no-store' }
    )
      .then((payload) => {
        if (!controller.signal.aborted) {
          setData(payload);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Failed to load hospital dashboard.');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    return () => controller.abort();
  }, [selectedHospitalId, revision]);

  const currentData = !loading && !error && data?.organization.organization_id === selectedHospitalId
    ? data
    : null;
  const { metrics, payer_breakdown, claims, claim_inventory: inventory } = currentData ?? {};
  const organization = data?.organization.organization_id === selectedHospitalId ? data.organization : undefined;
  const linkedClaimCount = new Set(claims?.map(claim => claim.dispute_claim_id)).size;
  const disputes = new Map<string, string>();
  for (const claim of claims ?? []) {
    if (claim.dispute_id) disputes.set(claim.dispute_id, claim.status);
  }
  const disputeStatusCounts = new Map<string, number>();
  for (const status of disputes.values()) {
    disputeStatusCounts.set(status, (disputeStatusCounts.get(status) ?? 0) + 1);
  }
  const activeStatusFilter = disputeStatusCounts.has(selectedStatusFilter) ? selectedStatusFilter : 'ALL';
  const eligibleClaimCount = new Set(
    claims?.filter((claim) => claim.eligibility_status === 'ELIGIBLE')
      .map((claim) => claim.dispute_claim_id),
  ).size;

  // Filter claims
  const filteredClaims = (claims ?? []).filter((claim) => {
    const matchesSearch =
      searchFilter === '' ||
      claim.claim_number.toLowerCase().includes(searchFilter.toLowerCase()) ||
      claim.payer_name.toLowerCase().includes(searchFilter.toLowerCase()) ||
      (claim.cpt_code && claim.cpt_code.includes(searchFilter)) ||
      claim.dispute_reference.toLowerCase().includes(searchFilter.toLowerCase());

    const matchesStatus =
      activeStatusFilter === 'ALL' ||
      claim.status === activeStatusFilter;

    return matchesSearch && matchesStatus;
  });
  const filteredClaimCount = new Set(filteredClaims.map(claim => claim.dispute_claim_id)).size;

  return (
    <div className="mx-auto max-w-7xl space-y-6 text-slate-900 pb-12">
      {/* ============================================================== */}
      {/* 1. TOP HOSPITAL IDENTITY & SELECTOR BANNER                     */}
      {/* ============================================================== */}
      <header className="rounded-2xl bg-white border border-slate-200/90 p-5 sm:p-6 shadow-xs">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="w-12 h-12 rounded-xl bg-portal-accent text-white flex items-center justify-center shadow-xs flex-shrink-0 mt-0.5">
              <Building2 className="w-6 h-6 text-blue-200" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl sm:text-2xl font-extrabold text-portal-ink tracking-tight">
                  {organization?.organization_name ?? 'Provider organization'}
                </h1>
                <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-50 text-blue-700 border border-blue-200">
                  {organization?.organization_type || 'PROVIDER'} Facility Node
                </span>
                <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200 flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                  Live Dispute Database Connected
                </span>
              </div>
              <p className="mt-1 text-xs sm:text-sm text-slate-500 font-medium">
                Facility NPI: <span className="font-semibold text-slate-700">{organization?.npi ?? 'Not reported'}</span> • System ID:{' '}
                <span className="font-mono text-slate-600 text-xs">
                  {selectedHospitalId}
                </span>
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => setRevision((v) => v + 1)}
              disabled={loading}
              className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 px-3.5 py-2 text-xs sm:text-sm font-semibold text-slate-700 transition-colors shadow-2xs disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 text-slate-500 ${loading ? 'animate-spin' : ''}`} />
              Refresh Metrics
            </button>
          </div>
        </div>
      </header>

      {/* Error alert if any */}
      {error && (
        <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
          <AlertCircle className="w-5 h-5 text-rose-600 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* ============================================================== */}
      {/* 2. EXECUTIVE KPI CARDS: 6 CRITICAL FINANCIAL & OPERATIONAL METRICS */}
      {/* ============================================================== */}
      <section aria-labelledby="kpi-heading" className="space-y-3">
        <h2 id="kpi-heading" className="text-xs font-bold uppercase tracking-wider text-slate-500">
          Hospital Performance & Opportunity Metrics
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5 mb-4" aria-label="Claim inventory totals">
          {[
            ['Total Claims', inventory?.total],
            ['Received / Staged Claims', inventory?.staged],
            ['Canonical Claims Linked to Disputes', inventory?.canonical],
            ['Staged Billed Amount', inventory?.staged_billed.map(({ amount, currency }) =>
              currency ? new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(Number(amount)) : `${amount} (currency not reported)`
            ).join(' · ') || undefined],
          ].map(([label, value]) => (
            <div key={label} className="rounded-2xl border border-slate-200 bg-white p-4">
              <h3 className="text-xs font-bold text-slate-500 uppercase">{label}</h3>
              <p className="text-xl font-black text-portal-ink">{value ?? (loading ? 'Loading…' : 'Unavailable')}</p>
            </div>
          ))}
        </div>
        {inventory && <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5 mb-4">
          <ClaimCountChart title="Claims by source" rows={[
            { id: 'staged', label: 'Staged intake', count: inventory.staged },
            { id: 'canonical', label: 'Canonical · linked to disputes', count: inventory.canonical },
          ]} />
          <ClaimCountChart title="Staged claim processing status" rows={Object.entries(inventory.staged_status_counts)
            .map(([status, count]) => ({ id: status, label: status.replaceAll('_', ' '), count }))} />
          <ClaimCountChart title="Claims by payer" rows={inventory.payers.map(({ id, name, count }) =>
            ({ id: id ?? 'unknown', label: name ?? 'Payer not reported', count })).sort((a, b) => b.count - a.count)} />
          <ClaimCountChart title="Monthly claim intake (UTC)" rows={inventory.monthly_intake
            .map(({ month, count }) => ({ id: month, label: month, count }))} />
        </div>}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3.5" aria-label="Dispute-linked claim metrics">
          {/* Card 1: Total Underpayment Variance */}
          <div className="rounded-2xl border border-blue-200/70 bg-gradient-to-br from-white to-blue-50/40 p-4 shadow-xs relative overflow-hidden">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-500 uppercase tracking-tight">Allowed-to-Paid Difference</span>
              <div className="w-8 h-8 rounded-lg bg-blue-100 text-portal-accent flex items-center justify-center">
                <DollarSign className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-portal-ink tracking-tight">
                {metrics ? formatCurrency(metrics.total_allowed_shortfall, metrics.currency) : '...'}
              </div>
              <p className="mt-1 text-[11px] font-semibold text-emerald-700 flex items-center gap-1">
                <ArrowUpRight className="w-3.5 h-3.5" />
                {metrics
                  ? `${metrics.comparable_claims} comparable · ${metrics.missing_comparison_claims} missing amounts`
                  : 'Across claims linked to disputes'}
              </p>
            </div>
          </div>

          {/* Card 2: Claims Linked to Disputes */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-500 uppercase tracking-tight">Claims Linked to Disputes</span>
              <div className="w-8 h-8 rounded-lg bg-slate-100 text-slate-700 flex items-center justify-center">
                <FileCheck2 className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-portal-ink tracking-tight">
                {claims ? linkedClaimCount : '—'}
              </div>
              <p className="mt-1 text-[11px] font-medium text-slate-500 truncate">
                {claims ? `${disputes.size} distinct dispute ${disputes.size === 1 ? 'case' : 'cases'}` : loading ? 'Loading' : 'Counts unavailable'}
              </p>
            </div>
          </div>

          {/* Card 3: Payer Remittance Paid */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-500 uppercase tracking-tight">Payer Remitted</span>
              <div className="w-8 h-8 rounded-lg bg-emerald-100 text-emerald-700 flex items-center justify-center">
                <Activity className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-portal-ink tracking-tight">
                {metrics ? formatCurrency(metrics.total_paid, metrics.currency) : '...'}
              </div>
              <p className="mt-1 text-[11px] font-medium text-slate-500">
                Allowed: {metrics ? formatCurrency(metrics.total_allowed, metrics.currency) : 'Unavailable'}
              </p>
            </div>
          </div>

          {/* Card 4: IDR Eligible Cases */}
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-500 uppercase tracking-tight">Federal IDR Eligible</span>
              <div className="w-8 h-8 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center">
                <Layers className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-portal-ink tracking-tight">
                {claims ? `${eligibleClaimCount} ${eligibleClaimCount === 1 ? 'claim' : 'claims'}` : '—'}
              </div>
              <p className="mt-1 text-[11px] font-semibold text-indigo-700">
                {claims ? 'Recorded eligibility determinations' : loading ? 'Loading eligibility' : 'Eligibility unavailable'}
              </p>
            </div>
          </div>

          {/* Card 5: Upcoming Deadlines Risk */}
          <div className="rounded-2xl border border-rose-200/80 bg-rose-50/30 p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-rose-800 uppercase tracking-tight">Deadline Risk</span>
              <div className="w-8 h-8 rounded-lg bg-rose-100 text-rose-700 flex items-center justify-center">
                <Clock className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-rose-700 tracking-tight">
                {metrics?.deadline_risk_count == null ? 'Unavailable' : `${metrics.deadline_risk_count} critical`}
              </div>
              <p className="mt-1 text-[11px] font-semibold text-rose-600">
                {metrics?.deadline_coverage
                  ? `${metrics.deadline_coverage.assessed_count} assessed · ${metrics.deadline_coverage.stale_count} stale · ${metrics.deadline_coverage.unavailable_count} unavailable`
                  : 'Assessment coverage unavailable'}
              </p>
            </div>
          </div>

          {/* Card 6: Missing Evidence Gaps */}
          <div className="rounded-2xl border border-amber-200/80 bg-amber-50/30 p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-amber-800 uppercase tracking-tight">Evidence Gaps</span>
              <div className="w-8 h-8 rounded-lg bg-amber-100 text-amber-700 flex items-center justify-center">
                <AlertTriangle className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2.5">
              <div className="text-2xl font-black text-amber-700 tracking-tight">
                {metrics ? `${metrics.missing_evidence_count} Claims` : '...'}
              </div>
              <p className="mt-1 text-[11px] font-semibold text-amber-700">
                Needs Supporting Records
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* ============================================================== */}
      {/* 3. PIPELINE BREAKDOWN & PAYER EXPOSURE DUAL PANELS             */}
      {/* ============================================================== */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left: Dispute Pipeline Status Breakdown */}
        <section className="lg:col-span-1 rounded-2xl bg-white border border-slate-200/90 p-5 shadow-xs flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-bold text-portal-ink text-sm sm:text-base">Dispute Pipeline Lifecycle</h3>
              <span className="text-xs font-bold text-slate-500">
                {claims ? `${disputes.size} distinct dispute ${disputes.size === 1 ? 'case' : 'cases'}` : 'Count unavailable'}
              </span>
            </div>

            <div className="space-y-2.5">
              {Array.from(disputeStatusCounts, ([statusKey, count]) => {
                  const badge = getStatusBadge(statusKey);
                  const pct = Math.round((count / disputes.size) * 100);
                  return (
                    <div
                      key={statusKey}
                      onClick={() => setSelectedStatusFilter(selectedStatusFilter === statusKey ? 'ALL' : statusKey)}
                      className={`cursor-pointer rounded-xl border p-3 transition-all ${
                        selectedStatusFilter === statusKey
                          ? 'border-portal-accent bg-blue-50/40 ring-1 ring-portal-accent/20'
                          : 'border-slate-100 bg-slate-50/60 hover:bg-slate-100/70'
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs font-semibold text-slate-700">
                        <span className="flex items-center gap-2">
                          <span className={`w-2 h-2 rounded-full ${badge.dot}`} />
                          {badge.label}
                        </span>
                        <span className="font-bold tabular-nums">
                          {count} ({pct}%)
                        </span>
                      </div>
                      <div className="mt-2 w-full bg-slate-200/70 rounded-full h-1.5 overflow-hidden">
                        <div
                          className={`h-full rounded-full ${badge.dot}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
            </div>
          </div>

          <div className="mt-5 pt-4 border-t border-slate-100">
            <button
              type="button"
              onClick={() => onNavigate('eligibility-batching')}
              className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-portal-accent hover:bg-portal-accent-hover text-white py-2.5 px-4 text-xs font-bold transition-colors shadow-xs"
            >
              <span>Batch Eligible Claims in A07</span>
              <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </section>

        {/* Right: Payer Exposure & Underpayment Distribution */}
        <section className="lg:col-span-2 rounded-2xl bg-white border border-slate-200/90 p-5 shadow-xs flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between mb-4">
              <div>
                <h3 className="font-bold text-portal-ink text-sm sm:text-base">Payer Exposure Breakdown</h3>
                <p className="text-xs text-slate-500">Allowed-to-paid differences on dispute-linked claims</p>
              </div>
              <span className="text-xs font-bold text-blue-700 bg-blue-50 px-2.5 py-1 rounded-full border border-blue-100">
                {payer_breakdown ? `${payer_breakdown.length} payers` : 'Payer count unavailable'}
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs whitespace-nowrap">
                <thead className="bg-slate-50/90 text-slate-600 font-bold border-b border-slate-100">
                  <tr>
                    <th className="py-2.5 px-3">Commercial Payer</th>
                    <th className="py-2.5 px-3 text-center">Claims</th>
                    <th className="py-2.5 px-3 text-right">Allowed-to-Paid Difference</th>
                    <th className="py-2.5 px-3 text-right">% of Variance</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {payer_breakdown &&
                    payer_breakdown.slice(0, 6).map((payer) => {
                      const totalDifference = metrics?.total_allowed_shortfall;
                      const share = totalDifference && payer.total_allowed_shortfall != null ? Math.round(payer.total_allowed_shortfall / totalDifference * 100) : null;
                      return (
                        <tr key={`${payer.payer_name}-${payer.currency}`} className="hover:bg-slate-50/80 transition-colors">
                          <td className="py-2.5 px-3 font-semibold text-slate-800">
                            {payer.payer_name}
                          </td>
                          <td className="py-2.5 px-3 text-center font-bold text-slate-600">
                            {payer.claim_count}
                          </td>
                          <td className="py-2.5 px-3 text-right font-bold text-portal-ink tabular-nums">
                            {formatCurrencyExact(payer.total_allowed_shortfall, payer.currency)}
                          </td>
                          <td className="py-2.5 px-3 text-right">
                            <span className="inline-block px-2 py-0.5 rounded-full font-bold text-[10px] bg-slate-100 text-slate-700">
                              {share === null ? '—' : `${share}%`}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="mt-5 pt-4 border-t border-slate-100 flex flex-wrap items-center justify-between gap-3">
            <button
              type="button"
              onClick={() => onNavigate('claims')}
              className="inline-flex items-center gap-1.5 text-xs font-bold text-portal-accent hover:text-portal-accent-hover"
            >
              <span>Inspect all claims in workspace</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </section>
      </div>

      {/* ============================================================== */}
      {/* 4. HOSPITAL CLAIMS INVENTORY (INTERACTIVE TABLE)                */}
      {/* ============================================================== */}
      <section aria-labelledby="inventory-heading" className="rounded-2xl bg-white border border-slate-200/90 shadow-xs overflow-hidden">
        <header className="p-4 sm:p-5 border-b border-slate-200/80 flex flex-col md:flex-row md:items-center justify-between gap-3 bg-slate-50/40">
          <div>
            <h2 id="inventory-heading" className="font-bold text-portal-ink text-sm sm:text-base">
              {organization ? `${organization.organization_name} · Claims Linked to Disputes` : 'Claims Linked to Disputes'}
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Claims with multiple service lines may appear in multiple rows.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {/* Search Input */}
            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchFilter}
                onChange={(e) => setSearchFilter(e.target.value)}
                placeholder="Filter claim, CPT, payer..."
                className="pl-8 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-portal-accent w-48 sm:w-60"
              />
            </div>

            {/* Status Filter */}
            <select
              value={activeStatusFilter}
              onChange={(e) => setSelectedStatusFilter(e.target.value)}
              className="text-xs bg-white border border-slate-200 rounded-lg px-2.5 py-1.5 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-portal-accent"
            >
              <option value="ALL">All Dispute Statuses</option>
              {Array.from(disputeStatusCounts.keys(), status => (
                <option key={status} value={status}>{getStatusBadge(status).label}</option>
              ))}
            </select>
          </div>
        </header>

        {loading && (
          <div className="p-8 text-center text-sm text-slate-500">
            <RefreshCw className="w-6 h-6 text-slate-400 animate-spin mx-auto mb-2" />
            Loading hospital claims from active database...
          </div>
        )}

        {!loading && (!claims || filteredClaims.length === 0) && (
          <div className="p-8 text-center text-sm text-slate-500">
            {!claims ? 'Linked claims unavailable.' : linkedClaimCount === 0 ? 'No claims linked to disputes.' : 'No linked claims match your filters.'}
          </div>
        )}

        {!loading && filteredClaims.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full whitespace-nowrap text-left text-xs">
              <thead className="bg-slate-50 text-slate-600 font-bold border-b border-slate-200/80">
                <tr>
                  <th className="py-3 px-4">Claim Reference</th>
                  <th className="py-3 px-4">Payer</th>
                  <th className="py-3 px-4">Procedure & Setting</th>
                  <th className="py-3 px-4">Service Date</th>
                  <th className="py-3 px-4 text-right">Billed</th>
                  <th className="py-3 px-4 text-right">Payer Paid</th>
                  <th className="py-3 px-4 text-right">Allowed-to-Paid Difference</th>
                  <th className="py-3 px-4 text-center">Status</th>
                  <th className="py-3 px-4 text-center">Federal IDR Eligibility</th>
                  <th className="py-3 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredClaims.map((claim) => {
                  const badge = getStatusBadge(claim.status);
                  return (
                    <tr
                      key={claim.dispute_claim_id}
                      className="hover:bg-blue-50/25 transition-colors group"
                    >
                      {/* Claim Number */}
                      <td className="py-3 px-4 font-bold text-portal-ink">
                        <div className="flex items-center gap-1.5">
                          <FileText className="w-3.5 h-3.5 text-slate-400 group-hover:text-portal-accent" />
                          <span>{claim.claim_number}</span>
                        </div>
                        <span className="block text-[10px] font-normal text-slate-400 mt-0.5">
                          {claim.dispute_reference}
                        </span>
                      </td>

                      {/* Payer */}
                      <td className="py-3 px-4 font-medium text-slate-700">
                        {claim.payer_name}
                      </td>

                      {/* Procedure & POS */}
                      <td className="py-3 px-4">
                        <span className="font-semibold text-slate-800 block">
                          {getCptDescription(claim.cpt_code)}
                        </span>
                        <span className="text-[10px] text-slate-500 font-medium">
                          {getPosDescription(claim.place_of_service)}
                        </span>
                      </td>

                      {/* Service Date */}
                      <td className="py-3 px-4 text-slate-600 font-medium">
                        {claim.service_date || 'N/A'}
                      </td>

                      {/* Billed */}
                      <td className="py-3 px-4 text-right text-slate-600 tabular-nums">
                        {formatCurrencyExact(claim.billed_amount, claim.currency)}
                      </td>

                      {/* Paid */}
                      <td className="py-3 px-4 text-right text-emerald-700 font-semibold tabular-nums">
                        {formatCurrencyExact(claim.paid_amount, claim.currency)}
                      </td>

                      {/* Underpayment */}
                      <td className="py-3 px-4 text-right font-bold text-portal-ink tabular-nums">
                        {formatCurrencyExact(claim.allowed_shortfall, claim.currency)}
                      </td>

                      {/* Status Badge */}
                      <td className="py-3 px-4 text-center">
                        <span
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border ${badge.className}`}
                        >
                          <span className={`w-1.5 h-1.5 rounded-full ${badge.dot}`} />
                          {badge.label}
                        </span>
                      </td>

                      {/* Federal IDR Eligibility */}
                      <td className="py-3 px-4 text-center">
                        {claim.eligibility_status === 'ELIGIBLE' ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">
                            <CheckCircle2 className="w-3 h-3 text-indigo-600" />
                            Eligible
                          </span>
                        ) : (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-500">
                            {getEligibilityLabel(claim.eligibility_status)}
                          </span>
                        )}
                      </td>

                      {/* Action */}
                      <td className="py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => onNavigate('claims', claim.dispute_claim_id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-portal-accent hover:text-white text-slate-700 font-semibold text-[11px] transition-colors shadow-2xs"
                        >
                          <span>Analyze</span>
                          <ArrowRight className="w-3 h-3" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <footer className="p-4 border-t border-slate-100 bg-slate-50/50 flex flex-wrap items-center justify-between gap-3 text-xs text-slate-500">
          <span>{claims ? `Showing ${filteredClaimCount} of ${linkedClaimCount} linked claims` : 'Linked claim count unavailable'}</span>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate('claims')}
              className="font-bold text-portal-accent hover:underline"
            >
              Open Full Claims Workspace &rarr;
            </button>
          </div>
        </footer>
      </section>

      {/* ============================================================== */}
      {/* 5. WORKFLOW ENGINE JUMP PADS (A01 TO A07 CONNECTIVITY)         */}
      {/* ============================================================== */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div
          onClick={() => onNavigate('claims')}
          className="cursor-pointer rounded-2xl bg-white border border-slate-200/90 p-4 shadow-xs hover:border-portal-accent hover:shadow-sm transition-all group"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-blue-700 uppercase tracking-tight">Claim & Remittance Studio</span>
            <ArrowRight className="w-4 h-4 text-slate-400 group-hover:text-portal-accent transition-transform group-hover:translate-x-1" />
          </div>
          <h4 className="font-bold text-portal-ink text-sm mt-1">A01 Intake & A02/A03 Underpayment</h4>
          <p className="text-xs text-slate-500 mt-1">
            Run detailed financial analysis, examine CARC/RARC denial codes, and inspect remittance line items.
          </p>
        </div>

        <div
          onClick={() => onNavigate('eligibility-batching')}
          className="cursor-pointer rounded-2xl bg-white border border-slate-200/90 p-4 shadow-xs hover:border-portal-accent hover:shadow-sm transition-all group"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-indigo-700 uppercase tracking-tight">Statutory IDR Readiness</span>
            <ArrowRight className="w-4 h-4 text-slate-400 group-hover:text-indigo-600 transition-transform group-hover:translate-x-1" />
          </div>
          <h4 className="font-bold text-portal-ink text-sm mt-1">A05 Eligibility, A06 Deadlines & A07 Batching</h4>
          <p className="text-xs text-slate-500 mt-1">
            Review 30-day open negotiation countdowns, statutory Federal IDR eligibility, and batched dispute packages.
          </p>
        </div>

      </div>
    </div>
  );
}
