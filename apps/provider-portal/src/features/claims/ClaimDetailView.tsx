import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../../auth/AuthContext";
import { Modal } from "../../components/common/Modal";
import { analysisService } from "../../services/analysisService";
import { ApiError } from "../../services/api/client";
import { claimService } from "../../services/claimService";
import { disputeService } from "../../services/disputeService";
import { underpaymentService } from "../../services/underpaymentService";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeDetailResponse,
  DisputeClaimResponse,
  SourceType,
  UnderpaymentAssessmentDetailResponse,
} from "../../types/providerPreidr";
import type { SessionDisputeRecord } from "../../types/ui";
import type { EvidenceNavigationContext } from "../../types/evidence";
import type { DuplicateMatchTarget } from "../../utils/businessMapping";
import { UnderpaymentHistoryDrawer } from "../underpayment/UnderpaymentHistoryDrawer";
import {
  ClaimWorkspaceContent,
  type WorkspaceTab,
} from "./ClaimWorkspaceContent";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function ClaimDetailView({
  sourceType,
  sourceId,
  disputeId,
  maskSensitiveRefs,
  developerMode = false,
  confirmBeforeAnalysis = true,
  sessionDisputes = [],
  onBack,
  onOpenClaim,
  onAnalysisCompleted,
  onOpenEvidence,
  initialTab = "overview",
}: {
  sourceType: SourceType;
  sourceId: string;
  disputeId?: string | null;
  maskSensitiveRefs: boolean;
  developerMode?: boolean;
  confirmBeforeAnalysis?: boolean;
  sessionDisputes?: SessionDisputeRecord[];
  onBack: () => void;
  onOpenClaim?: (
    nextSourceType: SourceType,
    nextSourceId: string,
    nextDisputeId?: string
  ) => void;
  onAnalysisCompleted?: (record: ClaimAnalysisRecord, claimRef: string) => void;
  onOpenEvidence?: (context: Extract<EvidenceNavigationContext, { kind: "claim" }>) => void;
  initialTab?: WorkspaceTab;
}) {
  const { user } = useAuth();
  const canExecuteUnderpayment = !user || user.permissions.includes("underpayment:execute");
  const canViewUnderpayment = !user || user.permissions.includes("underpayment:view");

  const [activeTab, setActiveTab] = useState<WorkspaceTab>("overview");
  const [staged, setStaged] = useState<ClaimIntakeDetailResponse | null>(null);
  const [canonical, setCanonical] = useState<DisputeClaimResponse | null>(null);
  const [latestAnalysis, setLatestAnalysis] =
    useState<ClaimAnalysisRecord | null>(null);
  const [displayedAnalysis, setDisplayedAnalysis] =
    useState<ClaimAnalysisRecord | null>(null);
  const [latestAssessment, setLatestAssessment] =
    useState<UnderpaymentAssessmentDetailResponse | null>(null);
  const [displayedAssessment, setDisplayedAssessment] =
    useState<UnderpaymentAssessmentDetailResponse | null>(null);
  const [assessmentExecuting, setAssessmentExecuting] = useState(false);
  const [assessmentError, setAssessmentError] = useState<unknown>(null);
  const [historyDrawerOpen, setHistoryDrawerOpen] = useState(false);

  const [historyItems, setHistoryItems] = useState<ClaimAnalysisRecord[]>([]);
  const [historyTotal, setHistoryTotal] = useState<number>(0);
  const [duplicateMatches, setDuplicateMatches] = useState<
    Record<string, DuplicateMatchTarget>
  >({});

  const sessionDisputesRef = useRef(sessionDisputes);
  sessionDisputesRef.current = sessionDisputes;

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [historyError, setHistoryError] = useState<unknown>(null);

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setError(null);
    setHistoryError(null);
    setActionError(null);
    try {
      if (sourceType === "STAGED") {
        const [claimRes, latestRes, histRes] = await Promise.allSettled([
          claimService.getStagedClaim(sourceId),
          analysisService.getLatestStagedAnalysis(sourceId),
          analysisService.listStagedHistory(sourceId, { limit: 50, offset: 0 }),
        ]);

        if (claimRes.status === "rejected") {
          throw claimRes.reason;
        }
        setStaged(claimRes.value);
        setCanonical(null);
        setDuplicateMatches({});

        // Resolve duplicate match targets strictly via existing read endpoints
        const rawCandidates = (
          claimRes.value.duplicate_result as { candidates?: unknown } | null
        )?.candidates;
        if (Array.isArray(rawCandidates) && rawCandidates.length > 0) {
          const uniqueKeys = Array.from(
            new Set(
              rawCandidates
                .map((c) =>
                  c && typeof c === "object"
                    ? String(
                      (c as { existing_claim_id?: unknown; candidate_id?: unknown })
                        .existing_claim_id ??
                      (c as { candidate_id?: unknown }).candidate_id ??
                      ""
                    ).trim()
                    : ""
                )
                .filter(Boolean)
            )
          );

          const resolvedEntries = await Promise.all(
            uniqueKeys.map(async (key): Promise<[string, DuplicateMatchTarget]> => {
              const canonMatch = sessionDisputesRef.current
                .flatMap((d) => d.claims)
                .find((c) => c.claim_number === key || c.dispute_claim_id === key);
              if (canonMatch) {
                return [
                  key,
                  {
                    candidateKey: key,
                    claimReference: canonMatch.claim_number,
                    retrievable: true,
                    sourceType: "CANONICAL",
                    sourceId: canonMatch.dispute_claim_id,
                    disputeId: canonMatch.dispute_id,
                  },
                ];
              }

              try {
                const listed = await claimService.listStagedClaims({
                  source_claim_id: key,
                  limit: 20,
                  offset: 0,
                });
                const otherMatches = listed.items
                  .filter((item) => item.intake_id !== claimRes.value.intake_id)
                  .sort(
                    (a, b) =>
                      new Date(a.created_at).getTime() -
                      new Date(b.created_at).getTime()
                  );
                if (otherMatches.length > 0) {
                  const chosen = otherMatches[0];
                  return [
                    key,
                    {
                      candidateKey: key,
                      claimReference: chosen.source_claim_id,
                      retrievable: true,
                      sourceType: "STAGED",
                      sourceId: chosen.intake_id,
                      intakeStatus: chosen.intake_status,
                    },
                  ];
                }

                if (UUID_REGEX.test(key) && key !== claimRes.value.intake_id) {
                  const byId = await claimService.getStagedClaim(key);
                  return [
                    key,
                    {
                      candidateKey: key,
                      claimReference: byId.source_claim_id,
                      retrievable: true,
                      sourceType: "STAGED",
                      sourceId: byId.intake_id,
                      intakeStatus: byId.intake_status,
                    },
                  ];
                }
              } catch {
                // Non-retrievable via current read APIs; handled honestly below
              }

              return [
                key,
                {
                  candidateKey: key,
                  claimReference: key,
                  retrievable: false,
                  unavailableReason:
                    "Matching claim cannot be retrieved via existing staged read endpoints (or is in a canonical dispute without loaded dispute context).",
                },
              ];
            })
          );

          setDuplicateMatches(Object.fromEntries(resolvedEntries));
        }

        if (histRes.status === "fulfilled") {
          setHistoryItems(histRes.value.items);
          setHistoryTotal(histRes.value.total);
        } else {
          setHistoryItems([]);
          setHistoryTotal(0);
          setHistoryError(histRes.reason);
        }

        let effectiveAnalysis: ClaimAnalysisRecord | null = null;
        if (latestRes.status === "fulfilled") {
          setLatestAnalysis(latestRes.value);
          setDisplayedAnalysis(latestRes.value);
          effectiveAnalysis = latestRes.value;
        } else if (
          latestRes.reason instanceof ApiError &&
          latestRes.reason.status === 404
        ) {
          setLatestAnalysis(null);
          setDisplayedAnalysis(null);
        } else {
          const histLatest =
            histRes.status === "fulfilled"
              ? histRes.value.items.find((i) => i.is_latest) ??
              histRes.value.items[0] ??
              null
              : null;
          setLatestAnalysis(histLatest);
          setDisplayedAnalysis(histLatest);
          effectiveAnalysis = histLatest;
        }

        if (effectiveAnalysis && effectiveAnalysis.analysis_status === "COMPLETED") {
          try {
            const assess = await underpaymentService.getLatestAssessment(effectiveAnalysis.analysis_id);
            setLatestAssessment(assess);
            setDisplayedAssessment(assess);
          } catch {
            setLatestAssessment(null);
            setDisplayedAssessment(null);
          }
        } else {
          setLatestAssessment(null);
          setDisplayedAssessment(null);
        }
      } else {
        if (!disputeId) {
          throw new Error(
            "Dispute context is required to open this canonical dispute claim workspace."
          );
        }
        const [claimRes, latestRes, histRes] = await Promise.allSettled([
          disputeService.getDisputeClaim(disputeId, sourceId),
          analysisService.getLatestCanonicalAnalysis(sourceId),
          analysisService.listCanonicalHistory(sourceId, { limit: 50, offset: 0 }),
        ]);

        if (claimRes.status === "rejected") {
          throw claimRes.reason;
        }
        setCanonical(claimRes.value);
        setStaged(null);
        setDuplicateMatches({});

        if (histRes.status === "fulfilled") {
          setHistoryItems(histRes.value.items);
          setHistoryTotal(histRes.value.total);
        } else {
          setHistoryItems([]);
          setHistoryTotal(0);
          setHistoryError(histRes.reason);
        }

        let effectiveAnalysis: ClaimAnalysisRecord | null = null;
        if (latestRes.status === "fulfilled") {
          setLatestAnalysis(latestRes.value);
          setDisplayedAnalysis(latestRes.value);
          effectiveAnalysis = latestRes.value;
        } else if (
          latestRes.reason instanceof ApiError &&
          latestRes.reason.status === 404
        ) {
          setLatestAnalysis(null);
          setDisplayedAnalysis(null);
        } else {
          const histLatest =
            histRes.status === "fulfilled"
              ? histRes.value.items.find((i) => i.is_latest) ??
              histRes.value.items[0] ??
              null
              : null;
          setLatestAnalysis(histLatest);
          setDisplayedAnalysis(histLatest);
          effectiveAnalysis = histLatest;
        }

        if (effectiveAnalysis && effectiveAnalysis.analysis_status === "COMPLETED") {
          try {
            const assess = await underpaymentService.getLatestAssessment(effectiveAnalysis.analysis_id);
            setLatestAssessment(assess);
            setDisplayedAssessment(assess);
          } catch {
            setLatestAssessment(null);
            setDisplayedAssessment(null);
          }
        } else {
          setLatestAssessment(null);
          setDisplayedAssessment(null);
        }
      }
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [sourceType, sourceId, disputeId]);

  useEffect(() => {
    setActiveTab(initialTab);
    void loadWorkspace();
  }, [initialTab, loadWorkspace]);

  const claimRef =
    staged?.source_claim_id ?? canonical?.claim_number ?? sourceId;
  const a02Eligible =
    sourceType === "CANONICAL" ||
    (staged !== null &&
      (staged.a02_eligible !== undefined
        ? staged.a02_eligible
        : staged.intake_status !== "REFERENCE_FAILED" &&
        staged.intake_status !== "VALIDATION_FAILED"));

  async function executeAnalysis() {
    if (executing || !a02Eligible) return;
    setConfirmOpen(false);
    setExecuting(true);
    setActionError(null);
    try {
      const created =
        sourceType === "STAGED"
          ? await analysisService.runStagedAnalysis(sourceId)
          : await analysisService.runCanonicalAnalysis(sourceId);
      setLatestAnalysis(created);
      setDisplayedAnalysis(created);
      setLatestAssessment(null);
      setDisplayedAssessment(null);
      setActiveTab("financial-analysis");

      const refreshedHist =
        sourceType === "STAGED"
          ? await analysisService
            .listStagedHistory(sourceId, { limit: 50, offset: 0 })
            .catch(() => null)
          : await analysisService
            .listCanonicalHistory(sourceId, { limit: 50, offset: 0 })
            .catch(() => null);
      if (refreshedHist) {
        setHistoryItems(refreshedHist.items);
        setHistoryTotal(refreshedHist.total);
      }

      onAnalysisCompleted?.(created, claimRef);
    } catch (err) {
      setActionError(err);
    } finally {
      setExecuting(false);
    }
  }

  async function handleExecuteUnderpayment() {
    const target = displayedAnalysis ?? latestAnalysis;
    if (!target || target.analysis_status !== "COMPLETED" || assessmentExecuting) return;
    setAssessmentExecuting(true);
    setAssessmentError(null);
    try {
      const res = await underpaymentService.executeAssessment(target.analysis_id);
      setLatestAssessment(res);
      setDisplayedAssessment(res);
      setActiveTab("underpayment");
    } catch (err) {
      setAssessmentError(err);
    } finally {
      setAssessmentExecuting(false);
    }
  }

  function handleRequestRunAnalysis() {
    if (!a02Eligible || executing) return;
    if (confirmBeforeAnalysis) {
      setConfirmOpen(true);
    } else {
      void executeAnalysis();
    }
  }

  async function handleSelectHistorySnapshot(record: ClaimAnalysisRecord) {
    setActionError(null);
    try {
      const exactSnapshot = await analysisService.getAnalysisById(
        record.analysis_id
      );
      setDisplayedAnalysis(exactSnapshot);
      setActiveTab("financial-analysis");
      if (exactSnapshot.analysis_status === "COMPLETED") {
        try {
          const assess = await underpaymentService.getLatestAssessment(exactSnapshot.analysis_id);
          setDisplayedAssessment(assess);
        } catch {
          setDisplayedAssessment(null);
        }
      } else {
        setDisplayedAssessment(null);
      }
    } catch {
      // Fallback to already-hydrated history record if fetch fails transiently
      setDisplayedAnalysis(record);
      setActiveTab("financial-analysis");
      setDisplayedAssessment(null);
    }
  }

  return (
    <>
      <ClaimWorkspaceContent
        sourceType={sourceType}
        sourceId={sourceId}
        staged={staged}
        canonical={canonical}
        latestAnalysis={latestAnalysis}
        displayedAnalysis={displayedAnalysis}
        historyItems={historyItems}
        historyTotal={historyTotal}
        sessionDisputes={sessionDisputes}
        activeTab={activeTab}
        loading={loading}
        error={error}
        executing={executing}
        actionError={actionError}
        historyError={historyError}
        duplicateMatches={duplicateMatches}
        maskSensitiveRefs={maskSensitiveRefs}
        developerMode={developerMode}
        latestAssessment={latestAssessment}
        displayedAssessment={displayedAssessment}
        assessmentExecuting={assessmentExecuting}
        assessmentError={assessmentError}
        canExecuteUnderpayment={canExecuteUnderpayment}
        canViewUnderpayment={canViewUnderpayment}
        onBack={onBack}
        onRetry={() => void loadWorkspace()}
        onTabChange={setActiveTab}
        onRequestRunAnalysis={handleRequestRunAnalysis}
        onSelectHistorySnapshot={(rec) => void handleSelectHistorySnapshot(rec)}
        onReturnToLatest={() => {
          setDisplayedAnalysis(latestAnalysis);
          setDisplayedAssessment(latestAssessment);
        }}
        onOpenMatchingClaim={onOpenClaim}
        onExecuteUnderpayment={handleExecuteUnderpayment}
        onClearAssessmentError={() => setAssessmentError(null)}
        onSelectAssessmentSnapshot={(assessment) => setDisplayedAssessment(assessment)}
        onOpenAssessmentHistory={() => setHistoryDrawerOpen(true)}
        onOpenEvidence={() => onOpenEvidence?.({ kind: "claim", sourceType, sourceId, claimReference: claimRef, disputeId: disputeId ?? null })}
      />

      <UnderpaymentHistoryDrawer
        open={historyDrawerOpen}
        onClose={() => setHistoryDrawerOpen(false)}
        analysisId={displayedAnalysis?.analysis_id ?? latestAnalysis?.analysis_id ?? ""}
        analysisVersion={displayedAnalysis?.analysis_version ?? latestAnalysis?.analysis_version}
        currentAssessmentId={displayedAssessment?.assessment_id ?? latestAssessment?.assessment_id}
        fetchHistory={underpaymentService.getAssessmentHistory}
        onSelectAssessment={(assessment) => {
          setDisplayedAssessment(assessment);
          setActiveTab("underpayment");
        }}
        maskSensitiveRefs={maskSensitiveRefs}
        developerMode={developerMode}
      />

      <Modal
        open={confirmOpen}
        title="Confirm Claim Analysis (A02)"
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
              Confirm &amp; Run Analysis
            </button>
          </>
        }
      >
        <p className="text-xs leading-relaxed text-slate-600">
          You are about to explicitly run A02 Claim Analysis for{" "}
          <strong className="text-slate-900">{claimRef}</strong>. This creates and
          persists a new immutable analysis version without altering existing
          historical versions or claim intake records.
        </p>
      </Modal>
    </>
  );
}
