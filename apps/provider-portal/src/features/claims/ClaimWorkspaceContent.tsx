import {
  Activity,
  ArrowLeft,
  Clock,
  FileText,
  History,
  Info,
  Loader2,
  Play,
  Scale,
} from "lucide-react";
import { EmptyState } from "../../components/common/EmptyState";
import { ErrorBanner } from "../../components/common/ErrorBanner";
import { StatusBadge } from "../../components/common/StatusBadge";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeDetailResponse,
  DisputeClaimResponse,
  SourceType,
  UnderpaymentAssessmentDetailResponse,
} from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import {
  classifyIntakeCategory,
  deriveClaimLifecycle,
  getAnomalyCohortClarity,
  getBusinessStatusMeta,
  getIntakeValidationDisplayMeta,
  resolveAnalysisCurrency,
  type DuplicateMatchTarget,
} from "../../utils/businessMapping";
import {
  formatDate,
  formatMoney,
  formatTimestamp,
  maskIdentifier,
} from "../../utils/format";
import { AnalysisResultsView } from "../claim-analysis/AnalysisResultsView";
import { UnderpaymentActionCard } from "../underpayment/UnderpaymentActionCard";
import { UnderpaymentAssessmentView } from "../underpayment/UnderpaymentAssessmentView";
import { ClaimLifecycleStepper } from "./ClaimLifecycleStepper";
import { IntakeValidationPanel } from "./IntakeValidationPanel";

export type WorkspaceTab =
  | "overview"
  | "intake-validation"
  | "financial-analysis"
  | "underpayment"
  | "analysis-history"
  | "dispute-documents";

export function WorkspaceSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading claim workspace"
      className="space-y-4 animate-pulse"
    >
      <div className="h-24 rounded-xl border border-slate-200 bg-white p-5" />
      <div className="h-28 rounded-xl border border-slate-200 bg-white p-4" />
      <div className="grid gap-4 md:grid-cols-3">
        <div className="h-44 rounded-xl border border-slate-200 bg-white p-5" />
        <div className="h-44 rounded-xl border border-slate-200 bg-white p-5" />
        <div className="h-44 rounded-xl border border-slate-200 bg-white p-5" />
      </div>
    </div>
  );
}

