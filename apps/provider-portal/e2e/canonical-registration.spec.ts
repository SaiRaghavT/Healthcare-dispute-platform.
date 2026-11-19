import { expect, test } from "@playwright/test";

test("external JSON claim registers and runs A02 without a dispute", async ({ page }) => {
  const provider = "c1000000-0000-4000-8000-000000000001";
  const intake = "c1000000-0000-4000-8000-000000000002";
  const canonical = "c1000000-0000-4000-8000-000000000003";
  let imported = false;
  let registered = false;
  let analyzed = false;
  const receipt = {
    intake_id: intake, source_system: "HOSPITAL_EHR", source_claim_id: "EHR-IMPORTED-1",
    provider_organization_id: provider, intake_status: "PENDING_REVIEW", lines: [{ line_number: 1 }],
    billed_amount: "250.00", currency: "USD", target_dispute_id: null,
    claim_received_date: "2026-11-17T00:00:00Z",
  };
  const registration = { canonical_claim_id: canonical, intake_id: intake,
    provider_organization_id: provider, source_system: "HOSPITAL_EHR",
    source_claim_id: "EHR-IMPORTED-1", registered_at: "2026-11-17T00:00:00Z", claim: {} };
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = { items: [], total: 0, limit: 50, offset: 0 };
    if (path.endsWith("/auth/refresh")) body = { expires_in: 3600, user: {
      user_id: "reviewer", email: "reviewer@example.invalid", display_name: "Claim reviewer",
      roles: ["PROVIDER"], permissions: ["claim:view", "claim:import", "claim:approve", "analysis:view", "analysis:execute"],
    } };
    else if (path.endsWith("/claim-imports") || path.endsWith("/claim-submissions")) {
      const submitted = route.request().postDataJSON();
      expect(submitted.claim.id).toBe("EHR-IMPORTED-1");
      expect(submitted.source_system).toBe("HOSPITAL_EHR");
      expect(submitted).not.toHaveProperty("dispute_id");
      imported = true;
      body = { intake_id: intake, intake_status: "PENDING_REVIEW" };
    } else if (path.endsWith("/claim-approvals")) body = { items: imported && !registered ? [receipt] : [], total: imported && !registered ? 1 : 0 };
    else if (path.endsWith(`/claim-intakes/${intake}/registration`)) {
      expect(route.request().postDataJSON()).not.toHaveProperty("dispute_id");
      registered = true;
      body = registration;
    } else if (path.endsWith("/canonical-claims")) body = { items: registered ? [registration] : [] };
    else if (path.endsWith(`/canonical-claims/${canonical}/analysis`)) {
      expect(route.request().postData()).toBeNull();
      analyzed = true;
      body = { analysis_id: "analysis-1", analysis_version: 1, source_type: "CANONICAL_CLAIM",
        source_snapshot_hash: "a".repeat(64),
        financial: { billed_amount_effective: "250.00", allowed_amount_effective: null, paid_amount_effective: null, currency: "USD" },
        consistency: { status: "PERFECT_MATCH" }, limitations: ["Source-reported claim amounts."] };
    } else if (path.includes("/disputes/")) throw new Error("Dispute endpoints must not be called in this workflow");
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.route("**/health", route => route.fulfill({ status: 200, contentType: "application/json", body: '{"status":"ok"}' }));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  await page.getByRole("button", { name: "New intake", exact: true }).click();
  const panel = page.getByRole("region", { name: "Import existing hospital claim" });
  await panel.getByLabel("Provider organization ID").fill(provider);
  await panel.getByLabel("Source billing system or EHR").fill("HOSPITAL_EHR");
  await panel.getByLabel("FHIR Claim JSON file").setInputFiles({ name: "claim.json", mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({ resourceType: "Claim", id: "EHR-IMPORTED-1", item: [{ sequence: 1 }] })) });
  await panel.getByRole("button", { name: "Import into A01" }).click();
  await expect(panel.getByRole("status")).toContainText(intake);
  await page.getByRole("button", { name: "Approval queue", exact: true }).click();
  page.on("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "Approve and register canonical claim", exact: true }).click();
  await expect(page.getByText(`Canonical claim ${canonical} registered. It is available to A02 without creating a dispute.`)).toBeVisible();
  await page.getByRole("button", { name: "A02 analysis", exact: true }).click();
  const analysis = page.getByRole("region", { name: "Registered canonical claim analysis" });
  await analysis.getByLabel("Provider organization ID").fill(provider);
  await analysis.getByRole("button", { name: "Load registered claims" }).click();
  await analysis.getByRole("combobox", { name: "Registered claim", exact: true }).selectOption(canonical);
  await analysis.getByRole("button", { name: "Run A02 on registered claim" }).click();
  await expect(analysis.getByRole("status")).toContainText("Persisted A02 analysis version 1");
  expect(imported && registered && analyzed).toBe(true);
});
