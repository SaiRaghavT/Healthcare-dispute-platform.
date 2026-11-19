import { expect, test } from "@playwright/test";

test("A01 reviewer explicitly registers a new resource revision", async ({ page }) => {
  const provider = "d2000000-0000-4000-8000-000000000001";
  const receipt = "d2000000-0000-4000-8000-000000000002";
  const previous = "d2000000-0000-4000-8000-000000000003";
  let registered = false;
  let posts = 0;
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let body: unknown = { items: [], total: 0 };
    if (path.endsWith("/auth/refresh")) body = { expires_in: 3600, user: {
      user_id: "synthetic-reviewer", email: "synthetic@example.invalid", display_name: "Synthetic reviewer",
      roles: ["PROVIDER"], permissions: ["claim:view", "claim:approve", "analysis:view"],
    } };
    else if (path.endsWith("/claim-intakes/duplicate-review")) body = { items: registered ? [] : [{
      intake_id: receipt, source_system: "SYNTHETIC_EHR", source_claim_id: "SYNTHETIC-REVISION", resource_version: "vB",
    }] };
    else if (path.endsWith("/canonical-claims")) body = { items: [{
      canonical_claim_id: previous, intake_id: "old", provider_organization_id: provider,
      source_system: "SYNTHETIC_EHR", source_claim_id: "SYNTHETIC-REVISION", registration_version: 1,
      resource_version: "vA", claim: {}, registered_at: "2026-11-17T00:00:00Z",
    }] };
    else if (path.endsWith("/claim-intakes/" + receipt + "/revision-registration")) {
      const submitted = request.postDataJSON();
      expect(submitted.expected_previous_claim_id).toBe(previous);
      expect(submitted.comments).toBe("Synthetic revision reviewed");
      expect(submitted).not.toHaveProperty("dispute_id");
      posts++;
      registered = true;
      body = { canonical_claim_id: "new-synthetic-canonical", registration_version: 2 };
    } else if (request.method() === "POST" && !path.includes("/auth/")) {
      throw new Error("Unexpected automatic write: " + path);
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.route("**/health", route => route.fulfill({ status: 200, contentType: "application/json", body: '{"status":"ok"}' }));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  await page.getByRole("button", { name: "Approval queue", exact: true }).click();
  const panel = page.getByRole("region", { name: "Resource revision and duplicate review" });
  await panel.getByLabel("Provider organization ID").fill(provider);
  await panel.getByRole("button", { name: "Load revision review" }).click();
  await panel.getByRole("combobox", { name: "Receipt requiring review" }).selectOption(receipt);
  await panel.getByRole("combobox", { name: "Expected previous registration" }).selectOption(previous);
  await panel.getByLabel("Review reason").fill("Synthetic revision reviewed");
  page.on("dialog", dialog => dialog.accept());
  await panel.getByRole("button", { name: "Approve new resource revision" }).click();
  await expect(panel.getByRole("status")).toContainText("Registered revision 2");
  expect(posts).toBe(1);
});

