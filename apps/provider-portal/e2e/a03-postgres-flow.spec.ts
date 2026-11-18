import { expect, request, test } from "@playwright/test";
import { randomUUID } from "node:crypto";

const email = "a02-e2e-provider@example.test";
const password = "A02-E2E-Provider!2026";
const disputeId = "a2200000-0000-4000-8000-000000000005";

test("approved A02 snapshot is explicitly assessed, retrieved, and shown in A03 PostgreSQL history", async ({ page }) => {
  test.setTimeout(180_000);
  const executionId = randomUUID();
  const claimReference = `A03-E2E-${executionId}`;
  const serviceCode = `E2E${executionId.replaceAll("-", "").toUpperCase()}`;

  const a03ExecutionRequests: string[] = [];
  page.on("request", (browserRequest) => {
    if (
      browserRequest.method() === "POST" &&
      /\/api\/v1\/provider-preidr\/analysis\/[^/]+\/underpayment(?:\?|$)/.test(browserRequest.url())
    ) {
      a03ExecutionRequests.push(browserRequest.url());
    }
  });

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  const loginResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().endsWith("/api/v1/auth/login")
  );
  await page.getByRole("button", { name: "Sign in" }).click();
  const loginResponse = await loginResponsePromise;
  expect(loginResponse.status(), "Fixture setup failed: provider test account authentication was rejected.").toBe(200);
  await expect(page.getByText("API online")).toBeVisible();

  // Reuse the supported A01 intake and approval workflow. Each run gets a new
  // intake; prior approval history and canonical records are never removed.
  await page.getByRole("button", { name: "New intake" }).click();
  await expect(page.getByRole("heading", { name: "New Claim Submission" })).toBeVisible();
  await page.getByRole("button", { name: /Add Claim to Existing Dispute/ }).click();
  await page.getByPlaceholder("e.g. CLM-2026-0041").fill(claimReference);
  await page.getByPlaceholder("e.g. Provider Portal").fill("A03_POSTGRES_E2E");
  // Reuse the existing active synthetic A02 reference-directory fixtures;
  // the source claim reference remains unique for every execution.
  await page.getByPlaceholder("e.g. MBR-000051").fill("PAT-A02-E2E");
  await page.getByPlaceholder("e.g. PRV-0001").fill("ORG-A02-E2E-PROV");
  await page.getByPlaceholder("e.g. PAY-006").fill("ORG-A02-E2E-PAYER");
  await page.getByPlaceholder("Enter existing dispute reference").fill(disputeId);
  await page.getByPlaceholder("e.g. 99213").fill(serviceCode);
  const serviceLine = page.getByText("Service Line #1", { exact: true }).locator("xpath=../..");
  await serviceLine.getByPlaceholder("0.00").fill("1250.00");

  const intakeResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().includes(`/disputes/${disputeId}/claims`)
  );
  await page.getByRole("button", { name: "Submit Claim" }).click();
  const intakeResponse = await intakeResponsePromise;
  expect(intakeResponse.status(), "Fixture setup failed: supported intake request was rejected.").toBe(200);
  const staged = await intakeResponse.json();
  expect(staged.status, "Fixture setup failed: intake must start in PENDING_REVIEW.").toBe("PENDING_REVIEW");
  expect(staged.intake_id, "Fixture setup failed: intake response omitted its persisted ID.").toMatch(/^[0-9a-f-]{36}$/i);
  expect(staged.claim?.source_claim_id).toBe(claimReference);

  await page.getByRole("button", { name: "Approval queue" }).click();
  await expect(page.getByRole("heading", { name: "A01 claim approval" })).toBeVisible();
  await expect(
    page.getByText(claimReference, { exact: true }),
    "Application workflow failure: the fresh pending intake is missing from the approval queue."
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Existing provider dispute ID" }).fill(disputeId);
  page.once("dialog", (dialog) => dialog.accept());
  const approvalResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().includes("/claim-intakes/") &&
    response.url().endsWith("/approval")
  );
  await page.getByRole("button", { name: "Approve and create canonical claim" }).click();
  const approvalResponse = await approvalResponsePromise;
  expect(approvalResponse.status()).toBe(200);
  const approval = await approvalResponse.json();
  expect(approval.intake_status).toBe("APPROVED");
  expect(approval.decision.decision).toBe("APPROVED");
  expect(approval.decision.intake_id).toBe(approval.intake_id);
  expect(approval.decision.approver_user_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(Number.isNaN(Date.parse(approval.decision.decision_at))).toBe(false);
  const canonicalClaimId = approval.decision.canonical_dispute_claim_id as string;
  expect(canonicalClaimId).toMatch(/^[0-9a-f-]{36}$/i);

  const approvalHistoryResponse = await page.request.get(
    `/api/v1/provider-preidr/claim-intakes/${approval.intake_id}/approval-history`
  );
  expect(approvalHistoryResponse.status()).toBe(200);
  const approvalHistory = await approvalHistoryResponse.json();
  expect(approvalHistory).toEqual(expect.arrayContaining([
    expect.objectContaining({
      approval_id: approval.decision.approval_id,
      intake_id: approval.intake_id,
      approver_user_id: approval.decision.approver_user_id,
      decision: "APPROVED",
      decision_at: approval.decision.decision_at,
      canonical_dispute_claim_id: canonicalClaimId,
    }),
  ]));

  await page.getByRole("button", { name: "Dispute queue" }).click();
  await page.getByText("Retrieve persisted dispute claims by reference").click();
  await page.getByPlaceholder("Enter dispute reference...").fill(disputeId);
  const claimListPromise = page.waitForResponse((response) =>
    response.request().method() === "GET" &&
    response.url().includes(`/disputes/${disputeId}/claims`)
  );
  await page.getByRole("button", { name: "Open Dispute" }).click();
  const claimListResponse = await claimListPromise;
  expect(claimListResponse.status()).toBe(200);
  const persistedClaims = await claimListResponse.json();
  expect(persistedClaims.items.some(
    (claim: { dispute_claim_id: string }) => claim.dispute_claim_id === canonicalClaimId
  )).toBe(true);

  await page.getByRole("button", { name: "A02 analysis" }).click();
  await page.getByRole("button", { name: /Dispute Claims/ }).click();
  const canonicalSelect = page.getByLabel("Loaded Canonical Dispute Claims");
  await expect(canonicalSelect.getByRole("option", { name: new RegExp(claimReference) })).toBeAttached();
  await canonicalSelect.selectOption(canonicalClaimId);
  await page.getByRole("button", { name: "Run Analysis", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Confirm Manual Claim Analysis" })).toBeVisible();
  const analysisResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().endsWith(`/dispute-claims/${canonicalClaimId}/analysis`)
  );
  await page.getByRole("button", { name: "Confirm & Run Analysis" }).click();
  const analysisResponse = await analysisResponsePromise;
  expect(analysisResponse.status(), "Application workflow failure: A02 execution failed.").toBe(200);
  const analysis = await analysisResponse.json();
  expect(analysis.analysis_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(analysis.analysis_version).toBe(1);
  expect(analysis.source_snapshot_hash).toMatch(/^[0-9a-f]{64}$/i);

  const persistedAnalysisResponse = await page.request.get(
    `/api/v1/provider-preidr/analysis/${analysis.analysis_id}`
  );
  expect(persistedAnalysisResponse.status()).toBe(200);
  const persistedAnalysis = await persistedAnalysisResponse.json();
  expect(persistedAnalysis.analysis_id).toBe(analysis.analysis_id);
  expect(persistedAnalysis.analysis_version).toBe(analysis.analysis_version);
  expect(persistedAnalysis.source_snapshot_hash).toBe(analysis.source_snapshot_hash);

  // A02 must not launch A03. No A03 POST should have occurred; its latest
  // assessment endpoint should have no record before the user explicitly runs it.
  expect(a03ExecutionRequests, "A02 unexpectedly invoked A03.").toHaveLength(0);
  const noAssessment = await page.request.get(
    `/api/v1/provider-preidr/analysis/${analysis.analysis_id}/underpayment/latest`
  );
  expect(noAssessment.status()).toBe(404);

  await expect(page.getByRole("region", { name: "Underpayment Detection (A03)" })).toBeVisible();
  await page.getByRole("button", { name: "Assess Underpayment (A03)" }).click();
  await expect(page.getByRole("heading", { name: "Confirm Underpayment Detection Execution" })).toBeVisible();
  const a03ResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().endsWith(`/analysis/${analysis.analysis_id}/underpayment`)
  );
  await page.getByRole("button", { name: "Confirm & Assess" }).click();
  const a03Response = await a03ResponsePromise;
  expect(a03Response.status(), "Application workflow failure: explicit A03 execution failed.").toBe(200);
  const assessment = await a03Response.json();
  expect(assessment.assessment_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(assessment.analysis_id).toBe(analysis.analysis_id);
  expect(assessment.analysis_version).toBe(analysis.analysis_version);
  expect(assessment.source_snapshot_hash).toBe(analysis.source_snapshot_hash);
  expect(assessment.federal_idr_eligibility_assessed).toBe(false);
  expect(a03ExecutionRequests).toEqual([a03Response.url()]);

  // Reference data is non-authoritative. With this fresh synthetic payer and
  // service line, no verified contract fixture is supplied by this test.
  expect(assessment.findings.every(
    (finding: { finding_type: string }) => finding.finding_type !== "POTENTIAL_UNDERPAYMENT"
  ), "A reference-only signal must never produce a contractual underpayment finding.").toBe(true);
  expect(assessment.reference_signals.every(
    (signal: { is_authoritative_contractual_evidence: boolean }) =>
      signal.is_authoritative_contractual_evidence === false
  )).toBe(true);

  await expect(page.getByText(`Underpayment Assessment v${assessment.assessment_version}`, { exact: false })).toBeVisible();
  await expect(page.getByText("Source A02 Analysis", { exact: true })).toBeVisible();
  await expect(page.getByText("Source Snapshot Integrity", { exact: true })).toBeVisible();
  await expect(page.getByText("Contractual Benchmarks vs Reference Signals", { exact: true })).toBeVisible();
  await expect(page.getByText("Underpayment Findings by Service Line", { exact: true })).toBeVisible();
  if (assessment.findings.length === 0) {
    await expect(page.getByText("No line-level underpayment findings recorded in this assessment.")).toBeVisible();
  }
  for (const [index, finding] of (assessment.findings as Array<{ explanation: string }>).entries()) {
    await page.getByRole("button", { name: "Expand finding details" }).nth(index).click();
    await expect(page.getByText(finding.explanation, { exact: true })).toBeVisible();
  }

  const retrievedAssessmentResponse = await page.request.get(
    `/api/v1/provider-preidr/underpayment/${assessment.assessment_id}`
  );
  expect(retrievedAssessmentResponse.status()).toBe(200);
  const retrievedAssessment = await retrievedAssessmentResponse.json();
  expect(retrievedAssessment.assessment_id).toBe(assessment.assessment_id);
  expect(retrievedAssessment.analysis_id).toBe(analysis.analysis_id);
  expect(retrievedAssessment.analysis_version).toBe(analysis.analysis_version);
  expect(retrievedAssessment.source_snapshot_hash).toBe(analysis.source_snapshot_hash);
  expect(retrievedAssessment.findings).toEqual(assessment.findings);

  const anonymousPost = await request.post(
    `/api/v1/provider-preidr/analysis/${analysis.analysis_id}/underpayment`
  );
  expect(anonymousPost.status(), "Unauthenticated A03 execution must be rejected.").toBe(401);
  const anonymousGet = await request.get(
    `/api/v1/provider-preidr/underpayment/${assessment.assessment_id}`
  );
  expect(anonymousGet.status(), "Unauthenticated assessment retrieval must be rejected.").toBe(401);

  const assessmentHistoryResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "GET" &&
    response.url().endsWith(`/analysis/${analysis.analysis_id}/underpayment/history`)
  );
  await page.getByRole("button", { name: "Assessment History" }).click();
  const historyDialog = page.getByRole("dialog", { name: "Underpayment Assessment Version History" });
  await expect(historyDialog).toBeVisible();
  const assessmentHistoryResponse = await assessmentHistoryResponsePromise;
  expect(assessmentHistoryResponse.status()).toBe(200);
  const assessmentHistory = await assessmentHistoryResponse.json();
  expect(assessmentHistory.analysis_id).toBe(analysis.analysis_id);
  expect(assessmentHistory.total).toBe(1);
  expect(assessmentHistory.items[0]).toMatchObject({
    assessment_id: assessment.assessment_id,
    assessment_version: assessment.assessment_version,
    analysis_id: analysis.analysis_id,
    analysis_version: analysis.analysis_version,
    source_snapshot_hash: analysis.source_snapshot_hash,
    is_latest: true,
  });
  await expect(historyDialog.getByText(`Version ${assessment.assessment_version}`, { exact: true })).toBeVisible();
  await expect(historyDialog.getByText("Latest", { exact: true })).toBeVisible();
  await expect(historyDialog.getByText("Currently Viewing", { exact: true })).toBeVisible();
});
