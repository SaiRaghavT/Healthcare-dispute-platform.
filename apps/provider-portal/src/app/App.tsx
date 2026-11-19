import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { AppShell } from "../components/layout/AppShell";
const AgentWorkflowsView = lazy(() => import("../features/agent-workflows/AgentWorkflowsView").then((m) => ({ default: m.AgentWorkflowsView })));
const AnalysisHistoryView = lazy(() => import("../features/analysis-history/AnalysisHistoryView").then((m) => ({ default: m.AnalysisHistoryView })));
const ClaimAnalysisView = lazy(() => import("../features/claim-analysis/ClaimAnalysisView").then((m) => ({ default: m.ClaimAnalysisView })));
const ClaimDetailView = lazy(() => import("../features/claims/ClaimDetailView").then((m) => ({ default: m.ClaimDetailView })));
import type { WorkspaceTab } from "../features/claims/ClaimWorkspaceContent";
import type { EvidenceNavigationContext } from "../types/evidence";
const ClaimsExplorerView = lazy(() => import("../features/claims/ClaimsExplorerView").then((m) => ({ default: m.ClaimsExplorerView })));
const NewClaimView = lazy(() => import("../features/claims/NewClaimView").then((m) => ({ default: m.NewClaimView })));
const DashboardView = lazy(() => import("../features/dashboard/DashboardView").then((m) => ({ default: m.DashboardView })));
const DeveloperModeView = lazy(() => import("../features/developer-mode/DeveloperModeView").then((m) => ({ default: m.DeveloperModeView })));
const DisputesView = lazy(() => import("../features/disputes/DisputesView").then((m) => ({ default: m.DisputesView })));
const SettingsView = lazy(() => import("../features/settings/SettingsView").then((m) => ({ default: m.SettingsView })));
const DisputeWorkspaceScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.DisputeWorkspaceScreen })));
const NegotiationCenterScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.NegotiationCenterScreen })));
const IdrReadinessScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.IdrReadinessScreen })));
const EvidenceCenterScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.EvidenceCenterScreen })));
const DeadlineCenterScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.DeadlineCenterScreen })));
const PayerIntelligenceScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.PayerIntelligenceScreen })));
const IntegrationsScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.IntegrationsScreen })));
const AuditActivityScreen = lazy(() => import("../features/operations/OperationsScreens").then((m) => ({ default: m.AuditActivityScreen })));
import { claimService } from "../services/claimService";
import { useAuth } from "../auth/AuthContext";
import { LoginPage } from "../auth/LoginPage";
import type { AuthUser } from "../auth/authState";
import type {
  ClaimAnalysisRecord,
  DisputeClaimResponse,
  SourceType,
} from "../types/providerPreidr";
import type {
  AppNotification,
  AppSettings,
  CrossScreenSelection,
  NavSection,
  SessionDisputeRecord,
} from "../types/ui";

export default function App() {
  const { user, loading, logout } = useAuth();
  if (loading) {
    return <main className="grid min-h-screen place-items-center text-slate-600">Checking your session…</main>;
  }
  if (!user) return <LoginPage />;
  return <ProviderPortal user={user} onLogout={() => void logout().catch(() => window.alert("Sign out could not be completed. Please try again."))} />;
}

