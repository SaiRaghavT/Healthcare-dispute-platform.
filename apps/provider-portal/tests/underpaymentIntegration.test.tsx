import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { UnderpaymentActionCard } from "../src/features/underpayment/UnderpaymentActionCard";
import { UnderpaymentAssessmentView } from "../src/features/underpayment/UnderpaymentAssessmentView";
import { UnderpaymentHistoryDrawer } from "../src/features/underpayment/UnderpaymentHistoryDrawer";
import { ClaimLifecycleStepper } from "../src/features/claims/ClaimLifecycleStepper";
import { ClaimWorkspaceContent } from "../src/features/claims/ClaimWorkspaceContent";
import { underpaymentEndpoints } from "../src/services/underpaymentEndpoints";
import type {
  ClaimAnalysisRecord,
  ClaimIntakeDetailResponse,
  UnderpaymentAssessmentDetailResponse,
} from "../src/types/providerPreidr";
import { deriveClaimLifecycle } from "../src/utils/businessMapping";

function createMockAssessment(
  overrides?: Partial<UnderpaymentAssessmentDetailResponse>
): UnderpaymentAssessmentDetailResponse {
  return {
    assessment_id: "a03-assess-001",
    analysis_id: "a02-analysis-001",
    provider_organization_id: "org-001",
    assessment_version: 1,
    analysis_version: 1,
    source_snapshot_hash: "hash-12345",
    is_latest: true,
    assessment_status: "COMPLETED",
    currency: "USD",
    total_potential_underpayment: "550.00",
    summary: "Underpayment detected across 2 service lines totaling $550.00.",
    limitations: ["Payer contract amendment rate verified via primary contract CTR-2026-09."],
    reference_signals: [],
    assessment_details: {
      contract_id: "CTR-2026-09",
      payer_id: "PAYER-BCBS",
      benchmark_count: 2,
    },
    federal_idr_eligibility_assessed: false,
    assessed_at: "2026-11-15T08:00:00Z",
    created_at: "2026-11-15T08:00:00Z",
    finding_counts: {
      POTENTIAL_UNDERPAYMENT: 1,
      PAYMENT_VARIANCE: 1,
      INSUFFICIENT_EVIDENCE: 0,
    },
    findings: [
      {
        finding_id: "find-001",
        assessment_id: "a03-assess-001",
        line_number: 1,
        finding_type: "POTENTIAL_UNDERPAYMENT",
        evidence_confidence: "HIGH",
        analysis_id: "a02-analysis-001",
        analysis_version: 1,
        source_snapshot_hash: "hash-12345",
        benchmark_id: "bm-001",
        benchmark_version: 1,
        currency: "USD",
        expected_allowed_amount: "200.00",
        actual_allowed_amount: "100.00",
        actual_paid_amount: "100.00",
        potential_underpayment_amount: "100.00",
        explanation: "Plan paid $100.00 against verified contracted rate of $200.00.",
        evidence_references: ["CTR-2026-09 Clause 4.2"],
        requires_human_review: false,
        created_at: "2026-11-15T08:00:00Z",
      },
      {
        finding_id: "find-002",
        assessment_id: "a03-assess-001",
        line_number: 2,
        finding_type: "PAYMENT_VARIANCE",
        evidence_confidence: "HIGH",
        analysis_id: "a02-analysis-001",
        analysis_version: 1,
        source_snapshot_hash: "hash-12345",
        benchmark_id: "bm-002",
        benchmark_version: 1,
        currency: "USD",
        expected_allowed_amount: "450.00",
        actual_allowed_amount: "450.00",
        actual_paid_amount: "0.00",
        potential_underpayment_amount: "450.00",
        explanation: "Zero payment made against fee schedule allowed of $450.00.",
        evidence_references: ["Fee Schedule 2026-R1"],
        requires_human_review: false,
        created_at: "2026-11-15T08:00:00Z",
      },
    ],
    ...overrides,
  };
}

