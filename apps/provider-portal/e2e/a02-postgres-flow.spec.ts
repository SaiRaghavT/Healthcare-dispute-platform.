import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";

const email = "a02-e2e-provider@example.test";
const password = "A02-E2E-Provider!2026";
const disputeId = "a2200000-0000-4000-8000-000000000005";

test("real A01 approval flows through PostgreSQL A02 persistence and history", async ({ page }) => {
  test.setTimeout(90_000);
  const executionId = randomUUID();
  const claimReference = `A02-E2E-${executionId}`;
  const serviceCode = `E2E${executionId.replaceAll("-", "").toUpperCase()}`;

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("API online")).toBeVisible();

  await page.getByRole("button", { name: "New intake" }).click();
  await expect(page.getByRole("heading", { name: "New Claim Submission" })).toBeVisible();
  await page.getByRole("button", { name: /Add Claim to Existing Dispute/ }).click();
  await page.getByPlaceholder("e.g. CLM-2026-0041").fill(claimReference);
  await page.getByPlaceholder("e.g. Provider Portal").fill("A02_POSTGRES_E2E");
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
  expect(
    intakeResponse.status(),
    "Fixture setup failed: the supported existing-dispute intake request was rejected."
  ).toBe(200);
  const staged = await intakeResponse.json();
  expect(
    staged.status,
    "Fixture setup failed: the unique intake must enter the approval queue as PENDING_REVIEW."
  ).toBe("PENDING_REVIEW");
  expect(staged.intake_id, "Fixture setup failed: intake response omitted its persisted ID.").toMatch(
    /^[0-9a-f-]{36}$/i
  );
  expect(
    staged.claim?.source_claim_id,
    "Fixture setup failed: intake response did not preserve the unique source claim identifier."
  ).toBe(claimReference);

  await page.getByRole("button", { name: "Approval queue" }).click();
  await expect(page.getByRole("heading", { name: "A01 claim approval" })).toBeVisible();
  await expect(
    page.getByText(claimReference, { exact: true }),
    "Application workflow failure: the newly staged PENDING_REVIEW claim is missing from the approval queue."
  ).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  const approvalResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().includes("/claim-intakes/") &&
    response.url().endsWith("/approval")
  );
  await page.getByRole("button", { name: "Approve and create canonical claim" }).click();
  const approvalResponse = await approvalResponsePromise;
  expect(approvalResponse.status()).toBe(200);
  const approvalBody = await approvalResponse.json();
  expect(approvalBody.intake_status).toBe("APPROVED");
  expect(approvalBody.decision.decision).toBe("APPROVED");
  expect(approvalBody.decision.intake_id).toBe(approvalBody.intake_id);
  expect(approvalBody.decision.approval_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(approvalBody.decision.approver_user_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(Number.isNaN(Date.parse(approvalBody.decision.decision_at))).toBe(false);
  expect(approvalBody.decision.canonical_dispute_id).toBe(disputeId);
  const canonicalClaimId = approvalBody.decision.canonical_dispute_claim_id as string;
  expect(canonicalClaimId).toMatch(/^[0-9a-f-]{36}$/i);
  await expect(page.getByRole("status").getByText(/Claim approved/)).toBeVisible();

  const historyResponse = await page.request.get(
    `/api/v1/provider-preidr/claim-intakes/${approvalBody.intake_id}/approval-history`
  );
  expect(historyResponse.status()).toBe(200);
  const approvalHistory = await historyResponse.json();
  const persistedDecision = approvalHistory.find(
    (entry: { approval_id: string }) => entry.approval_id === approvalBody.decision.approval_id
  );
  expect(persistedDecision).toMatchObject({
    approval_id: approvalBody.decision.approval_id,
    intake_id: approvalBody.intake_id,
    approver_user_id: approvalBody.decision.approver_user_id,
    decision: "APPROVED",
    decision_at: approvalBody.decision.decision_at,
    canonical_dispute_id: disputeId,
    canonical_dispute_claim_id: canonicalClaimId,
  });

  await page.getByRole("button", { name: "Dispute queue" }).click();
  await page.getByText("Retrieve persisted dispute claims by reference").click();
  await page.getByPlaceholder("Enter dispute reference...").fill(disputeId);
  const claimsResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "GET" &&
    response.url().includes(`/disputes/${disputeId}/claims`)
  );
  await page.getByRole("button", { name: "Open Dispute" }).click();
  const claimsResponse = await claimsResponsePromise;
  expect(claimsResponse.status()).toBe(200);
  const persistedClaims = await claimsResponse.json();
  expect(persistedClaims.items.some(
    (claim: { dispute_claim_id: string }) => claim.dispute_claim_id === canonicalClaimId
  )).toBe(true);
  await expect(page.getByText(claimReference, { exact: false }).first()).toBeVisible();

  await page.getByRole("button", { name: "A02 analysis" }).click();
  await page.getByRole("button", { name: /Dispute Claims/ }).click();
  const canonicalSelect = page.getByLabel("Loaded Canonical Dispute Claims");
  const canonicalOption = canonicalSelect.getByRole("option", {
    name: new RegExp(claimReference),
  });
  await expect(canonicalOption).toBeAttached();
  await canonicalSelect.selectOption(canonicalClaimId);
  await page.getByRole("button", { name: "Run Analysis", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Confirm Manual Claim Analysis" })).toBeVisible();

  const analysisResponsePromise = page.waitForResponse((response) =>
    response.request().method() === "POST" &&
    response.url().endsWith(`/dispute-claims/${canonicalClaimId}/analysis`)
  );
  await page.getByRole("button", { name: "Confirm & Run Analysis" }).click();
  const response = await analysisResponsePromise;
  expect(response.status()).toBe(200);
  const result = await response.json();
  expect(result.source_type).toBe("CANONICAL");
  expect(result.source_id).toBe(canonicalClaimId);
  expect(result.analysis_version).toBe(1);
  expect(result.analysis_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(result.source_snapshot_hash).toMatch(/^[0-9a-f]{64}$/i);
  expect(result.financial.billed_amount_effective).toBe("1250.00");

  await expect(page.getByText("A. Analysis Overview")).toBeVisible();
  await expect(page.getByText("B. Financial Analysis")).toBeVisible();
  await expect(page.getByText("Claim Financial Summary")).toBeVisible();
  await expect(page.getByText(serviceCode, { exact: false }).first()).toBeVisible();
  await expect(page.getByText("Remittance Evidence (Not Accepted)")).toBeVisible();

  const persistedResponse = await page.request.get(
    `/api/v1/provider-preidr/analysis/${result.analysis_id}`
  );
  expect(persistedResponse.status()).toBe(200);
  const persisted = await persistedResponse.json();
  expect(persisted.analysis_id).toBe(result.analysis_id);
  expect(persisted.analysis_version).toBe(1);
  expect(persisted.source_snapshot_hash).toBe(result.source_snapshot_hash);
  expect(persisted.financial).toEqual(result.financial);

  await page.getByRole("button", { name: "Analysis history" }).click();
  await page.getByRole("button", { name: "Dispute Claims", exact: true }).click();
  const historySelect = page.getByLabel("Select Dispute Claim");
  await historySelect.selectOption(canonicalClaimId);
  await page.getByRole("button", { name: "Load History" }).click();
  await expect(page.getByText(/Historical Versions/)).toBeVisible();
  await expect(page.getByText("Version 1", { exact: true }).first()).toBeVisible();
});

test("canonical session dispute claim can be selected, analyzed, persisted, retrieved and displayed through A02", async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("API online")).toBeVisible();

  // Navigate to Dispute Queue to retrieve existing dispute session claims
  await page.getByRole("button", { name: "Dispute queue" }).click();
  await page.getByText("Retrieve persisted dispute claims by reference").click();
  await page.getByPlaceholder("Enter dispute reference...").fill(disputeId);
  const claimsResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      response.url().includes(`/disputes/${disputeId}/claims`)
  );
  await page.getByRole("button", { name: "Open Dispute" }).click();
  const claimsResponse = await claimsResponsePromise;
  expect(claimsResponse.status()).toBe(200);
  const disputeClaimsData = await claimsResponse.json();
  expect(disputeClaimsData.items.length).toBeGreaterThan(0);
  const sessionClaim = disputeClaimsData.items[0];

  // Navigate to A02 Claim Analysis
  await page.getByRole("button", { name: "A02 analysis" }).click();
  await expect(page.getByRole("heading", { name: "Claim Analysis" })).toBeVisible();

  // Filter by Canonical (Session Disputes)
  await page.getByRole("button", { name: /Dispute Claims/ }).click();

  const canonicalSelect = page.getByLabel("Loaded Canonical Dispute Claims");
  await expect(canonicalSelect).toBeVisible();

  // Select the canonical session dispute claim
  await canonicalSelect.selectOption(sessionClaim.dispute_claim_id);

  // Verify Claim Summary before analysis displays claim reference and session relationship
  await expect(page.getByText("2. Review Claim Summary Before Analysis")).toBeVisible();
  await expect(page.getByText(sessionClaim.claim_number, { exact: false }).first()).toBeVisible();
  await expect(page.getByText("Canonical (Session Dispute)").first()).toBeVisible();

  // Click Run Analysis
  await page.getByRole("button", { name: "Run Analysis", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Confirm Manual Claim Analysis" })).toBeVisible();

  const analysisPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().endsWith(`/dispute-claims/${sessionClaim.dispute_claim_id}/analysis`)
  );
  await page.getByRole("button", { name: "Confirm & Run Analysis" }).click();
  const analysisResponse = await analysisPromise;
  expect(analysisResponse.status()).toBe(200);
  const result = await analysisResponse.json();

  expect(result.source_type).toBe("CANONICAL");
  expect(result.source_id).toBe(sessionClaim.dispute_claim_id);
  expect(result.analysis_version).toBeGreaterThanOrEqual(1);
  expect(result.analysis_id).toMatch(/^[0-9a-f-]{36}$/i);
  expect(result.source_snapshot_hash).toMatch(/^[0-9a-f]{64}$/i);

  // Verify result is displayed in UI
  await expect(page.getByText("A. Analysis Overview")).toBeVisible();
  await expect(page.getByText("B. Financial Analysis")).toBeVisible();
  await expect(page.getByText("Claim Financial Summary")).toBeVisible();

  // Verify persisted analysis retrieval
  const persistedResponse = await page.request.get(
    `/api/v1/provider-preidr/analysis/${result.analysis_id}`
  );
  expect(persistedResponse.status()).toBe(200);
  const persisted = await persistedResponse.json();
  expect(persisted.analysis_id).toBe(result.analysis_id);
  expect(persisted.source_type).toBe("CANONICAL");
  expect(persisted.dispute_claim_id).toBe(sessionClaim.dispute_claim_id);
});