export function ClaimWorkspaceContent({
  sourceType,
  sourceId,
  staged,
  canonical,
  latestAnalysis,
  displayedAnalysis,
  historyItems,
  historyTotal,
  sessionDisputes = [],
  activeTab,
  loading = false,
  error = null,
  executing = false,
  actionError = null,
  historyError = null,
  snapshotError = null,
  duplicateMatches = {},
  maskSensitiveRefs = true,
  developerMode = false,
  latestAssessment = null,
  displayedAssessment = null,
  assessmentExecuting = false,
  assessmentError = null,
  canExecuteUnderpayment = true,
  canViewUnderpayment = true,
  onBack,
  onRetry,
  onTabChange,
  onRequestRunAnalysis,
  onSelectHistorySnapshot,
  onReturnToLatest,
  onOpenMatchingClaim,
  onExecuteUnderpayment,
  onClearAssessmentError,
  onSelectAssessmentSnapshot,
  onOpenAssessmentHistory,
  onOpenEvidence,
}: {
  sourceType: SourceType;
  sourceId: string;
  staged: ClaimIntakeDetailResponse | null;
  canonical: DisputeClaimResponse | null;
  latestAnalysis: ClaimAnalysisRecord | null;
  displayedAnalysis: ClaimAnalysisRecord | null;
  historyItems: ClaimAnalysisRecord[];
  historyTotal?: number;
  sessionDisputes?: SessionDisputeRecord[];
  activeTab: WorkspaceTab;
  loading?: boolean;
  error?: unknown;
  executing?: boolean;
  actionError?: unknown;
  historyError?: unknown;
  snapshotError?: unknown;
  duplicateMatches?: Record<string, DuplicateMatchTarget>;
  maskSensitiveRefs?: boolean;
  developerMode?: boolean;
  latestAssessment?: UnderpaymentAssessmentDetailResponse | null;
  displayedAssessment?: UnderpaymentAssessmentDetailResponse | null;
  assessmentExecuting?: boolean;
  assessmentError?: unknown;
  canExecuteUnderpayment?: boolean;
  canViewUnderpayment?: boolean;
  onBack: () => void;
  onRetry?: () => void;
  onTabChange: (tab: WorkspaceTab) => void;
  onRequestRunAnalysis: () => void;
  onSelectHistorySnapshot: (record: ClaimAnalysisRecord) => void;
  onReturnToLatest?: () => void;
  onOpenMatchingClaim?: (
    sourceType: SourceType,
    sourceId: string,
    disputeId?: string
  ) => void;
  onExecuteUnderpayment?: () => Promise<void> | void;
  onClearAssessmentError?: () => void;
  onSelectAssessmentSnapshot?: (assessment: UnderpaymentAssessmentDetailResponse) => void;
  onOpenAssessmentHistory?: () => void;
  onOpenEvidence?: () => void;
}) {
  if (loading) {
    return <WorkspaceSkeleton />;
  }

  if (error) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#1e4d8c] hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Return to All Claims
        </button>
        <ErrorBanner
          error={error}
          title="Unable to load Claim Workspace"
          onRetry={onRetry}
        />
      </div>
    );
  }

  if (!staged && !canonical) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#1e4d8c] hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Return to All Claims
        </button>
        <EmptyState
          title="Claim record unavailable"
          description="No staged intake or canonical dispute claim record was returned for this target."
        />
      </div>
    );
  }

  const claimRef =
    staged?.source_claim_id ??
    canonical?.claim_number ??
    (developerMode ? maskIdentifier(sourceId, maskSensitiveRefs) : "Claim Record");
  const sourceSystem =
    staged?.source_system ?? canonical?.source_system ?? "Unspecified";
  const claimStatus = staged?.claim_status ?? canonical?.claim_status ?? null;
  const currency =
    staged?.currency ??
    canonical?.currency ??
    (latestAnalysis ? resolveAnalysisCurrency(latestAnalysis).currency : null);

  const intakeCategory = classifyIntakeCategory({
    sourceType,
    staged,
    canonical,
  });
  const lifecycleStages = deriveClaimLifecycle({
    sourceType,
    staged,
    canonical,
    latestAnalysis,
    latestAssessment,
    assessmentExecuting,
  });

  const valMeta = staged
    ? getIntakeValidationDisplayMeta(staged.intake_status, staged.reference_status)
    : null;
  const isDuplicateReview =
    staged?.intake_status === "DUPLICATE_REVIEW" ||
    Boolean((staged?.duplicate_result as Record<string, unknown> | null)?.is_duplicate);

  const linkedDisputeId = staged?.linked_dispute_id ?? canonical?.dispute_id ?? null;
  const linkedDisputeClaimId =
    staged?.linked_dispute_claim_id ?? canonical?.dispute_claim_id ?? null;
  const matchedSessionDispute = linkedDisputeId
    ? sessionDisputes.find((d) => d.disputeId === linkedDisputeId) ?? null
    : null;

  const isViewingHistorical =
    displayedAnalysis !== null &&
    latestAnalysis !== null &&
    displayedAnalysis.analysis_id !== latestAnalysis.analysis_id;

  const formatEntityDisplay = (
    rawUuidOrRef: string | null | undefined,
    resolvedLabel: string,
    missingLabel: string
  ) => {
    if (!rawUuidOrRef) return missingLabel;
    if (developerMode) {
      return maskIdentifier(rawUuidOrRef, maskSensitiveRefs);
    }
    return resolvedLabel;
  };

  const serviceLines = staged?.lines ?? canonical?.lines ?? [];
  const totalVersions = historyTotal ?? historyItems.length;

  const tabs: { key: WorkspaceTab; label: string }[] = [
    { key: "overview", label: "Overview" },
    { key: "intake-validation", label: "Intake & Validation" },
    { key: "financial-analysis", label: "Financial Analysis" },
    { key: "underpayment", label: "Underpayment (A03)" },
    {
      key: "analysis-history",
      label: `Analysis History${totalVersions > 0 ? ` (${totalVersions})` : ""}`,
    },
    { key: "dispute-documents", label: "Dispute & Documents" },
  ];

  return (
    <div className="space-y-5">
      {/* A. Workspace Header */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#1e4d8c] hover:underline"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Return to All Claims
            </button>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-[#16325b]">
                Claim {claimRef}
              </h1>
              <StatusBadge value={sourceType} />
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
                Source: {sourceSystem}
              </span>
              {claimStatus && <StatusBadge value={claimStatus} />}
              {valMeta && staged?.intake_status !== "DUPLICATE_REVIEW" && (
                <StatusBadge value={valMeta.value} tone={valMeta.tone}>
                  {valMeta.label}
                </StatusBadge>
              )}
              {isDuplicateReview && (
                <StatusBadge value="DUPLICATE_REVIEW" />
              )}
              {latestAnalysis ? (
                <StatusBadge value={latestAnalysis.analysis_status} />
              ) : (
                <StatusBadge value="NOT_ANALYZED" tone="slate">
                  No A02 Analysis Yet
                </StatusBadge>
              )}
              <StatusBadge
                value={linkedDisputeId ? "LINKED" : "PRE_DISPUTE"}
                tone={linkedDisputeId ? "indigo" : "slate"}
              >
                {linkedDisputeId ? "Linked to Dispute" : "Pre-Dispute Claim"}
              </StatusBadge>
            </div>
            {developerMode && (
              <div className="font-mono text-[11px] text-slate-500">
                {sourceType === "STAGED" ? "intake_id" : "dispute_claim_id"}:{" "}
                {sourceId}
                {linkedDisputeId ? ` · dispute_id: ${linkedDisputeId}` : ""}
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {onOpenEvidence && <button type="button" onClick={onOpenEvidence} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"><FileText className="h-3.5 w-3.5"/>Evidence Center</button>}
            <button
              type="button"
              disabled={!intakeCategory.a02Eligible || executing}
              title={
                !intakeCategory.a02Eligible
                  ? staged?.a02_ineligible_reason ??
                  "Resolve intake validation or entity reference failures before running A02 analysis."
                  : undefined
              }
              onClick={onRequestRunAnalysis}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {executing ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Running Analysis...
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5" />
                  Run Analysis
                </>
              )}
            </button>
          </div>
        </div>

        {!intakeCategory.a02Eligible && staged && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900">
            <span>
              <strong>Claim Analysis (A02) Unavailable:</strong>{" "}
              {staged.a02_ineligible_reason ?? intakeCategory.explanation}
            </span>
            <button
              type="button"
              onClick={() => onTabChange("intake-validation")}
              className="rounded-md border border-rose-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-rose-900 hover:bg-rose-100"
            >
              Review Validation Findings
            </button>
          </div>
        )}

        <ErrorBanner
          error={actionError}
          title="Unable to execute A02 Claim Analysis"
        />
      </section>

      {/* Visual Claim Lifecycle */}
      <ClaimLifecycleStepper stages={lifecycleStages} />

      {/* Workspace Navigation Tabs */}
      <div
        role="tablist"
        aria-label="Claim Workspace Sections"
        className="flex flex-wrap gap-1 border-b border-slate-200"
      >
        {tabs.map((t) => (
          <button
            key={t.key}
            role="tab"
            type="button"
            aria-selected={activeTab === t.key}
            onClick={() => onTabChange(t.key)}
            className={`border-b-2 px-4 py-2.5 text-xs font-semibold transition ${activeTab === t.key
              ? "border-[#16325b] text-[#16325b]"
              : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* B. Overview Tab */}
      {activeTab === "overview" && (
        <div className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {/* Claim & Dates Card */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
              <div className="font-semibold text-slate-900">
                Claim Summary &amp; Dates
              </div>
              <dl className="mt-3 space-y-2">
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Claim Reference</dt>
                  <dd className="font-semibold text-slate-900">{claimRef}</dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Source System</dt>
                  <dd className="text-slate-800">{sourceSystem}</dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Claim Type</dt>
                  <dd className="text-slate-800">
                    {staged?.claim_type ?? canonical?.claim_type ?? "Not Specified"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Claim Created</dt>
                  <dd className="text-slate-800">
                    {formatDate(
                      staged?.claim_created_date ?? canonical?.claim_created_date
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Received Date</dt>
                  <dd className="text-slate-800">
                    {formatTimestamp(
                      staged?.claim_received_date ?? canonical?.claim_received_date
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Service Date</dt>
                  <dd className="text-slate-800">
                    {formatDate(
                      staged?.date_of_service ??
                      staged?.lines[0]?.service_date ??
                      canonical?.lines[0]?.service_date
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Service Lines</dt>
                  <dd className="font-semibold text-slate-900">
                    {serviceLines.length} line{serviceLines.length === 1 ? "" : "s"}
                  </dd>
                </div>
              </dl>
            </div>

            {/* Entities & Dispute Association Card */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
              <div className="font-semibold text-slate-900">
                Patient, Provider &amp; Payer Entities
              </div>
              <dl className="mt-3 space-y-2">
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Patient</dt>
                  <dd className="font-medium text-slate-800">
                    {staged
                      ? formatEntityDisplay(
                        staged.patient_id,
                        staged.reference_summary?.patient_status === "RESOLVED"
                          ? "Resolved Patient Record"
                          : "Patient Linked",
                        "Not Resolved"
                      )
                      : canonical?.patient_reference ??
                      formatEntityDisplay(
                        canonical?.patient_id,
                        "Resolved Patient Record",
                        "Not Supplied"
                      )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Provider</dt>
                  <dd className="font-medium text-slate-800">
                    {staged
                      ? formatEntityDisplay(
                        staged.provider_organization_id,
                        "Resolved Provider Organization",
                        "Not Resolved"
                      )
                      : "Dispute Provider Organization"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Payer / Insurer</dt>
                  <dd className="font-medium text-slate-800">
                    {staged
                      ? formatEntityDisplay(
                        staged.payer_organization_id,
                        "Resolved Payer Organization",
                        "Not Resolved"
                      )
                      : canonical?.payer_claim_identifier
                        ? `Payer Claim: ${canonical.payer_claim_identifier}`
                        : "Dispute Payer Organization"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2 border-t border-slate-100 pt-2">
                  <dt className="text-slate-500">Intake Status</dt>
                  <dd>
                    <StatusBadge value={intakeCategory.key} tone={intakeCategory.tone}>
                      {intakeCategory.label}
                    </StatusBadge>
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Dispute Link</dt>
                  <dd className="font-medium text-slate-800">
                    {linkedDisputeId
                      ? developerMode
                        ? maskIdentifier(linkedDisputeId, maskSensitiveRefs)
                        : "Linked to Dispute"
                      : "Pre-Dispute Claim (No Dispute Created)"}
                  </dd>
                </div>
              </dl>
            </div>

            {/* Header Financial & Latest Analysis Status Card */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
              <div className="font-semibold text-slate-900">
                Header Financial &amp; Analysis Summary
              </div>
              <dl className="mt-3 space-y-2">
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Header Billed</dt>
                  <dd className="font-semibold text-slate-900">
                    {formatMoney(
                      staged?.billed_amount ?? canonical?.billed_amount,
                      currency
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Header Allowed</dt>
                  <dd className="text-slate-800">
                    {formatMoney(
                      staged?.allowed_amount ?? canonical?.allowed_amount,
                      currency
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Header Paid</dt>
                  <dd className="text-slate-800">
                    {formatMoney(
                      staged?.paid_amount ?? canonical?.paid_amount,
                      currency
                    )}
                  </dd>
                </div>
                <div className="flex justify-between gap-2 border-t border-slate-100 pt-2">
                  <dt className="text-slate-500">Latest A02 Analysis</dt>
                  <dd>
                    {latestAnalysis ? (
                      <StatusBadge value={latestAnalysis.analysis_status} />
                    ) : (
                      <span className="text-slate-500">Not Executed</span>
                    )}
                  </dd>
                </div>
                {latestAnalysis && (
                  <>
                    <div className="flex justify-between gap-2">
                      <dt className="text-slate-500">Latest Version</dt>
                      <dd className="font-semibold text-slate-900">
                        Version {latestAnalysis.analysis_version}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-slate-500">Run Timestamp</dt>
                      <dd className="text-slate-700">
                        {formatTimestamp(latestAnalysis.created_at)}
                      </dd>
                    </div>
                  </>
                )}
              </dl>
              {intakeCategory.hasMissingFinancialInfo && (
                <p className="mt-3 rounded border border-slate-200 bg-slate-50 p-2 text-[11px] text-slate-600">
                  {intakeCategory.missingFinancialNote}
                </p>
              )}
            </div>
          </div>

          {/* Service Lines Preview Table */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                Service Lines ({serviceLines.length})
              </h2>
              <span className="text-slate-500">
                Values shown verbatim from backend intake/dispute records
              </span>
            </div>
            {serviceLines.length === 0 ? (
              <EmptyState
                title="No service lines recorded"
                description="This claim record currently contains zero service line items."
              />
            ) : staged ? (
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200">
                  <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Line</th>
                      <th className="px-3 py-2">Procedure Code</th>
                      <th className="px-3 py-2">Description</th>
                      <th className="px-3 py-2">Service Date</th>
                      <th className="px-3 py-2">Units</th>
                      <th className="px-3 py-2">Source Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {staged.lines.map((line) => (
                      <tr key={line.intake_line_id}>
                        <td className="px-3 py-2 font-medium">#{line.line_number}</td>
                        <td className="px-3 py-2 font-semibold text-slate-900">
                          {line.service_code ?? "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {line.description ?? "—"}
                        </td>
                        <td className="px-3 py-2">{formatDate(line.service_date)}</td>
                        <td className="px-3 py-2">{line.units ?? "—"}</td>
                        <td className="px-3 py-2 font-medium">
                          {formatMoney(
                            line.source_net_amount,
                            line.currency ?? currency
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : canonical ? (
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200">
                  <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Line</th>
                      <th className="px-3 py-2">Procedure Code</th>
                      <th className="px-3 py-2">Description</th>
                      <th className="px-3 py-2">POS</th>
                      <th className="px-3 py-2">Billed</th>
                      <th className="px-3 py-2">Allowed</th>
                      <th className="px-3 py-2">Paid</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {canonical.lines.map((line) => (
                      <tr key={line.line_item_id}>
                        <td className="px-3 py-2 font-medium">#{line.line_number}</td>
                        <td className="px-3 py-2 font-semibold text-slate-900">
                          {line.service_code ?? "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {line.service_description ?? "—"}
                        </td>
                        <td className="px-3 py-2">{line.place_of_service ?? "—"}</td>
                        <td className="px-3 py-2 font-medium">
                          {formatMoney(line.billed_amount, line.currency ?? currency)}
                        </td>
                        <td className="px-3 py-2">
                          {formatMoney(line.allowed_amount, line.currency ?? currency)}
                        </td>
                        <td className="px-3 py-2">
                          {formatMoney(line.paid_amount, line.currency ?? currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </section>

          <UnderpaymentActionCard
            analysis={displayedAnalysis ?? latestAnalysis}
            latestAssessment={displayedAssessment ?? latestAssessment ?? null}
            executing={assessmentExecuting}
            canExecute={canExecuteUnderpayment}
            canView={canViewUnderpayment}
            maskSensitiveRefs={maskSensitiveRefs}
            developerMode={developerMode}
            onExecute={onExecuteUnderpayment ?? (() => {})}
            onViewAssessment={(assessment) => {
              onSelectAssessmentSnapshot?.(assessment);
              onTabChange("underpayment");
            }}
            onOpenHistory={onOpenAssessmentHistory}
            error={assessmentError}
            onClearError={onClearAssessmentError}
          />
        </div>
      )}

      {/* C. Intake & Validation Tab */}
      {activeTab === "intake-validation" && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-slate-900">
              Intake &amp; Validation Results
            </h2>
            <StatusBadge value={intakeCategory.key} tone={intakeCategory.tone}>
              {intakeCategory.label}
            </StatusBadge>
          </div>
          {staged ? (
            <IntakeValidationPanel
              staged={staged}
              developerMode={developerMode}
              maskSensitiveRefs={maskSensitiveRefs}
              duplicateMatches={duplicateMatches}
              onOpenMatchingClaim={onOpenMatchingClaim}
            />
          ) : (
            <div className="mt-4 space-y-3">
              <div className="rounded-lg border border-indigo-200 bg-indigo-50/60 p-4 text-indigo-950">
                <div className="font-semibold">
                  Canonical Dispute Claim (Option A Intake Passed)
                </div>
                <p className="mt-1">
                  Canonical dispute claims are persisted into the dispute ledger only
                  after passing A01 business validation, entity reference resolution,
                  and dispute-provider alignment checks.
                </p>
              </div>
              {intakeCategory.hasMissingFinancialInfo && (
                <div className="rounded-lg border border-sky-200 bg-sky-50 p-3 text-sky-900">
                  <strong>Financial Completeness Notice:</strong>{" "}
                  {intakeCategory.missingFinancialNote}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* D. Financial Analysis Tab */}
      {activeTab === "financial-analysis" && (
        <div className="space-y-4">
          <ErrorBanner
            error={snapshotError}
            title="Showing the saved history record; the selected snapshot could not be refreshed"
            developerMode={developerMode}
          />

          {isViewingHistorical && displayedAnalysis && latestAnalysis && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-xs text-indigo-950">
              <div className="flex items-center gap-2">
                <Clock className="h-4 w-4 text-indigo-600" />
                <span>
                  Viewing immutable historical snapshot{" "}
                  <strong>Version {displayedAnalysis.analysis_version}</strong>{" "}
                  (latest is Version {latestAnalysis.analysis_version}).
                </span>
              </div>
              {onReturnToLatest && (
                <button
                  type="button"
                  onClick={onReturnToLatest}
                  className="rounded-md border border-indigo-300 bg-white px-3 py-1 font-semibold text-indigo-900 hover:bg-indigo-100"
                >
                  Switch to Latest Version
                </button>
              )}
            </div>
          )}

          {executing && (
            <div className="flex items-center gap-2.5 rounded-xl border border-[#1e4d8c]/30 bg-blue-50 px-4 py-3 text-xs font-medium text-[#16325b]">
              <Loader2 className="h-4 w-4 animate-spin" />
              Running deterministic financial, consistency, remittance, segmentation,
              and anomaly analysis...
            </div>
          )}

          {displayedAnalysis ? (
            <>
              <AnalysisResultsView
                record={displayedAnalysis}
                claimReferenceLabel={claimRef}
                maskSensitiveRefs={maskSensitiveRefs}
                developerMode={developerMode}
              />
              <UnderpaymentActionCard
                analysis={displayedAnalysis}
                latestAssessment={displayedAssessment ?? latestAssessment ?? null}
                executing={assessmentExecuting}
                canExecute={canExecuteUnderpayment}
                canView={canViewUnderpayment}
                maskSensitiveRefs={maskSensitiveRefs}
                developerMode={developerMode}
                onExecute={onExecuteUnderpayment ?? (() => {})}
                onViewAssessment={(assessment) => {
                  onSelectAssessmentSnapshot?.(assessment);
                  onTabChange("underpayment");
                }}
                onOpenHistory={onOpenAssessmentHistory}
                error={assessmentError}
                onClearError={onClearAssessmentError}
              />
            </>
          ) : (
            <EmptyState
              title="No A02 Claim Analysis executed yet"
              description={
                intakeCategory.a02Eligible
                  ? "A02 analysis never runs automatically when opening a claim. Click Run Analysis to generate Version 1."
                  : staged?.a02_ineligible_reason ??
                  "This staged claim has intake validation errors that must be resolved before running A02 analysis."
              }
              action={
                intakeCategory.a02Eligible ? (
                  <button
                    type="button"
                    disabled={executing}
                    onClick={onRequestRunAnalysis}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#16325b] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1e4d8c] disabled:opacity-50"
                  >
                    <Activity className="h-3.5 w-3.5" />
                    Run Analysis
                  </button>
                ) : undefined
              }
            />
          )}
        </div>
      )}

      {/* Underpayment Detection (A03) Tab */}
      {activeTab === "underpayment" && (
        <div className="space-y-5">
          <UnderpaymentActionCard
            analysis={displayedAnalysis ?? latestAnalysis}
            latestAssessment={displayedAssessment ?? latestAssessment ?? null}
            executing={assessmentExecuting}
            canExecute={canExecuteUnderpayment}
            canView={canViewUnderpayment}
            maskSensitiveRefs={maskSensitiveRefs}
            developerMode={developerMode}
            onExecute={onExecuteUnderpayment ?? (() => {})}
            onViewAssessment={(assessment) => onSelectAssessmentSnapshot?.(assessment)}
            onOpenHistory={onOpenAssessmentHistory}
            error={assessmentError}
            onClearError={onClearAssessmentError}
          />

          {(displayedAssessment ?? latestAssessment) ? (
            <UnderpaymentAssessmentView
              assessment={(displayedAssessment ?? latestAssessment)!}
              maskSensitiveRefs={maskSensitiveRefs}
              developerMode={developerMode}
              onOpenHistory={onOpenAssessmentHistory}
            />
          ) : (
            <EmptyState
              title="No underpayment assessment executed yet"
              description="A03 evaluates potential contractual underpayments against the completed A02 analysis snapshot. Click 'Assess Underpayment (A03)' above to run."
            />
          )}
        </div>
      )}

      {/* E. Analysis History Tab */}
      {activeTab === "analysis-history" && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Immutable Analysis Version History
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Historical versions remain immutable and are never overwritten when new
                analysis versions are executed.
              </p>
            </div>
            <button
              type="button"
              disabled={!intakeCategory.a02Eligible || executing}
              onClick={onRequestRunAnalysis}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              Run New Version
            </button>
          </div>

          <ErrorBanner
            error={historyError}
            title="Unable to load analysis history"
          />

          {historyItems.length === 0 ? (
            <EmptyState
              title="No analyses recorded for this claim"
              description={
                intakeCategory.a02Eligible
                  ? "Click Run Analysis to create Version 1 for this claim."
                  : "Resolve intake validation or reference issues first before running A02 analysis."
              }
            />
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-left font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Version</th>
                    <th className="px-3 py-2">Execution Timestamp</th>
                    <th className="px-3 py-2">Outcome</th>
                    <th className="px-3 py-2">Financial Completeness</th>
                    <th className="px-3 py-2">Anomaly Evaluation</th>
                    <th className="px-3 py-2">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {historyItems.map((h) => {
                    const clarity = h.anomaly
                      ? getAnomalyCohortClarity(h.anomaly)
                      : null;
                    return (
                      <tr key={h.analysis_id} className="hover:bg-slate-50">
                        <td className="px-3 py-2 font-semibold">
                          Version {h.analysis_version}{" "}
                          {h.is_latest && (
                            <StatusBadge value="LATEST" tone="indigo">
                              Latest
                            </StatusBadge>
                          )}
                        </td>
                        <td className="px-3 py-2 text-slate-600">
                          {formatTimestamp(h.created_at)}
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge value={h.analysis_status} />
                        </td>
                        <td className="px-3 py-2">
                          {h.financial ? (
                            <StatusBadge value={h.financial.data_completeness} />
                          ) : (
                            <span className="text-slate-400">Unavailable</span>
                          )}
                        </td>
                        <td className="px-3 py-2">
                          {h.anomaly && clarity ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <StatusBadge
                                value={
                                  clarity.isEvaluated
                                    ? h.anomaly.severity
                                    : "NOT_EVALUATED"
                                }
                              />
                              <span className="text-[11px] text-slate-600">
                                {clarity.isEvaluated &&
                                  h.anomaly.anomaly_score !== null
                                  ? `Relative Score ${h.anomaly.anomaly_score.toFixed(2)}`
                                  : "Not Evaluated (NULL)"}
                              </span>
                              <span className="text-[11px] text-slate-600">
                                {clarity.decisionLabel}
                              </span>
                            </div>
                          ) : (
                            <span className="text-slate-400">Unavailable</span>
                          )}
                        </td>
                        <td className="px-3 py-2">
                          <button
                            type="button"
                            onClick={() => onSelectHistorySnapshot(h)}
                            className="inline-flex items-center gap-1 font-semibold text-[#1e4d8c] hover:underline"
                          >
                            <History className="h-3.5 w-3.5" />
                            Open Snapshot
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* F. Dispute & Documents Tab */}
      {activeTab === "dispute-documents" && (
        <div className="grid gap-5 md:grid-cols-2">
          <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
            <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2">
                <Scale className="h-4 w-4 text-[#16325b]" />
                <h2 className="text-sm font-semibold text-slate-900">
                  Dispute Association
                </h2>
              </div>
              <StatusBadge
                value={linkedDisputeId ? "LINKED" : "PRE_DISPUTE"}
                tone={linkedDisputeId ? "indigo" : "slate"}
              >
                {linkedDisputeId ? "Linked to Dispute" : "Pre-Dispute Stage"}
              </StatusBadge>
            </div>

            {linkedDisputeId ? (
              <dl className="mt-4 space-y-2.5">
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Association Mode</dt>
                  <dd className="font-semibold text-slate-900">
                    {sourceType === "CANONICAL"
                      ? getBusinessStatusMeta("CANONICAL").label
                      : "Staged Claim Linked to Dispute"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Dispute Status</dt>
                  <dd className="font-medium text-slate-800">
                    Associated with an active Provider Pre-IDR dispute
                  </dd>
                </div>
                {canonical?.payer_claim_identifier && (
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Payer Claim Reference</dt>
                    <dd className="font-medium text-slate-800">
                      {canonical.payer_claim_identifier}
                    </dd>
                  </div>
                )}
                {matchedSessionDispute && (
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Loaded Claims in Dispute</dt>
                    <dd className="font-medium text-slate-800">
                      {matchedSessionDispute.claims.length} claim(s)
                    </dd>
                  </div>
                )}
                {developerMode && (
                  <>
                    <div className="flex justify-between gap-2 border-t border-slate-100 pt-2 font-mono text-[11px]">
                      <dt className="text-slate-500">dispute_id</dt>
                      <dd className="text-slate-800">{linkedDisputeId}</dd>
                    </div>
                    {linkedDisputeClaimId && (
                      <div className="flex justify-between gap-2 font-mono text-[11px]">
                        <dt className="text-slate-500">dispute_claim_id</dt>
                        <dd className="text-slate-800">{linkedDisputeClaimId}</dd>
                      </div>
                    )}
                  </>
                )}
              </dl>
            ) : (
              <div className="mt-4 space-y-2">
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                  <div className="font-semibold text-slate-900">
                    No Dispute Created Yet (Pre-Dispute Claim)
                  </div>
                  <p className="mt-1 leading-relaxed text-slate-600">
                    This claim is currently staged under Option B without a formal
                    dispute link. Staged claims can be validated and analyzed via A02
                    prior to creating or linking a dispute.
                  </p>
                </div>
              </div>
            )}
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-xs">
            <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-[#16325b]" />
                <h2 className="text-sm font-semibold text-slate-900">
                  Documents &amp; Attachments
                </h2>
              </div>
              <StatusBadge value="NOT_AVAILABLE" tone="slate">
                No Document API
              </StatusBadge>
            </div>
            <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-slate-700">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
              <div>
                <div className="font-semibold text-slate-900">
                  Document Workflow Not Exposed in Backend API
                </div>
                <p className="mt-1 leading-relaxed text-slate-600">
                  The current A01/A02 backend services do not expose claim document
                  attachment or upload endpoints. No placeholder or mock document records
                  are displayed.
                </p>
              </div>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
