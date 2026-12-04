const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const claimViews = {
  "": { stage: "intake", tab: "Overview" },
  remittance: { stage: "intake", tab: "Remittance" },
  documents: { stage: "intake", tab: "Documents" },
  "contract-pricing": { stage: "variance", tab: "Contract & Pricing" },
  "payment-variance": { stage: "variance", tab: "Payment Variance" },
  evidence: { stage: "pathway", tab: null },
  financials: { stage: "financials", tab: null },
  "idr-preparation": { stage: "idr", tab: null },
};

export function readWorkspaceRoute({ pathname, search }) {
  const path = pathname.replace(/\/+$/, "") || "/";
  const provider = new URLSearchParams(search).get("provider");
  const scope = { providerId: uuid.test(provider || "") ? provider.toLowerCase() : null };
  if (path === "/" || path === "/dashboard") return { ...scope, page: "dashboard" };
  if (path === "/claims") return { ...scope, page: "queue" };
  if (path === "/claims/import") return { ...scope, page: "intake" };
  const match = /^\/claims\/([^/]+)(?:\/([^/]+))?$/.exec(path);
  const view = match && Object.hasOwn(claimViews, match[2] || "") ? claimViews[match[2] || ""] : null;
  if (view && uuid.test(match[1])) {
    return { ...scope, page: "claim", claimId: match[1].toLowerCase(), ...view };
  }
  return { ...scope, page: "notFound" };
}

export function workspaceUrl({ page, claimId, providerId, stage = "intake", tab }) {
  let path = "/";
  if (page === "queue") path = "/claims";
  if (page === "intake") path = "/claims/import";
  if (page === "claim") {
    const view = Object.entries(claimViews).find(([, entry]) =>
      entry.stage === stage && (tab == null || entry.tab === tab)
    );
    path = `/claims/${claimId}${view?.[0] ? "/" + view[0] : ""}`;
  }
  return providerId ? `${path}?${new URLSearchParams({ provider: providerId })}` : path;
}
