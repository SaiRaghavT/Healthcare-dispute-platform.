import { expect, test } from "@playwright/test";

const stagedIntake = {
  intake_id: "e2e-staged-claim-001",
  source_system: "E2E DEMONSTRATION",
  source_claim_id: "DEMO-A02-001",
  claim_type: "PROFESSIONAL",
  claim_status: "DENIED",
  claim_created_date: "2026-10-01",
  claim_received_date: "2026-10-02T12:00:00Z",
  patient_id: null,
  provider_organization_id: null,
  payer_organization_id: null,
  date_of_service: "2026-09-15",
  billed_amount: "1250.00",
  allowed_amount: null,
  paid_amount: null,
  currency: "USD",
  intake_status: "READY_FOR_REVIEW",
  linked_dispute_claim_id: null,
  linked_dispute_id: null,
  created_at: "2026-10-02T12:00:00Z",
  updated_at: "2026-10-02T12:00:00Z",
};

test("staged A02 is explicitly labeled as a diagnostic preview and requires confirmation", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });

  await page.route("**/api/v1/auth/refresh", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        expires_in: 3600,
        user: {
          user_id: "e2e-user",
          email: "a02-e2e@example.invalid",
          display_name: "A02 E2E Reviewer",
          roles: ["ANALYST"],
          permissions: ["analysis:view", "analysis:execute"],
        },
      }),
    })
  );
  await page.route("**/health", (route) => route.fulfill({ status: 200, body: "ok" }));
  await page.route("**/api/v1/provider-preidr/claim-intakes**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [stagedIntake], total: 1, limit: 50, offset: 0 }),
    })
  );

  await page.route("**/api/v1/provider-preidr/claim-intakes/e2e-staged-claim-001/analysis", (route) =>
    route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "E2E demonstration: A02 backend is not connected." }),
    })
  );

  await page.goto("/");
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("button", { name: "A02 analysis" }).click();
  await page.locator("select").selectOption(stagedIntake.intake_id);

  await expect(page.getByText("Diagnostic preview only.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run Diagnostic Preview" })).toBeVisible();
  await page.getByRole("button", { name: "Run Diagnostic Preview" }).click();

  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Confirm Diagnostic Preview" })).toBeVisible();
  await expect(dialog.getByText(/not be used for production dispute decisions/)).toBeVisible();
  const execution = page.waitForRequest(
    (request) => request.method() === "POST" && request.url().includes("/claim-intakes/e2e-staged-claim-001/analysis")
  );
  await dialog.getByRole("button", { name: "Confirm & Run Diagnostic Preview" }).click();
  await execution;
  await expect(page.getByRole("alert").getByText("Analysis Execution Failed")).toBeVisible();

  const horizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(horizontalOverflow).toBe(false);
});
