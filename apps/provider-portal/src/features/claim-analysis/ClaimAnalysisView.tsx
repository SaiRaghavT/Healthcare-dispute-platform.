import { useEffect, useState } from "react";
import { Activity, AlertCircle, CheckCircle2, Clock, Loader2, Play, ShieldAlert } from "lucide-react";
import { useAuth } from "../../auth/AuthContext";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { Modal } from "../../components/common/Modal";
import { StatusBadge } from "../../components/common/StatusBadge";
import { analysisService } from "../../services/analysisService";
import { claimService } from "../../services/claimService";
import { underpaymentService } from "../../services/underpaymentService";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeSummaryResponse,
  DisputeClaimResponse,
  SourceType,
  UnderpaymentAssessmentDetailResponse,
  UnifiedClaimSummary,
} from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import { getBusinessStatusMeta } from "../../utils/businessMapping";
import { formatDate, formatMoney } from "../../utils/format";
import { UnderpaymentActionCard } from "../underpayment/UnderpaymentActionCard";
import { UnderpaymentAssessmentView } from "../underpayment/UnderpaymentAssessmentView";
import { UnderpaymentHistoryDrawer } from "../underpayment/UnderpaymentHistoryDrawer";
import { AnalysisResultsView } from "./AnalysisResultsView";
import { RegisteredClaimsPanel } from "./RegisteredClaimsPanel";

