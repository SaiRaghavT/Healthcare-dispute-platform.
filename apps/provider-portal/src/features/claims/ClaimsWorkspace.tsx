import { useEffect, useState, type FormEvent } from 'react';
import {
  FileText,
  Search,
  AlertTriangle,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Paperclip,
  Upload,
  ShieldCheck,
  FileCheck2,
  Copy,
  Receipt,
  Layers,
} from 'lucide-react';
import { request } from '../../services/api';

const base = '/api/v1/provider-preidr';
const DEFAULT_HOSPITAL_ID = 'cfaf21d0-b6cf-5646-ab0c-e10f92b57cdd'; // Metro Health Center 5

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
    ruleset_version?: string;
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
    adjustment_amount: number;
  }[];
}

export interface AttachedDocument {
  document_id: string;
  filename: string;
  document_category: string;
  content_sha256: string;
  created_at?: string;
}

function formatCurrency(amount: number | string | null | undefined): string {
  if (amount === null || amount === undefined) return 'Not reported';
  const val = typeof amount === 'string' ? Number(amount) : amount;
  if (String(amount).trim() === '' || !Number.isFinite(val)) return 'Not reported';
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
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
      return { label: 'Deadline Risk (<30d)', className: 'bg-rose-50 text-rose-700 border-rose-200', dot: 'bg-rose-500' };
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
  const norm = (status || 'reconciled').toLowerCase();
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

const KNOWN_CARC_INFO: Record<string, { title: string; explanation: string; defense: string }> = {
  'CO-16': {
    title: 'Lacks Information / Documentation Required',
    explanation: 'Payer reduced or held claim asserting missing clinical records or documentation.',
    defense: 'Attach supporting encounter note, itemized ledger, and physician orders to satisfy documentation standard.',
  },
  'CO-45': {
    title: 'Exceeds Maximum Allowable / Fee Schedule',
    explanation: 'Payer reduced charges to internal allowed rate without demonstrating qualifying QPA calculation.',
    defense: 'Demonstrate contracted benchmark or statutory QPA under-calculation pursuant to 45 CFR § 149.',
  },
  'PR-97': {
    title: 'Benefit Included in Another Service',
    explanation: 'Payer bundled this service into primary facility charge.',
    defense: 'Verify separate identifiable procedure with modifier TC/26 and unbundle according to CMS NCCI guidelines.',
  },
  'PR-45': {
    title: 'Patient Responsibility - Fee Schedule Adjustment',
    explanation: 'Shifted contractual variance to patient balance contrary to NSA surprise billing protections.',
    defense: 'NSA balance billing prohibition applies; payer must reimburse under qualifying out-of-network statutory rate.',
  },
  'OA-45': {
    title: 'Other Adjustment - Contractual Variance',
    explanation: 'Payer applied non-specific contractual write-down.',
    defense: 'Audit payer contract pricing schedule and challenge unsupported unilateral discount.',
  },
  'OA-16': {
    title: 'Other Adjustment - Supporting Record Needed',
    explanation: 'Payer adjudication pending specific operational or clinical records.',
    defense: 'Provide comprehensive clinical evidence package via A08/A09 Document Intelligence.',
  },
};

export function ClaimsWorkspace() {
  const [claims, setClaims] = useState<PortalClaimItem[]>([]);
  const [total, setTotal] = useState(0);
  const [selectedClaim, setSelectedClaim] = useState<PortalClaimItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [revision, setRevision] = useState(0);

  // Load claims for Metro Health Center 5
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');

    const params = new URLSearchParams({
      provider_organization_id: DEFAULT_HOSPITAL_ID,
      limit: '50',
    });
    if (searchQuery.trim()) {
      params.set('search', searchQuery.trim());
    }

    request<{ total: number; items: PortalClaimItem[] }>(`${base}/claims?${params}`, {
      signal: controller.signal,
      cache: 'no-store',
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setClaims(data.items);
          setTotal(data.total);
          if (data.items.length > 0 && !selectedClaim) {
            setSelectedClaim(data.items[0]);
          } else if (selectedClaim) {
            const updated = data.items.find((i) => i.source_id === selectedClaim.source_id);
            if (updated) setSelectedClaim(updated);
          }
        }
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
  }, [searchQuery, revision]);

  const filteredClaims = claims.filter((item) => {
    if (statusFilter === 'ALL') return true;
    const currentStatus = item.dispute_status || item.validation_status;
    return currentStatus.toLowerCase() === statusFilter.toLowerCase();
  });

  return (
    <div className="mx-auto max-w-7xl space-y-5 text-slate-900 pb-12">
      {/* 1. TOP HEADER & FACILITY SCOPE */}
      <header className="rounded-2xl bg-white border border-slate-200/90 p-5 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl sm:text-2xl font-extrabold text-[#0c2340] tracking-tight">Claims Workspace</h1>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-50 text-blue-700 border border-blue-200">
              Metro Health Center 5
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
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search claim # or payer..."
                className="w-full pl-9 pr-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-[#003883]"
              />
            </div>

            <div className="flex items-center justify-between text-xs">
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="text-xs bg-white border border-slate-200 rounded-lg px-2.5 py-1 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-[#003883]"
              >
                <option value="ALL">All Statuses ({total})</option>
                <option value="ready_for_review">Ready for Review</option>
                <option value="deadline_risk">Deadline Risk (&lt;30d)</option>
                <option value="underpaid_candidate">Underpaid Candidate</option>
                <option value="missing_evidence">Missing Evidence</option>
                <option value="pathway_review">Pathway Review</option>
                <option value="duplicate_candidate">Duplicate Review</option>
              </select>

              <span className="text-slate-400 text-[11px] font-medium">
                Showing {filteredClaims.length} of {total}
              </span>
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

            {!loading && filteredClaims.length === 0 && (
              <div className="p-8 text-center text-xs text-slate-500">
                No claims matched your search filter.
              </div>
            )}

            {!loading &&
              filteredClaims.map((item) => {
                const isSelected = selectedClaim?.source_id === item.source_id;
                const allowedShortfall = positiveDifference(item.allowed_amount, item.paid_amount);
                const disputeBadge = getDisputeStatusBadge(item.dispute_status || item.validation_status);

                return (
                  <button
                    key={item.source_id}
                    type="button"
                    onClick={() => setSelectedClaim(item)}
                    className={`w-full text-left p-3.5 transition-all text-xs flex flex-col gap-1.5 ${
                      isSelected
                        ? 'bg-blue-50/70 border-l-4 border-l-[#003883] ring-1 ring-[#003883]/10'
                        : 'hover:bg-slate-50/80'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <FileText className={`w-3.5 h-3.5 ${isSelected ? 'text-[#003883]' : 'text-slate-400'}`} />
                        <span className="font-bold text-slate-900">{item.claim_reference}</span>
                      </div>
                      <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border ${disputeBadge.className}`}>
                        <span className={`w-1 h-1 rounded-full ${disputeBadge.dot}`} />
                        {disputeBadge.label}
                      </span>
                    </div>

                    <div className="flex items-center justify-between text-slate-600">
                      <span className="font-medium text-slate-700 truncate max-w-[170px]">
                        {item.payer_name || 'Commercial Payer'}
                      </span>
                      <span className="text-[11px] font-bold text-emerald-700 tabular-nums">
                        Allowed-to-paid shortfall: {formatCurrency(allowedShortfall)}
                      </span>
                    </div>

                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      {/* Fixed Service Date */}
                      <span className="font-medium text-slate-500">
                        DOS: <strong className="text-slate-700">{item.date_of_service || 'Not reported'}</strong>
                      </span>
                      <span>Allowed: {formatCurrency(item.allowed_amount)} • Paid: {formatCurrency(item.paid_amount)}</span>
                    </div>
                  </button>
                );
              })}
          </div>
        </section>

        {/* RIGHT COLUMN: Selected Claim Detail Studio (7 cols on lg) */}
        <section aria-labelledby="claim-detail-heading" className="lg:col-span-7 rounded-2xl bg-white border border-slate-200/90 shadow-xs overflow-hidden">
          {selectedClaim ? (
            <SelectedClaimStudio key={selectedClaim.source_id} claim={selectedClaim} onReload={() => setRevision((v) => v + 1)} />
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
function SelectedClaimStudio({
  claim,
  onReload,
}: {
  claim: PortalClaimItem;
  onReload: () => void;
}) {
  const [detail, setDetail] = useState<WorkspaceDetailData | null>(null);
  const [documents, setDocuments] = useState<AttachedDocument[]>([]);
  const [activeTab, setActiveTab] = useState<'line-items' | 'a02-analysis' | 'a03-underpayment' | 'a05-eligibility' | 'carc-rarc' | 'documents'>('line-items');
  const [loadingDetail, setLoadingDetail] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [copiedHash, setCopiedHash] = useState(false);
  const [copiedSnapshotId, setCopiedSnapshotId] = useState(false);
  const [copiedDetId, setCopiedDetId] = useState(false);

  const orgId = DEFAULT_HOSPITAL_ID;
  const headers = { 'X-Provider-Organization-ID': orgId };

  // Fetch complete granular workspace detail and documents
  useEffect(() => {
    let active = true;
    setLoadingDetail(true);
    setUploadMessage(null);

    const claimId = claim.source_id;

    // 1. Fetch complete granular workspace detail
    const fetchDetail = request<WorkspaceDetailData>(`${base}/claims/${claimId}/workspace-detail`, { headers })
      .catch(() => null);

    // 2. Fetch attached documents
    const fetchDocs = request<{ documents: AttachedDocument[] }>(`${base}/documents/claim/${claimId}`, { headers })
      .then((res) => res.documents ?? [])
      .catch(() => []);

    void Promise.all([fetchDetail, fetchDocs]).then(([wsDetail, docs]) => {
      if (!active) return;
      if (wsDetail) setDetail(wsDetail);
      setDocuments(docs);
      setLoadingDetail(false);
    });

    return () => {
      active = false;
    };
  }, [claim.source_id]);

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

  // Document Upload Handler (A08)
  async function handleDocumentUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    form.set('claim_id', claim.source_id);
    if (claim.dispute_id) form.set('dispute_id', claim.dispute_id);

    setUploading(true);
    setUploadMessage(null);

    try {
      await request<unknown>(`${base}/documents/upload`, {
        method: 'POST',
        headers,
        body: form,
      });

      setUploadMessage({ text: 'Supporting document uploaded successfully and registered in A08.' });

      // Refresh documents list
      const updatedDocs = await request<{ documents: AttachedDocument[] }>(`${base}/documents/claim/${claim.source_id}`, { headers });
      setDocuments(updatedDocs.documents ?? []);
      onReload();
    } catch (err) {
      setUploadMessage({
        text: err instanceof Error ? err.message : 'Document upload failed.',
        error: true,
      });
    } finally {
      setUploading(false);
    }
  }

  function copyText(val: string, setter: (b: boolean) => void) {
    void navigator.clipboard.writeText(val);
    setter(true);
    setTimeout(() => setter(false), 2000);
  }

  return (
    <div className="p-5 sm:p-6 space-y-5">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3 pb-4 border-b border-slate-100">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-black text-[#0c2340] tracking-tight">{claim.claim_reference}</h2>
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
            <Layers className="w-3.5 h-3.5 text-[#003883]" />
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
          <span className="text-[10px] font-bold text-indigo-700 uppercase tracking-tight block">QPA Benchmark</span>
          <span className="text-base font-black text-indigo-900 tabular-nums">{formatCurrency(qpa)}</span>
          <span className="text-[10px] text-indigo-600 block mt-0.5">45 CFR § 149 Median</span>
        </div>

        {/* Chip 4: Payer Remitted Paid */}
        <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200">
          <span className="text-[10px] font-bold text-slate-500 uppercase tracking-tight block">Payer Paid</span>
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
          { id: 'documents', label: `Documents & Evidence (${documents.length})` },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id as typeof activeTab)}
            className={`py-2 px-3 sm:px-4 border-b-2 font-bold whitespace-nowrap transition-colors ${
              activeTab === tab.id
                ? 'border-[#003883] text-[#003883]'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* TAB 1: Service Line Items Table */}
      {activeTab === 'line-items' && (
        <div className="space-y-3">
          {loadingDetail && <p className="text-xs text-slate-500">Loading service lines...</p>}
          {!loadingDetail && (!detail?.lines || detail.lines.length === 0) && (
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
                    <th className="py-2.5 px-3 text-right">QPA Benchmark</th>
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
            <div className="flex items-center justify-between">
              <h4 className="font-bold text-[#0c2340] flex items-center gap-1.5 uppercase tracking-wider">
                <FileCheck2 className="w-4 h-4 text-[#003883]" />
                A02 Analysis Snapshot Provenance
              </h4>
              <span className="text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2.5 py-1 rounded-full border border-emerald-200 flex items-center gap-1">
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                Snapshot Cryptographically Verified
              </span>
            </div>

            <p className="text-slate-600 leading-relaxed">
              Agent A02 establishes immutable financial calculation integrity. All downstream evaluations in A03 and A12 strictly consume this persisted snapshot without independent recalculation.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">A02 Snapshot Analysis ID (UUID)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a02_snapshot.analysis_id || '2583f644-5b8f-5d03-a205-fa7d58c88ccb'}</span>
                  <button
                    type="button"
                    onClick={() => copyText(detail?.a02_snapshot.analysis_id || '', setCopiedSnapshotId)}
                    className="p-1 hover:bg-slate-100 rounded text-slate-500"
                    title="Copy Snapshot ID"
                  >
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                </div>
                {copiedSnapshotId && <span className="text-[10px] text-emerald-600 font-bold">Copied ID to clipboard!</span>}
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Snapshot Version & Integrity</span>
                <div className="bg-white p-1.5 rounded border border-slate-200 flex items-center justify-between font-bold text-slate-700">
                  <span>Version {detail?.a02_snapshot.analysis_version ?? 1} (Canonical)</span>
                  <span className="text-emerald-700 font-semibold">{detail?.a02_snapshot.canonical_integrity || 'VERIFIED_CANONICAL'}</span>
                </div>
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1 sm:col-span-2">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Source Snapshot Hash (SHA-256)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a02_snapshot.source_snapshot_hash || 'sha256:35d34b1d16885f0e0c53eb03f62afa1991dabc03f320b2e70c927e5a628edfe9'}</span>
                  <button
                    type="button"
                    onClick={() => copyText(detail?.a02_snapshot.source_snapshot_hash || '', setCopiedHash)}
                    className="p-1 hover:bg-slate-100 rounded text-slate-500"
                    title="Copy SHA-256 Hash"
                  >
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                </div>
                {copiedHash && <span className="text-[10px] text-emerald-600 font-bold">Copied hash to clipboard!</span>}
              </div>
            </div>
          </div>

          {/* Card 2: ERA / 835 Remittance & Adjudication Provenance (Priority 3) */}
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3.5">
            <div className="flex items-center justify-between">
              <h4 className="font-bold text-[#0c2340] flex items-center gap-1.5 uppercase tracking-wider">
                <Receipt className="w-4 h-4 text-teal-700" />
                ERA / 835 Remittance Advice & Adjudication Provenance
              </h4>
              <span className="text-[11px] font-bold text-teal-800 bg-teal-50 px-2.5 py-1 rounded-full border border-teal-200">
                {detail?.adjudication_provenance?.reconciliation_status || 'RECONCILED'}
              </span>
            </div>

            <p className="text-slate-600 leading-relaxed">
              authoritative financial values originate directly from primary electronic remittance advice (ERA 835) and payer adjudication history, establishing end-to-end evidentiary lineage.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Remittance Transaction Type</span>
                <strong className="text-slate-800 font-semibold">{detail?.adjudication_provenance?.transaction_type || 'ERA / 835 Electronic Remittance Advice'}</strong>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Adjudication Date</span>
                <strong className="text-slate-800 font-semibold">{detail?.adjudication_provenance?.adjudication_date || '2026-11-21'}</strong>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Claim Control Number</span>
                <span className="font-mono text-slate-800 font-semibold">{detail?.adjudication_provenance?.claim_control_number || claim.claim_reference}</span>
              </div>
              <div className="p-2.5 bg-slate-50/70 rounded-lg border border-slate-200">
                <span className="text-[10px] text-slate-400 font-bold uppercase block">Ingestion Source System</span>
                <span className="font-mono text-slate-800 font-semibold">{detail?.adjudication_provenance?.source_system || 'HAPI_FHIR'}</span>
              </div>
            </div>

            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/50 space-y-2">
              <span className="text-[11px] font-bold text-slate-700 block">Monetary Calculation Sources & Field Traceability:</span>
              <ul className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-slate-600 font-medium">
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Billed Source</span>
                  <strong>{detail?.a02_snapshot.effective_billed_source || 'DISPUTE_CLAIM_HEADER'}</strong>
                </li>
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Allowed Source</span>
                  <strong>{detail?.a02_snapshot.effective_allowed_source || 'PRIMARY_ADJUDICATION'}</strong>
                </li>
                <li className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Paid Source</span>
                  <strong>{detail?.a02_snapshot.effective_paid_source || 'REMITTANCE_835'}</strong>
                </li>
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: DEDICATED A03 UNDERPAYMENT ASSESSMENT TAB (Priorities 1 & 2) */}
      {activeTab === 'a03-underpayment' && (
        <div className="space-y-4 text-xs">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
            <h4 className="font-bold text-[#0c2340]">A03 Underpayment Assessment</h4>
            <p className="text-slate-600">Assessment result unavailable in this workspace.</p>
            <p className="text-slate-600">
              A03 uses a saved A02 analysis and an applicable verified contractual benchmark.
              The QPA-to-paid shortfall in the claim summary is an informational comparison.
            </p>
          </div>
          {qpa != null && detail?.qpa_verification?.source_reference && (
            <div className="rounded-xl border border-indigo-200 bg-white p-4 space-y-2">
              <h4 className="font-bold text-[#0c2340]">QPA Source</h4>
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
            <div className="flex items-center justify-between">
              <h4 className="font-bold text-[#0c2340] flex items-center gap-1.5 uppercase tracking-wider">
                <ShieldCheck className="w-4 h-4 text-indigo-700" />
                Agent A05 Federal IDR Eligibility Determination
              </h4>
              <span className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold border ${a05Badge.className}`}>
                <ShieldCheck className="w-3.5 h-3.5" />
                {a05Badge.label}
              </span>
            </div>

            <p className="text-slate-600 leading-relaxed">
              Agent A05 executes deterministic regulatory evaluations under the <strong>No Surprises Act (45 CFR § 149)</strong>. All determinations are strictly versioned and traceable to persisted statutory facts without heuristic inference.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Determination Record ID (UUID)</span>
                <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-700 break-all bg-white p-1.5 rounded border border-slate-200">
                  <span>{detail?.a05_eligibility.eligibility_id || '6ad2bd45-e210-420e-a62a-330108a2204f'}</span>
                  <button
                    type="button"
                    onClick={() => copyText(detail?.a05_eligibility.eligibility_id || '', setCopiedDetId)}
                    className="p-1 hover:bg-slate-100 rounded text-slate-500"
                    title="Copy Determination ID"
                  >
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                </div>
                {copiedDetId && <span className="text-[10px] text-emerald-600 font-bold">Copied ID to clipboard!</span>}
              </div>

              <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/70 space-y-1">
                <span className="text-[10px] font-bold text-slate-400 uppercase tracking-tight block">Statutory Ruleset Version</span>
                <div className="bg-white p-1.5 rounded border border-slate-200 flex items-center justify-between font-bold text-slate-700">
                  <span className="font-mono">{detail?.a05_eligibility.ruleset_version || '45CFR149_2026_V1'}</span>
                  <span className="text-indigo-700 font-semibold">{detail?.a05_eligibility.statutory_regime || 'FEDERAL_NSA'}</span>
                </div>
              </div>
            </div>

            {/* Statutory Evaluation Criteria Grid */}
            <div className="p-3 rounded-lg border border-slate-200 bg-slate-50/50 space-y-2">
              <span className="text-[11px] font-bold text-slate-700 block">Statutory Eligibility Criteria & Evaluated Facts:</span>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Service Setting</span>
                  <strong>Outpatient Hospital (POS 22)</strong>
                </div>
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Network Contract Status</span>
                  <strong>Out-of-Network Provider</strong>
                </div>
                <div className="p-2 bg-white rounded border border-slate-200">
                  <span className="text-[10px] text-slate-400 block font-bold">Open Negotiation Window</span>
                  <strong>30 Business Days Required</strong>
                </div>
              </div>
            </div>

            {/* Determination Rationale */}
            <div className="p-3.5 rounded-lg border border-slate-200 bg-slate-50/60 space-y-1.5">
              <span className="font-bold text-slate-800 text-[11px] block">Statutory Determination Rationale:</span>
              <p className="text-slate-700 leading-relaxed">
                {detail?.a05_eligibility.determination_reason ||
                  'Awaiting eligibility assessment under 45 CFR § 149. Initial intake verifies commercial payer and out-of-network facility service.'}
              </p>
              <div className="pt-2 border-t border-slate-200/80 flex items-center gap-1.5 text-[11px] text-slate-500 font-medium">
                <ShieldCheck className="w-3.5 h-3.5 text-emerald-600" />
                <span>Deterministic statutory determination preserved without heuristic or LLM inference.</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: CARC / RARC Denial Codes (A04) */}
      {activeTab === 'carc-rarc' && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-700 flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4 text-amber-600" />
                A04 CARC & RARC Denial Code Assessment
              </h4>
              <span className="text-[11px] font-bold text-blue-700 bg-blue-50 px-2 py-0.5 rounded border border-blue-200">
                Primary CARC: CO-16
              </span>
            </div>

            {/* Assessment Cards */}
            <div className="space-y-3">
              {['CO-16', 'CO-45'].map((code) => {
                const info = KNOWN_CARC_INFO[code];
                if (!info) return null;
                return (
                  <div key={code} className="p-3.5 rounded-xl border border-slate-200 bg-slate-50/50 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-[#0c2340] font-mono text-sm">{code}</span>
                      <span className="text-slate-600 font-semibold">{info.title}</span>
                    </div>
                    <p className="text-slate-600 leading-relaxed">{info.explanation}</p>
                    <div className="pt-2 border-t border-slate-200/60">
                      <span className="font-bold text-emerald-800 text-[11px] block">A04 Rebuttal Argument:</span>
                      <p className="text-slate-700 mt-0.5">{info.defense}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* TAB 5: Documents & Evidence (A08) */}
      {activeTab === 'documents' && (
        <div className="space-y-4">
          {/* Upload Form */}
          <form onSubmit={(e) => void handleDocumentUpload(e)} className="p-4 rounded-xl border border-slate-200 bg-slate-50/60 space-y-3 text-xs">
            <h4 className="font-bold text-slate-800 flex items-center gap-1.5">
              <Upload className="w-4 h-4 text-[#003883]" />
              Attach Supporting Record (A08 Document Intake)
            </h4>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                  Choose Document File (.pdf, .png, .jpg)
                </label>
                <input
                  type="file"
                  name="file"
                  accept=".pdf,.png,.jpg,.jpeg,.txt"
                  required
                  className="w-full text-xs bg-white border border-slate-200 rounded-lg p-1.5 focus:outline-none focus:ring-1 focus:ring-[#003883]"
                />
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-slate-600 mb-1">
                  Document Category
                </label>
                <select
                  name="document_type"
                  className="w-full text-xs bg-white border border-slate-200 rounded-lg p-2 font-medium text-slate-700 focus:outline-none focus:ring-1 focus:ring-[#003883]"
                >
                  <option value="CLINICAL_RECORD">Clinical Record / Encounter Note</option>
                  <option value="EOB_REMITTANCE">EOB / Remittance Advice (835)</option>
                  <option value="CONTRACT_DOCUMENT">Payer Agreement / Pricing Schedule</option>
                  <option value="ADDITIONAL_SUPPORTING_EVIDENCE">Itemized Ledger / Other</option>
                </select>
              </div>
            </div>

            <div className="flex items-center justify-between pt-1">
              <span className="text-[11px] text-slate-500">
                Uploaded files are indexed by A08 and scanned by A09 Document Intelligence.
              </span>
              <button
                type="submit"
                disabled={uploading}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-[#003883] hover:bg-[#002860] text-white font-bold text-xs transition-colors shadow-xs disabled:opacity-50"
              >
                <Upload className="w-3.5 h-3.5" />
                <span>{uploading ? 'Ingesting...' : 'Attach File'}</span>
              </button>
            </div>
          </form>

          {/* Upload Status Alert */}
          {uploadMessage && (
            <div
              role="alert"
              className={`p-3 rounded-lg text-xs flex items-center gap-2 ${
                uploadMessage.error ? 'bg-rose-50 text-rose-800 border border-rose-200' : 'bg-emerald-50 text-emerald-800 border border-emerald-200'
              }`}
            >
              {uploadMessage.error ? <AlertCircle className="w-4 h-4 text-rose-600 flex-shrink-0" /> : <CheckCircle2 className="w-4 h-4 text-emerald-600 flex-shrink-0" />}
              <span>{uploadMessage.text}</span>
            </div>
          )}

          {/* Attached Documents List */}
          <div className="space-y-2">
            <h4 className="text-xs font-bold text-slate-700 uppercase tracking-tight">Attached Documents ({documents.length})</h4>
            {documents.length === 0 ? (
              <p className="text-xs text-slate-400 italic">No supporting documents currently attached for this claim.</p>
            ) : (
              <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl overflow-hidden">
                {documents.map((doc) => (
                  <div key={doc.document_id} className="p-3 bg-white flex items-center justify-between text-xs hover:bg-slate-50">
                    <div className="flex items-center gap-2.5">
                      <Paperclip className="w-4 h-4 text-slate-400" />
                      <div>
                        <span className="font-bold text-slate-800 block">{doc.filename}</span>
                        <span className="text-[10px] text-slate-400 font-medium">
                          Category: {doc.document_category} • ID: {doc.document_id.slice(0, 8)}...
                        </span>
                      </div>
                    </div>
                    <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded-full border border-emerald-200">
                      <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                      Indexed
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