function createMockAnalysisRecord(
  overrides?: Partial<ClaimAnalysisRecord>
): ClaimAnalysisRecord {
  return {
    analysis_id: "a02-analysis-001",
    source_type: "CANONICAL",
    source_id: "src-001",
    intake_id: null,
    dispute_claim_id: "disp-claim-001",
    dispute_id: "disp-001",
    analysis_version: 1,
    is_latest: true,
    analysis_status: "COMPLETED",
    source_snapshot_hash: "hash-snap-001",
    currency_consistent: true,
    financial: {
      claim_id: "src-001",
      currency: "USD",
      total_billed_header: "700.00",
      total_allowed_header: "650.00",
      total_paid_header: "100.00",
      total_billed_lines: "700.00",
      total_allowed_lines: "650.00",
      total_paid_lines: "100.00",
      line_billed_aggregate: { amount: "700.00", status: "COMPLETE", lines_with_values: 2, total_lines: 2 },
      line_allowed_aggregate: { amount: "650.00", status: "COMPLETE", lines_with_values: 2, total_lines: 2 },
      line_paid_aggregate: { amount: "100.00", status: "COMPLETE", lines_with_values: 2, total_lines: 2 },
      billed_amount_effective: "700.00",
      billed_amount_source: "HEADER",
      allowed_amount_effective: "650.00",
      allowed_amount_source: "HEADER",
      paid_amount_effective: "100.00",
      paid_amount_source: "HEADER",
      total_disallowed_calculated: "50.00",
      total_disputed_calculated: "550.00",
      payment_ratio_billed: "0.14",
      payment_ratio_allowed: "0.15",
      data_completeness: "COMPLETE",
      lines: [],
      warnings: [],
    },
    consistency: null,
    remittance: null,
    segmentation: null,
    anomaly: null,
    warnings: [],
    stale_retries: 0,
    deadlock_retries: 0,
    details: {},
    created_at: "2026-11-15T07:30:00Z",
    ...overrides,
  };
}

function createMockStagedIntake(): ClaimIntakeDetailResponse {
  return {
    intake_id: "staged-intake-001",
    source_system: "EHR_BILLING",
    source_claim_id: "STAGE-CLM-2026-001",
    claim_type: "PROFESSIONAL",
    claim_status: "ACTIVE",
    claim_created_date: "2026-11-01",
    claim_received_date: "2026-11-02T10:00:00Z",
    patient_id: "pat-001",
    provider_organization_id: "prov-001",
    payer_organization_id: "payer-001",
    date_of_service: "2026-11-01",
    billed_amount: "700.00",
    allowed_amount: "650.00",
    paid_amount: "100.00",
    currency: "USD",
    intake_status: "VALIDATED",
    a02_eligible: true,
    a02_ineligible_reason: null,
    reference_status: "RESOLVED",
    reference_summary: null,
    linked_dispute_claim_id: null,
    linked_dispute_id: null,
    created_at: "2026-11-02T10:00:00Z",
    updated_at: "2026-11-02T10:00:00Z",
    validation_result: null,
    duplicate_result: null,
    lines: [],
  };
}

test("A03 Action Card: disabled when A02 analysis is incomplete or missing", () => {
  const html = renderToStaticMarkup(
    <UnderpaymentActionCard
      analysis={null}
      latestAssessment={null}
      canExecute={true}
      onExecute={() => { }}
    />
  );

  assert.ok(
    html.includes("disabled"),
    "Execution button must be disabled when A02 analysis is not COMPLETED"
  );
  assert.ok(
    html.includes("A03 Assessment Unavailable"),
    "Card must communicate prerequisite requirement"
  );
});

test("A03 Action Card: enabled when A02 analysis is complete", () => {
  const completedAnalysis = createMockAnalysisRecord({ analysis_status: "COMPLETED" });

  const html = renderToStaticMarkup(
    <UnderpaymentActionCard
      analysis={completedAnalysis}
      latestAssessment={null}
      canExecute={true}
      onExecute={() => { }}
    />
  );

  assert.ok(
    html.includes("Assess Underpayment (A03)"),
    "Execution button should prompt to assess underpayment"
  );
  assert.ok(
    !html.includes("A03 Assessment Unavailable"),
    "Prerequisite lock banner should not be present when A02 is COMPLETED"
  );
});