export function ClaimAnalysisView({
  prefillSourceType,
  prefillSourceId,
  confirmBeforeAnalysis,
  maskSensitiveRefs,
  developerMode = false,
  sessionDisputes,
  onAnalysisCompleted,
}: {
  prefillSourceType?: SourceType | null;
  prefillSourceId?: string | null;
  confirmBeforeAnalysis: boolean;
  maskSensitiveRefs: boolean;
  developerMode?: boolean;
  sessionDisputes: SessionDisputeRecord[];
  onAnalysisCompleted: (record: ClaimAnalysisRecord, claimRef: string) => void;
}) {
  const [sourceFilter, setSourceFilter] = useState<"ALL" | SourceType>(
    prefillSourceType ?? "STAGED"
  );
  const [unifiedClaims, setUnifiedClaims] = useState<UnifiedClaimSummary[]>([]);
  const [stagedClaims, setStagedClaims] = useState<ClaimIntakeSummaryResponse[]>([]);
  const [loadingClaims, setLoadingClaims] = useState(true);
  const [claimsError, setClaimsError] = useState<unknown>(null);
  const [selectedId, setSelectedId] = useState<string>(prefillSourceId ?? "");

  const { user } = useAuth();
  const canExecuteUnderpayment = !user || user.permissions.includes("underpayment:execute");
  const canViewUnderpayment = !user || user.permissions.includes("underpayment:view");

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<ClaimAnalysisRecord | null>(null);

  const [assessment, setAssessment] =
    useState<UnderpaymentAssessmentDetailResponse | null>(null);
  const [assessmentExecuting, setAssessmentExecuting] = useState(false);
  const [assessmentError, setAssessmentError] = useState<unknown>(null);
  const [historyDrawerOpen, setHistoryDrawerOpen] = useState(false);

  const canonicalClaims: DisputeClaimResponse[] = sessionDisputes.flatMap(
    (d) => d.claims
  );

  useEffect(() => {
    if (!result || result.analysis_status !== "COMPLETED") {
      setAssessment(null);
      return;
    }
    let active = true;
    underpaymentService
      .getLatestAssessment(result.analysis_id)
      .then((res) => {
        if (active) setAssessment(res);
      })
      .catch(() => {
        if (active) setAssessment(null);
      });
    return () => {
      active = false;
    };
  }, [result]);

  async function handleExecuteUnderpayment() {
    if (!result || result.analysis_status !== "COMPLETED" || assessmentExecuting) return;
    setAssessmentExecuting(true);
    setAssessmentError(null);
    try {
      const res = await underpaymentService.executeAssessment(result.analysis_id);
      setAssessment(res);
    } catch (err) {
      setAssessmentError(err);
    } finally {
      setAssessmentExecuting(false);
    }
  }

  useEffect(() => {
    if (prefillSourceType) setSourceFilter(prefillSourceType);
    if (prefillSourceId) setSelectedId(prefillSourceId);
  }, [prefillSourceType, prefillSourceId]);

  useEffect(() => {
    let active = true;
    setLoadingClaims(true);
    setClaimsError(null);

    // Always fetch staged claims to ensure diagnostic preview is immediately available
    claimService
      .listStagedClaims({ limit: 50, offset: 0 })
      .then((res) => {
        if (active) setStagedClaims(res.items);
      })
      .catch(() => {
        // Ignored if handled by unified endpoint
      });

    // Also fetch unified claims
    claimService
      .listClaims({
        source_type: sourceFilter === "ALL" ? undefined : sourceFilter,
        limit: 100,
      })
      .then((res) => {
        if (active) setUnifiedClaims(res.items);
      })
      .catch((err) => {
        if (active && stagedClaims.length === 0) {
          setClaimsError(err);
        }
      })
      .finally(() => {
        if (active) setLoadingClaims(false);
      });

    return () => {
      active = false;
    };
  }, [sourceFilter]);

  // Merge loaded session dispute claims if not already in unifiedClaims
  const sessionCanonicalUnified: UnifiedClaimSummary[] = canonicalClaims
    .filter((c) => !unifiedClaims.some((u) => u.source_id === c.dispute_claim_id))
    .map((c) => ({
      source_type: "CANONICAL",
      source_id: c.dispute_claim_id,
      dispute_id: c.dispute_id,
      claim_reference: c.claim_number,
      patient_ref: c.patient_reference ?? (c.patient_id ? String(c.patient_id) : null),
      provider_ref: null,
      payer_ref: null,
      date_of_service: c.claim_received_date ? String(c.claim_received_date) : null,
      billed_amount: c.billed_amount,
      allowed_amount: c.allowed_amount,
      paid_amount: c.paid_amount,
      currency: c.currency,
      validation_status: c.claim_status ?? "PERSISTED",
      reference_status: null,
      a02_eligible: c.lines.length > 0 && c.allowed_amount !== null && c.paid_amount !== null,
      a02_ineligible_reason:
        c.lines.length === 0
          ? "Claim has no service lines; A02 analysis requires at least one line item."
          : c.allowed_amount === null || c.paid_amount === null
            ? "Missing payer adjudication; allowed and paid amounts must be established."
            : null,
      remittance_status:
        c.allowed_amount !== null && c.paid_amount !== null ? "ACCEPTED" : "MISSING_ADJUDICATION",
      last_updated: c.created_at ? String(c.created_at) : null,
    }));

  const mergedClaims: UnifiedClaimSummary[] = [
    ...unifiedClaims,
    ...sessionCanonicalUnified,
  ];

  const stagedCount = stagedClaims.length > 0
    ? stagedClaims.length
    : mergedClaims.filter((c) => c.source_type === "STAGED").length;

  const canonicalCount =
    mergedClaims.filter((c) => c.source_type === "CANONICAL").length > 0
      ? mergedClaims.filter((c) => c.source_type === "CANONICAL").length
      : canonicalClaims.length;

  const selectedStaged =
    stagedClaims.find((c) => c.intake_id === selectedId) ?? null;

  const selectedCanonicalDirect =
    canonicalClaims.find((c) => c.dispute_claim_id === selectedId) ?? null;

  const selectedUnified =
    mergedClaims.find((c) => c.source_id === selectedId) ?? null;

  const effectiveSourceType: SourceType =
    selectedCanonicalDirect
      ? "CANONICAL"
      : selectedStaged
        ? "STAGED"
        : selectedUnified?.source_type ??
        (sourceFilter === "CANONICAL" ? "CANONICAL" : "STAGED");

  const selectedClaimRef =
    selectedStaged?.source_claim_id ??
    selectedCanonicalDirect?.claim_number ??
    selectedUnified?.claim_reference ??
    null;

  const isEligible =
    effectiveSourceType === "STAGED"
      ? selectedStaged
        ? selectedStaged.a02_eligible !== false &&
        selectedStaged.intake_status !== "REFERENCE_FAILED" &&
        selectedStaged.intake_status !== "VALIDATION_FAILED"
        : selectedUnified
          ? selectedUnified.a02_eligible !== false
          : true
      : selectedUnified
        ? selectedUnified.a02_eligible !== false
        : selectedCanonicalDirect
          ? selectedCanonicalDirect.lines.length > 0
          : true;

  const ineligibleReason =
    effectiveSourceType === "STAGED"
      ? selectedStaged?.a02_ineligible_reason ??
      (selectedStaged?.intake_status === "REFERENCE_FAILED"
        ? "Entity reference validation failed; resolve missing or invalid references before running A02 analysis."
        : selectedStaged?.intake_status === "VALIDATION_FAILED"
          ? "Mandatory business validation checks failed; resolve claim validation errors before running A02 analysis."
          : selectedUnified?.a02_ineligible_reason ?? null)
      : selectedUnified?.a02_ineligible_reason ?? null;

  async function executeAnalysis() {
    if (!selectedId || executing || !isEligible) return;
    setConfirmOpen(false);
    setExecuting(true);
    setError(null);
    try {
      const analysis =
        effectiveSourceType === "STAGED"
          ? await analysisService.runStagedAnalysis(selectedId)
          : await analysisService.runCanonicalAnalysis(selectedId);
      setResult(analysis);
      onAnalysisCompleted(analysis, selectedClaimRef ?? selectedId);
    } catch (err) {
      setError(err);
    } finally {
      setExecuting(false);
    }
  }

  function handleRequestRun() {
    if (!selectedId || !isEligible) return;
    if (confirmBeforeAnalysis) {
      setConfirmOpen(true);
    } else {
      void executeAnalysis();
    }
  }

  function renderRemittanceBadge(status: string | null | undefined) {
    if (!status) return null;
    switch (status) {
      case "ACCEPTED":
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-600/20">
            <CheckCircle2 className="h-3 w-3" />
            Remittance Accepted
          </span>
        );
      case "ADJUDICATED":
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-blue-700 ring-1 ring-blue-700/20">
            <CheckCircle2 className="h-3 w-3" />
            Payer Adjudicated
          </span>
        );
      case "DIAGNOSTIC_PREVIEW":
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 ring-1 ring-amber-600/20">
            <Clock className="h-3 w-3" />
            Diagnostic Preview
          </span>
        );
      case "APPROVAL_REQUIRED":
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-purple-50 px-2 py-0.5 text-[11px] font-medium text-purple-700 ring-1 ring-purple-600/20">
            <Clock className="h-3 w-3" />
            A01 Approval Required
          </span>
        );
      case "NEEDS_REVIEW":
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 ring-1 ring-amber-600/20">
            <AlertCircle className="h-3 w-3" />
            Remittance Review Required
          </span>
        );
      case "EXCLUDED":
      case "MISSING_ADJUDICATION":
      case "NO_LINES":
      case "NO_SESSION":
      default:
        return (
          <span className="inline-flex items-center gap-1 rounded-md bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 ring-1 ring-rose-600/20">
            <ShieldAlert className="h-3 w-3" />
            {status.replace(/_/g, " ")}
          </span>
        );
    }
  }

  const canonicalOptions = [
    ...canonicalClaims.map((c) => ({
      id: c.dispute_claim_id,
      label: `${c.claim_number} · ${formatMoney(c.billed_amount, c.currency)} · ${c.lines.length} line(s)`,
    })),
    ...mergedClaims
      .filter((c) => c.source_type === "CANONICAL" && !canonicalClaims.some((dc) => dc.dispute_claim_id === c.source_id))
      .map((c) => ({
        id: c.source_id,
        label: `${c.claim_reference}${c.dispute_reference ? ` · ${c.dispute_reference}` : ""} · ${formatMoney(c.billed_amount, c.currency)}`,
      })),
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-[#16325b]">Claim Analysis</h1>
        <p className="text-sm text-slate-600">
          A02 reads approved canonical claims from our database. Dispute-linked claims
          remain available below; staged claims are diagnostic previews only.
        </p>
      </div>

      {/* Step 1: Select Claim Source & Claim */}
      <RegisteredClaimsPanel />
      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-slate-900">
            1. Select Claim for Analysis
          </h2>

          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1 text-xs">
            <button
              type="button"
              disabled={executing}
              onClick={() => {
                setSourceFilter("ALL");
                setSelectedId("");
              }}
              className={`rounded-md px-3 py-1 font-semibold ${sourceFilter === "ALL"
                  ? "bg-[#16325b] text-white"
                  : "text-slate-600 hover:text-slate-900"
                }`}
            >
              All Available ({stagedCount + canonicalCount})
            </button>
            <button
              type="button"
              disabled={executing}
              onClick={() => {
                setSourceFilter("STAGED");
                setSelectedId("");
              }}
              className={`rounded-md px-3 py-1 font-semibold ${sourceFilter === "STAGED"
                  ? "bg-[#16325b] text-white"
                  : "text-slate-600 hover:text-slate-900"
                }`}
            >
              Staged Claims ({stagedCount})
            </button>
            <button
              type="button"
              aria-label="Canonical (Session Disputes) / Dispute Claims"
              disabled={executing}
              onClick={() => {
                setSourceFilter("CANONICAL");
                setSelectedId("");
              }}
              className={`rounded-md px-3 py-1 font-semibold ${sourceFilter === "CANONICAL"
                  ? "bg-[#16325b] text-white"
                  : "text-slate-600 hover:text-slate-900"
                }`}
            >
              Canonical (Session Disputes) ({canonicalCount})
            </button>
          </div>
        </div>

        {sourceFilter === "STAGED" ? (
          <div>
            <label htmlFor="a02-staged-claim-select" className="block text-xs font-medium text-slate-700">
              Staged Claims · Diagnostic Preview Only
            </label>
            <select
              id="a02-staged-claim-select"
              value={selectedId}
              disabled={loadingClaims || executing}
              onChange={(e) => setSelectedId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-[#1e4d8c] focus:outline-none"
            >
              <option value="">
                {loadingClaims
                  ? "Loading staged claims..."
                  : "Select a claim to review and analyze..."}
              </option>
              {stagedClaims.map((claim) => (
                <option key={claim.intake_id} value={claim.intake_id}>
                  {claim.source_claim_id} · {claim.source_system} ·{" "}
                  {getBusinessStatusMeta(claim.intake_status).label} ·{" "}
                  {formatMoney(claim.billed_amount, claim.currency)}
                </option>
              ))}
            </select>
          </div>
        ) : sourceFilter === "CANONICAL" ? (
          canonicalOptions.length === 0 ? (
            <EmptyState
              title="No dispute claims loaded in session"
              description="Open a dispute in the Disputes tab first so its canonical claims appear here for selection."
            />
          ) : (
            <div>
              <label htmlFor="a02-canonical-claim-select" className="block text-xs font-medium text-slate-700">
                Loaded Canonical Dispute Claims
              </label>
              <select
                id="a02-canonical-claim-select"
                value={selectedId}
                disabled={executing}
                onChange={(e) => setSelectedId(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-[#1e4d8c] focus:outline-none"
              >
                <option value="">Select a canonical dispute claim...</option>
                {canonicalOptions.map((claim) => (
                  <option key={claim.id} value={claim.id}>
                    {claim.label}
                  </option>
                ))}
              </select>
            </div>
          )
        ) : (
          <div>
            <label htmlFor="a02-all-claim-select" className="block text-xs font-medium text-slate-700">
              Select Claim for Analysis (Staged and Canonical)
            </label>
            <select
              id="a02-all-claim-select"
              value={selectedId}
              disabled={loadingClaims || executing}
              onChange={(e) => setSelectedId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-[#1e4d8c] focus:outline-none"
            >
              <option value="">
                {loadingClaims
                  ? "Loading claims..."
                  : "Select a claim to review and analyze..."}
              </option>
              {stagedClaims.map((claim) => (
                <option key={`stg-${claim.intake_id}`} value={claim.intake_id}>
                  [STAGED] {claim.source_claim_id} · {formatMoney(claim.billed_amount, claim.currency)}
                </option>
              ))}
              {canonicalOptions.map((claim) => (
                <option key={`can-${claim.id}`} value={claim.id}>
                  [CANONICAL] {claim.label}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Step 2: Review Claim Info & Validation Status */}
        {(selectedStaged || selectedCanonicalDirect || selectedUnified) && (
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs">
            {effectiveSourceType === "STAGED" && (
              <div className="mb-3 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-amber-950">
                <strong>Diagnostic preview only.</strong> This staged claim has not
                completed A01 approval. Its analysis is not authoritative production
                dispute analysis and will not invoke A03.
              </div>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-slate-900">
                  2. Review Claim Summary Before Analysis
                </span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${effectiveSourceType === "CANONICAL"
                      ? "bg-blue-100 text-blue-900"
                      : "bg-amber-100 text-amber-900"
                    }`}
                >
                  {effectiveSourceType === "CANONICAL"
                    ? "Canonical (Session Dispute)"
                    : "Staged Intake"}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {renderRemittanceBadge(selectedUnified?.remittance_status ?? (effectiveSourceType === "STAGED" ? "DIAGNOSTIC_PREVIEW" : "ACCEPTED"))}
                <StatusBadge
                  value={
                    selectedStaged?.intake_status ??
                    selectedCanonicalDirect?.claim_status ??
                    selectedUnified?.validation_status ??
                    "PERSISTED"
                  }
                />
              </div>
            </div>

            <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-slate-500">Claim Reference</dt>
                <dd className="font-semibold text-slate-900">{selectedClaimRef}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Associated Dispute / Session</dt>
                <dd className="font-semibold text-slate-900">
                  {selectedUnified?.dispute_reference ? (
                    <span className="text-[#16325b]">{selectedUnified.dispute_reference}</span>
                  ) : selectedCanonicalDirect ? (
                    <span className="text-[#16325b]">Session {selectedCanonicalDirect.dispute_id}</span>
                  ) : selectedUnified?.dispute_id ? (
                    <span className="truncate">{selectedUnified.dispute_id}</span>
                  ) : (
                    <span className="text-slate-400">None (Staged Intake)</span>
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Payer</dt>
                <dd className="font-medium text-slate-900">
                  {selectedUnified?.payer_name || selectedUnified?.payer_ref || "—"}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Date of Service</dt>
                <dd>
                  {formatDate(
                    selectedStaged?.date_of_service ??
                    selectedStaged?.claim_created_date ??
                    selectedCanonicalDirect?.claim_received_date ??
                    selectedUnified?.date_of_service
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Billed Amount</dt>
                <dd className="font-semibold text-slate-900">
                  {formatMoney(
                    selectedStaged?.billed_amount ?? selectedCanonicalDirect?.billed_amount ?? selectedUnified?.billed_amount,
                    selectedStaged?.currency ?? selectedCanonicalDirect?.currency ?? selectedUnified?.currency
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Allowed Amount</dt>
                <dd className="font-medium text-slate-900">
                  {selectedCanonicalDirect?.allowed_amount != null
                    ? formatMoney(selectedCanonicalDirect.allowed_amount, selectedCanonicalDirect.currency)
                    : selectedUnified?.allowed_amount != null
                      ? formatMoney(selectedUnified.allowed_amount, selectedUnified.currency)
                      : "Not established"}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Paid Amount</dt>
                <dd className="font-medium text-slate-900">
                  {selectedCanonicalDirect?.paid_amount != null
                    ? formatMoney(selectedCanonicalDirect.paid_amount, selectedCanonicalDirect.currency)
                    : selectedUnified?.paid_amount != null
                      ? formatMoney(selectedUnified.paid_amount, selectedUnified.currency)
                      : "Not established"}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Analysis Readiness</dt>
                <dd className="font-semibold">
                  {isEligible ? (
                    <span className="text-emerald-700">Eligible for Analysis</span>
                  ) : (
                    <span className="text-rose-700">Blocked / Ineligible</span>
                  )}
                </dd>
              </div>
            </dl>

            {!isEligible && (
              <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-rose-900">
                <strong>Blocked from Claim Analysis (A02):</strong>{" "}
                {ineligibleReason ??
                  "This claim does not meet the necessary evidence readiness criteria to run analysis."}
              </div>
            )}

            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-3">
              <span className="text-slate-600">
                {!isEligible
                  ? "Resolve the evidence or validation blockers above to enable analysis execution."
                  : effectiveSourceType === "STAGED"
                    ? "Diagnostic preview runs analysis on staged inputs without producing production decisions."
                    : "Running analysis creates a new immutable versioned analysis snapshot for this dispute claim."}
              </span>
              <button
                type="button"
                disabled={executing || !isEligible}
                onClick={handleRequestRun}
                className="inline-flex items-center gap-2 rounded-lg bg-[#16325b] px-5 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c] disabled:cursor-not-allowed disabled:opacity-50"
              >
                {executing ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Executing Claim Analysis...
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4" />
                    {effectiveSourceType === "STAGED" ? "Run Diagnostic Preview" : "Run Analysis"}
                  </>
                )}
              </button>
            </div>
          </div>
        )}
      </section>

      <ErrorBanner error={claimsError} title="Unable to load available claims" />
      {executing && (
        <div className="flex items-center gap-2.5 rounded-xl border border-[#1e4d8c]/30 bg-blue-50 px-4 py-3 text-xs font-medium text-[#16325b]">
          <Loader2 className="h-4 w-4 animate-spin" />
          Running financial calculations, consistency audit, remittance
          reconciliation, segmentation, and anomaly checks...
        </div>
      )}

      <ErrorBanner
        error={error}
        title="Analysis Execution Failed"
        developerMode={developerMode}
      />

      {result ? (
        <div className="space-y-6">
          <AnalysisResultsView
            record={result}
            claimReferenceLabel={selectedClaimRef}
            maskSensitiveRefs={maskSensitiveRefs}
            developerMode={developerMode}
          />

          <UnderpaymentActionCard
            analysis={result}
            latestAssessment={assessment}
            executing={assessmentExecuting}
            canExecute={canExecuteUnderpayment}
            canView={canViewUnderpayment}
            maskSensitiveRefs={maskSensitiveRefs}
            developerMode={developerMode}
            onExecute={handleExecuteUnderpayment}
            onViewAssessment={(item) => setAssessment(item)}
            onOpenHistory={() => setHistoryDrawerOpen(true)}
            error={assessmentError}
            onClearError={() => setAssessmentError(null)}
          />

          {assessment && (
            <UnderpaymentAssessmentView
              assessment={assessment}
              maskSensitiveRefs={maskSensitiveRefs}
              developerMode={developerMode}
              onOpenHistory={() => setHistoryDrawerOpen(true)}
            />
          )}
        </div>
      ) : (
        !executing && (
          <div className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-slate-300 bg-white py-10 text-xs text-slate-500">
            <Activity className="h-4 w-4 text-slate-400" />
            <span>
              Select a claim and click <strong>Run Analysis</strong> to view results
              here.
            </span>
          </div>
        )
      )}

      <UnderpaymentHistoryDrawer
        open={historyDrawerOpen}
        onClose={() => setHistoryDrawerOpen(false)}
        analysisId={result?.analysis_id ?? ""}
        analysisVersion={result?.analysis_version}
        currentAssessmentId={assessment?.assessment_id}
        fetchHistory={underpaymentService.getAssessmentHistory}
        onSelectAssessment={(item) => setAssessment(item)}
        maskSensitiveRefs={maskSensitiveRefs}
        developerMode={developerMode}
      />

      <Modal
        open={confirmOpen}
        title={effectiveSourceType === "STAGED" ? "Confirm Diagnostic Preview" : "Confirm Manual Claim Analysis"}
        onClose={() => setConfirmOpen(false)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setConfirmOpen(false)}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void executeAnalysis()}
              className="rounded-lg bg-[#16325b] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#1e4d8c]"
            >
              {effectiveSourceType === "STAGED" ? "Confirm & Run Diagnostic Preview" : "Confirm & Run Analysis"}
            </button>
          </>
        }
      >
        <p className="text-xs leading-relaxed text-slate-600">
          You are about to {effectiveSourceType === "STAGED" ? "run a non-authoritative diagnostic preview for" : "run production Claim Analysis for"}{" "}
          <strong className="text-slate-900">
            {selectedClaimRef ?? selectedId}
          </strong>
          . {effectiveSourceType === "STAGED"
            ? "This preview is for a staged, unapproved claim and must not be used for production dispute decisions. Complete the A01 approval workflow and run analysis against the canonical dispute claim for an authoritative result."
            : "This generates and persists a new versioned analysis snapshot without modifying your original claim record."}
        </p>
      </Modal>
    </div>
  );
}