function ProviderPortal({ user, onLogout }: { user: AuthUser; onLogout: () => void }) {
  const [activeSection, setActiveSection] = useState<NavSection>("dashboard");
  const [workspaceDisputeId, setWorkspaceDisputeId] = useState("demo-01");
  const [readinessDisputeId, setReadinessDisputeId] = useState("demo-01");
  const [evidenceContext, setEvidenceContext] = useState<EvidenceNavigationContext | null>(null);
  const [backendHealthy, setBackendHealthy] = useState<boolean | null>(null);
  const [globalSearch, setGlobalSearch] = useState("");

  const [settings, setSettings] = useState<AppSettings>({
    maskSensitiveRefs: true,
    confirmBeforeAnalysis: true,
    developerMode: false,
    defaultPageSize: 10,
  });

  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [sessionDisputes, setSessionDisputes] = useState<SessionDisputeRecord[]>(
    []
  );

  // Selected claim detail route state
  const [claimDetailTarget, setClaimDetailTarget] =
    useState<CrossScreenSelection | null>(null);
  const [claimDetailInitialTab, setClaimDetailInitialTab] = useState<WorkspaceTab>("overview");
  const [registeredIntakeId, setRegisteredIntakeId] = useState<string>();
  const [newClaimDisputePrefill, setNewClaimDisputePrefill] = useState<
    string | null
  >(null);
  const [analysisPrefill, setAnalysisPrefill] =
    useState<CrossScreenSelection | null>(null);
  const [historyPrefill, setHistoryPrefill] =
    useState<CrossScreenSelection | null>(null);

  const checkHealth = useCallback(async () => {
    try {
      await claimService.getHealth();
      setBackendHealthy(true);
    } catch {
      setBackendHealthy(false);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  function addNotification(
    title: string,
    detail: string,
    tone: AppNotification["tone"] = "info"
  ) {
    setNotifications((prev) => [
      {
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        timestamp: new Date().toISOString(),
        title,
        detail,
        tone,
      },
      ...prev.slice(0, 19),
    ]);
  }

  function handleDisputeLoaded(
    disputeId: string,
    claims: DisputeClaimResponse[]
  ) {
    setSessionDisputes((prev) => {
      const others = prev.filter((item) => item.disputeId !== disputeId);
      return [
        {
          disputeId,
          claims,
          lastLoadedAt: new Date().toISOString(),
        },
        ...others,
      ];
    });
  }

  function navigateSection(section: NavSection) {
    setRegisteredIntakeId(undefined);
    if (section !== "claims-list") {
      setClaimDetailTarget(null);
    }
    setNewClaimDisputePrefill(null);
    setActiveSection(section);
  }

  function openClaimDetail(
    sourceType: SourceType,
    sourceId: string,
    disputeId?: string,
    initialTab: WorkspaceTab = "overview"
  ) {
    setRegisteredIntakeId(undefined);
    setClaimDetailTarget({ sourceType, sourceId, disputeId });
    setClaimDetailInitialTab(initialTab);
    setActiveSection("claims-list");
  }

  function openClaimForAnalysis(sourceType: SourceType, sourceId: string) {
    setAnalysisPrefill({ sourceType, sourceId });
    setActiveSection("analysis-run");
  }

  function openAnalysisRecord(record: ClaimAnalysisRecord) {
    setHistoryPrefill({
      sourceType: record.source_type,
      sourceId: record.source_id,
      analysisRecord: record,
    });
    setActiveSection("analysis-history");
  }

  function openAddClaimToDispute(disputeId: string) {
    setNewClaimDisputePrefill(disputeId);
    setClaimDetailTarget(null);
    setRegisteredIntakeId(undefined);
    setActiveSection("claims-list");
  }

  return (
    <AppShell
      activeSection={activeSection}
      onNavigate={navigateSection}
      backendHealthy={backendHealthy}
      globalSearch={globalSearch}
      onGlobalSearchSubmit={(query) => {
        setGlobalSearch(query);
        setClaimDetailTarget(null);
        setActiveSection("claims-list");
      }}
      notifications={notifications}
      onClearNotifications={() => setNotifications([])}
      user={user}
      onLogout={onLogout}
    >
      <Suspense fallback={<div role="status" className="grid min-h-64 place-items-center text-sm text-slate-600">Loading workspace…</div>}>
      {activeSection === "dashboard" && (
        <DashboardView
          maskSensitiveRefs={settings.maskSensitiveRefs}
          sessionDisputes={sessionDisputes}
          onNavigate={navigateSection}
          onOpenClaim={(id) => {
            setClaimDetailTarget(null);
            setRegisteredIntakeId(id);
            setActiveSection("claims-list");
          }}
          onOpenAnalysisRecord={openAnalysisRecord}
          onOpenDispute={(disputeId) => {
            void disputeId;
            setActiveSection("disputes");
          }}
        />
      )}

      {activeSection === "claims-list" &&
        (claimDetailTarget ? (
          <ClaimDetailView
            sourceType={claimDetailTarget.sourceType}
            sourceId={claimDetailTarget.sourceId}
            disputeId={claimDetailTarget.disputeId}
            initialTab={claimDetailInitialTab}
            maskSensitiveRefs={settings.maskSensitiveRefs}
            developerMode={settings.developerMode}
            confirmBeforeAnalysis={settings.confirmBeforeAnalysis}
            sessionDisputes={sessionDisputes}
            onBack={() => setClaimDetailTarget(null)}
            onOpenClaim={openClaimDetail}
            onOpenEvidence={(context) => { setEvidenceContext(context); setActiveSection("evidence"); }}
            onAnalysisCompleted={(record, claimRef) => {
              addNotification(
                `Analysis ${record.analysis_status === "COMPLETED" ? "Completed" : "Failed"}`,
                `Claim ${claimRef} · Version ${record.analysis_version}`,
                record.analysis_status === "COMPLETED" ? "success" : "warning"
              );
            }}
          />
        ) : registeredIntakeId ? (
          <NewClaimView
            key={registeredIntakeId}
            registeredIntakeId={registeredIntakeId}
            disputeId={newClaimDisputePrefill}
            onBack={() => setRegisteredIntakeId(undefined)}
            permissions={user.permissions}
            canAnalyze={user.permissions.includes("analysis:execute")}
            canViewAnalysis={user.permissions.includes("analysis:view")}
          />
        ) : (
          <ClaimsExplorerView
            permissions={user.permissions}
            canAnalyze={user.permissions.includes("analysis:execute")}
            disputeId={newClaimDisputePrefill}
            onOpenDisputeClaim={(claimId, disputeId) => openClaimDetail("CANONICAL", claimId, disputeId)}
          />
        ))}

      {activeSection === "disputes" && (
        <DisputesView
          pageSize={settings.defaultPageSize}
          maskSensitiveRefs={settings.maskSensitiveRefs}
          sessionDisputes={sessionDisputes}
          onDisputeLoaded={handleDisputeLoaded}
          onOpenDemoWorkspace={(disputeId) => {
            setWorkspaceDisputeId(disputeId);
            setActiveSection("dispute-workspace");
          }}
          onAddClaimToDispute={openAddClaimToDispute}
          onOpenClaimDetail={openClaimDetail}
          onRunAnalysis={openClaimForAnalysis}
        />
      )}

      {activeSection === "dispute-workspace" && <DisputeWorkspaceScreen selectedDisputeId={workspaceDisputeId} onBack={() => setActiveSection("disputes")} onOpenEvidence={(context) => { setEvidenceContext(context); setActiveSection("evidence"); }} onOpenReadiness={(id) => { setWorkspaceDisputeId(id); setReadinessDisputeId(id); setActiveSection("idr-readiness"); }} />}
      {activeSection === "negotiation" && <NegotiationCenterScreen onOpenDispute={(id) => { setWorkspaceDisputeId(id); setActiveSection("dispute-workspace"); }} onOpenReadiness={(id) => { setWorkspaceDisputeId(id); setReadinessDisputeId(id); setActiveSection("idr-readiness"); }} onOpenEvidence={(context) => { setEvidenceContext(context); setActiveSection("evidence"); }} onOpenClaimReference={(claimReference, disputeId) => {
        const canonical = sessionDisputes.flatMap((group) => group.claims).find((claim) => claim.claim_number === claimReference);
        if (canonical) openClaimDetail("CANONICAL", canonical.dispute_claim_id, canonical.dispute_id);
        else setActiveSection("claims-list");
        if (disputeId) setWorkspaceDisputeId(disputeId);
      }} />}
      {activeSection === "idr-readiness" && <IdrReadinessScreen selectedDisputeId={readinessDisputeId} onDisputeChange={setReadinessDisputeId} onBackToDispute={() => { setWorkspaceDisputeId(readinessDisputeId); setActiveSection("dispute-workspace"); }} onOpenEvidence={(context) => { setEvidenceContext(context); setActiveSection("evidence"); }} sessionDisputes={sessionDisputes} onOpenClaim={(sourceType, sourceId, disputeId, initialTab) => openClaimDetail(sourceType, sourceId, disputeId, initialTab)} onOpenAnalysisRecord={openAnalysisRecord} />}
      {activeSection === "evidence" && <EvidenceCenterScreen context={evidenceContext} onBackToClaim={(context) => { setClaimDetailTarget({ sourceType: context.sourceType, sourceId: context.sourceId, disputeId: context.disputeId ?? undefined }); setActiveSection("claims-list"); }} onBackToDispute={(context) => { setWorkspaceDisputeId(context.demoDisputeId); setActiveSection("dispute-workspace"); }} onBackToReadiness={(context) => { setReadinessDisputeId(context.demoDisputeId); setActiveSection("idr-readiness"); }} />}
      {activeSection === "deadlines" && <DeadlineCenterScreen onOpenDispute={(id) => { setWorkspaceDisputeId(id); setActiveSection("dispute-workspace"); }} onOpenReadiness={(id) => { setWorkspaceDisputeId(id); setReadinessDisputeId(id); setActiveSection("idr-readiness"); }} onOpenEvidence={(context) => { setEvidenceContext(context); setActiveSection("evidence"); }} onOpenClaims={() => setActiveSection("claims-list")} />}
      {activeSection === "payer-intelligence" && <PayerIntelligenceScreen sessionDisputes={sessionDisputes} onNavigate={navigateSection} onOpenClaim={openClaimDetail} onOpenAnalysisRecord={openAnalysisRecord} onOpenDispute={(id) => { setWorkspaceDisputeId(id); setActiveSection("dispute-workspace"); }} />}
      {activeSection === "integrations" && <IntegrationsScreen />}
      {activeSection === "audit" && <AuditActivityScreen />}

      {activeSection === "analysis-run" && (
        <ClaimAnalysisView
          prefillSourceType={analysisPrefill?.sourceType}
          prefillSourceId={analysisPrefill?.sourceId}
          confirmBeforeAnalysis={settings.confirmBeforeAnalysis}
          maskSensitiveRefs={settings.maskSensitiveRefs}
          developerMode={settings.developerMode}
          sessionDisputes={sessionDisputes}
          onAnalysisCompleted={(record, claimRef) => {
            addNotification(
              `Analysis ${record.analysis_status === "COMPLETED" ? "Completed" : "Failed"}`,
              `Claim ${claimRef} · Version ${record.analysis_version}`,
              record.analysis_status === "COMPLETED" ? "success" : "warning"
            );
          }}
        />
      )}

      {activeSection === "analysis-history" && (
        <AnalysisHistoryView
          prefillSourceType={historyPrefill?.sourceType}
          prefillSourceId={historyPrefill?.sourceId}
          prefillRecord={historyPrefill?.analysisRecord}
          pageSize={settings.defaultPageSize}
          maskSensitiveRefs={settings.maskSensitiveRefs}
          developerMode={settings.developerMode}
          sessionDisputes={sessionDisputes}
        />
      )}

      {activeSection === "workflows" && (
        <AgentWorkflowsView sessionDisputes={sessionDisputes} />
      )}

      {activeSection === "developer" && <DeveloperModeView user={user} />}

      {activeSection === "settings" && (
        <SettingsView
          settings={settings}
          onUpdateSettings={setSettings}
          backendHealthy={backendHealthy}
          onRecheckHealth={() => void checkHealth()}
          user={user}
          onNavigate={navigateSection}
        />
      )}
      </Suspense>
    </AppShell>
  );
}