test("A03 Action Card: execution button disabled when lacking underpayment:execute permission", () => {
  const completedAnalysis = createMockAnalysisRecord({ analysis_status: "COMPLETED" });

  const html = renderToStaticMarkup(
    <UnderpaymentActionCard
      analysis={completedAnalysis}
      latestAssessment={null}
      canExecute={false}
      onExecute={() => { }}
    />
  );

  assert.ok(
    html.includes("disabled"),
    "Execution button must be disabled when lacking underpayment:execute permission"
  );
  assert.ok(
    html.includes("underpayment:execute permission required"),
    "Must display permission requirement tooltip/title"
  );
});

test("A03 Action Card: displays existing assessment summary and Re-evaluate button", () => {
  const completedAnalysis = createMockAnalysisRecord({ analysis_status: "COMPLETED" });
  const existingAssessment = createMockAssessment();

  const html = renderToStaticMarkup(
    <UnderpaymentActionCard
      analysis={completedAnalysis}
      latestAssessment={existingAssessment}
      canExecute={true}
      onExecute={() => { }}
      onOpenHistory={() => { }}
    />
  );

  assert.ok(
    html.includes("Re-Assess Underpayment"),
    "Button should reflect re-evaluation when assessment already exists"
  );
  assert.ok(
    html.includes("$550.00"),
    "Card must render formatted total potential underpayment"
  );
  assert.ok(
    html.includes("Assessment v1"),
    "Card must display latest version badge"
  );
  assert.ok(
    html.includes("Assessment History"),
    "Card should include button to view assessment history"
  );
});

test("A03 Assessment View: renders financial summary metrics and findings table", () => {
  const assessment = createMockAssessment();

  const html = renderToStaticMarkup(
    <UnderpaymentAssessmentView assessment={assessment} />
  );

  // Section B metrics
  assert.ok(html.includes("$550.00"), "Renders total potential underpayment");
  assert.ok(html.includes("Total Potential Underpayment"), "Renders label");
  assert.ok(html.includes("Contractual Underpayments"), "Renders contractual underpayments metric");
  assert.ok(html.includes("Payment Variances"), "Renders payment variances metric");

  // Section C findings table
  assert.ok(html.includes("#1"), "Renders line 1 number");
  assert.ok(html.includes("#2"), "Renders line 2 number");
  assert.ok(html.includes("$200.00"), "Renders contract allowed amount");
  assert.ok(html.includes("$100.00"), "Renders actual paid amount");
  assert.ok(html.includes("$450.00"), "Renders line 2 underpayment amount");

  // Section D/E & F notices
  assert.ok(
    html.includes("Legal &amp; Operational Notice"),
    "Renders statutory and operational notice section"
  );
  assert.ok(
    html.includes("does NOT assess or determine eligibility for Federal Independent Dispute Resolution (IDR)"),
    "Explicitly disclaims Federal IDR eligibility determination"
  );
  assert.ok(
    html.includes("does not guarantee recovery"),
    "Explicitly clarifies that findings do not guarantee payment recovery"
  );
});

test("A03 Assessment View: handles empty findings gracefully", () => {
  const assessment = createMockAssessment({
    findings: [],
    finding_counts: {
      POTENTIAL_UNDERPAYMENT: 0,
      PAYMENT_VARIANCE: 0,
      INSUFFICIENT_EVIDENCE: 0,
    },
    total_potential_underpayment: "0.00",
  });

  const html = renderToStaticMarkup(
    <UnderpaymentAssessmentView assessment={assessment} />
  );

  assert.ok(html.includes("$0.00"), "Renders zero underpayment");
  assert.ok(
    html.includes("No line-level underpayment findings recorded in this assessment."),
    "Displays clear empty findings message"
  );
});

