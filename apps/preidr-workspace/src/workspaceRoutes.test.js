import assert from "node:assert/strict";
import test from "node:test";
import { claimHref, claimStages, readWorkspaceRoute, stageHref, workspaceRoute, workspaceUrl } from "./workspaceRoutes.js";

const claimId = "10238fd1-cde9-4d00-a823-83de539d6b58";
const providerId = "2774cab3-5a3b-45fe-8032-3439b2b620f5";

test("pathname routes preserve provider scope and the selected claim tab", () => {
  const stageUrl = new URL(workspaceUrl({ page: "stage", stage: "pathway", chooseClaim: true, providerId }), "http://localhost");
  assert.deepEqual(readWorkspaceRoute(stageUrl), { page: "stage", stage: "pathway", chooseClaim: true, providerId });
  for (const tab of ["Contract & Pricing", "Payment Variance"]) {
    const claimUrl = new URL(workspaceUrl({ page: "claim", stage: "variance", claimId, providerId, tab }), "http://localhost");
    assert.deepEqual(readWorkspaceRoute(claimUrl), { page: "claim", stage: "variance", claimId, providerId, tab });
  }
});

test("all five stages have a landing page and a separate claim picker", () => {
  const links = claimStages.map(({ id }) => stageHref(id));
  assert.equal(new Set(links).size, 5);
  for (const { id } of claimStages) {
    assert.deepEqual(workspaceRoute(stageHref(id)), { page: "stage", stage: id });
    assert.deepEqual(workspaceRoute(stageHref(id, { chooseClaim: true })), {
      page: "stage", stage: id, chooseClaim: true,
    });
  }
});

test("claim links retain the claim, stage and provider on reload", () => {
  for (const { id } of claimStages) {
    assert.deepEqual(workspaceRoute(claimHref(claimId, id, providerId)), {
      page: "claim", claimId, stage: id, providerId,
    });
  }
});

test("unknown routes and malformed claim or provider IDs fall back to the dashboard", () => {
  for (const hash of ["", "#/stages/unknown", "#/claims/import/claim-analysis", `#/claims/${claimId}/claim-analysis?provider=unknown`]) {
    assert.deepEqual(workspaceRoute(hash), { page: "dashboard" });
  }
  assert.deepEqual(workspaceRoute("#/claims"), { page: "queue" });
  assert.deepEqual(workspaceRoute("#/claims/import"), { page: "intake" });
});