test("A03 History Drawer: renders version list, latest badge, and active version highlight", () => {
  const items: UnderpaymentAssessmentDetailResponse[] = [
    createMockAssessment({
      assessment_id: "a03-v2",
      assessment_version: 2,
      is_latest: true,
      total_potential_underpayment: "600.00",
      created_at: "2026-11-15T09:00:00Z",
    }),
    createMockAssessment({
      assessment_id: "a03-v1",
      assessment_version: 1,
      is_latest: false,
      total_potential_underpayment: "550.00",
      created_at: "2026-11-15T08:00:00Z",
    }),
  ];

  const html = renderToStaticMarkup(
    <UnderpaymentHistoryDrawer
      open={true}
      onClose={() => { }}
      analysisId="a02-analysis-001"
      items={items}
      currentAssessmentId="a03-v2"
      onSelectAssessment={() => { }}
    />
  );

  assert.ok(html.includes("Assessment History"), "Drawer header renders");
  assert.ok(html.includes("Version 2"), "Version 2 is rendered");
  assert.ok(html.includes("Version 1"), "Version 1 is rendered");
  assert.ok(html.includes("Latest"), "Latest badge is rendered");
  assert.ok(html.includes("Viewing"), "Current viewed indicator is rendered");
  assert.ok(html.includes("$600.00"), "Version 2 amount rendered");
  assert.ok(html.includes("$550.00"), "Version 1 amount rendered");
});

test("A03 Claim Lifecycle Stepper: Step 5 reflects underpayment state transitions", () => {
  const staged = createMockStagedIntake();
  const analysis = createMockAnalysisRecord();

  // Case 1: Analysis not completed -> Step 5 Not Executed (Subsequent Intelligence)
  const stagesUnexecuted = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged,
    canonical: null,
    latestAnalysis: null,
    latestAssessment: null,
    assessmentExecuting: false,
  });

  const step5Unexecuted = stagesUnexecuted.find((s) => s.key === "FUTURE_INTELLIGENCE");
  assert.ok(step5Unexecuted, "Step 5 exists");
  assert.equal(step5Unexecuted?.state, "NOT_APPLICABLE");
  assert.equal(step5Unexecuted?.statusLabel, "Not Executed");
  assert.equal(step5Unexecuted?.title, "Subsequent Intelligence (A03)");

  // Case 2: Analysis completed, assessment pending -> Eligible for A03
  const stagesEligible = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged,
    canonical: null,
    latestAnalysis: analysis,
    latestAssessment: null,
    assessmentExecuting: false,
  });

  const step5Eligible = stagesEligible.find((s) => s.key === "FUTURE_INTELLIGENCE");
  assert.ok(step5Eligible, "Step 5 exists");
  assert.equal(step5Eligible?.state, "PENDING");
  assert.equal(step5Eligible?.statusLabel, "Eligible for A03");
  assert.equal(step5Eligible?.title, "Underpayment (A03)");

  // Case 3: Assessment completed (v2)
  const completedAssessment = createMockAssessment({ assessment_version: 2 });
  const stagesCompleted = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged,
    canonical: null,
    latestAnalysis: analysis,
    latestAssessment: completedAssessment,
    assessmentExecuting: false,
  });

  const step5Completed = stagesCompleted.find((s) => s.key === "FUTURE_INTELLIGENCE");
  assert.ok(step5Completed, "Step 5 exists");
  assert.equal(step5Completed?.state, "COMPLETED");
  assert.equal(step5Completed?.statusLabel, "Completed (v2)");
  assert.equal(step5Completed?.title, "Underpayment (A03)");

  // Case 4: Assessment executing
  const stagesExecuting = deriveClaimLifecycle({
    sourceType: "STAGED",
    staged,
    canonical: null,
    latestAnalysis: analysis,
    latestAssessment: null,
    assessmentExecuting: true,
  });

  const step5Executing = stagesExecuting.find((s) => s.key === "FUTURE_INTELLIGENCE");
  assert.ok(step5Executing, "Step 5 exists");
  assert.equal(step5Executing?.state, "ATTENTION");
  assert.equal(step5Executing?.statusLabel, "In Progress");

  // Render stepper to static markup
  const stepperHtml = renderToStaticMarkup(<ClaimLifecycleStepper stages={stagesCompleted} />);
  assert.ok(stepperHtml.includes("Underpayment (A03)"), "Stepper HTML renders title");
  assert.ok(stepperHtml.includes("Completed (v2)"), "Stepper HTML renders status label");
});

test("A03 Workspace Integration: renders Underpayment Action Card on Financial Analysis and Underpayment tab", () => {
  const staged = createMockStagedIntake();
  const analysis = createMockAnalysisRecord();
  const assessment = createMockAssessment();

  // Tab 1: Financial Analysis tab includes Underpayment Action Card
  const finTabHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={staged.intake_id}
      staged={staged}
      canonical={null}
      latestAnalysis={analysis}
      displayedAnalysis={analysis}
      latestAssessment={assessment}
      displayedAssessment={assessment}
      historyItems={[analysis]}
      historyTotal={1}
      activeTab="financial-analysis"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
      onReturnToLatest={() => { }}
      onExecuteUnderpayment={() => { }}
    />
  );

  assert.ok(
    finTabHtml.includes("Underpayment Detection (A03)"),
    "Financial analysis tab must include A03 action card"
  );

  // Tab 2: Dedicated underpayment tab renders full Underpayment Assessment View
  const underpaymentTabHtml = renderToStaticMarkup(
    <ClaimWorkspaceContent
      sourceType="STAGED"
      sourceId={staged.intake_id}
      staged={staged}
      canonical={null}
      latestAnalysis={analysis}
      displayedAnalysis={analysis}
      latestAssessment={assessment}
      displayedAssessment={assessment}
      historyItems={[analysis]}
      historyTotal={1}
      activeTab="underpayment"
      onBack={() => { }}
      onTabChange={() => { }}
      onRequestRunAnalysis={() => { }}
      onSelectHistorySnapshot={() => { }}
      onReturnToLatest={() => { }}
      onExecuteUnderpayment={() => { }}
    />
  );

  assert.ok(
    underpaymentTabHtml.includes("Total Potential Underpayment"),
    "Underpayment tab must render Underpayment Assessment View metrics"
  );
  assert.ok(
    underpaymentTabHtml.includes("Underpayment Findings by Service Line"),
    "Underpayment tab must render line-level findings table"
  );
});

test("A03 Service Endpoints: constructs expected REST URLs and query parameters", () => {
  // 1. executeAssessmentUrl
  const execUrl = underpaymentEndpoints.executeAssessmentUrl("test-analysis-123", {
    includePufReferences: true,
  });
  assert.equal(
    execUrl,
    "/api/v1/provider-preidr/analysis/test-analysis-123/underpayment?include_puf_references=true"
  );

  // 2. executeAssessmentByBodyUrl
  const assessUrl = underpaymentEndpoints.executeAssessmentByBodyUrl({
    includePufReferences: false,
  });
  assert.equal(
    assessUrl,
    "/api/v1/provider-preidr/underpayment/assess?include_puf_references=false"
  );

  // 3. getAssessmentByIdUrl
  const byIdUrl = underpaymentEndpoints.getAssessmentByIdUrl("test-assess-456");
  assert.equal(
    byIdUrl,
    "/api/v1/provider-preidr/underpayment/test-assess-456"
  );

  // 4. getLatestAssessmentUrl
  const latestUrl = underpaymentEndpoints.getLatestAssessmentUrl("test-analysis-789");
  assert.equal(
    latestUrl,
    "/api/v1/provider-preidr/analysis/test-analysis-789/underpayment/latest"
  );

  // 5. getAssessmentHistoryUrl
  const historyUrl = underpaymentEndpoints.getAssessmentHistoryUrl("test-analysis-abc");
  assert.equal(
    historyUrl,
    "/api/v1/provider-preidr/analysis/test-analysis-abc/underpayment/history"
  );
});
