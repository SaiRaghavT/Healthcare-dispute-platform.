const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

const claimViews = {
  "": { stage: "intake", tab: "Overview" },
  remittance: { stage: "intake", tab: "Remittance" },
  documents: { stage: "intake", tab: "Overview" },
  "contract-pricing": { stage: "variance", tab: "Contract & Pricing" },
  "payment-variance": { stage: "variance", tab: "Payment Variance" },
  evidence: { stage: "pathway", tab: null },
  deadlines: { stage: "pathway", tab: "Deadlines" },
  financials: { stage: "financials", tab: null },
  "idr-preparation": { stage: "idr", tab: null },
};

export function readWorkspaceRoute({ pathname, search, hash }) {
  if (hash?.startsWith("#/")) {
    const legacy = workspaceRoute(hash);
    return legacy.page === "claim" ? { ...legacy, tab: defaultTab(legacy.stage) } : legacy;
  }
  const path = pathname.replace(/\/+$/, "") || "/";
  const provider = new URLSearchParams(search).get("provider");
  const scope = { providerId: uuid.test(provider || "") ? provider.toLowerCase() : null };
  if (path === "/" || path === "/dashboard") return { ...scope, page: "dashboard" };
  if (path === "/claims") return { ...scope, page: "queue" };
  if (path === "/claims/import") return { ...scope, page: "intake" };
  const stagePath = /^\/stages\/([^/]+)(\/claims)?$/.exec(path);
  const stage = stagePath && claimStages.find(({ slug }) => slug === stagePath[1]);
  if (stage) return { ...scope, page: "stage", stage: stage.id, chooseClaim: Boolean(stagePath[2]) };
  const match = /^\/claims\/([^/]+)(?:\/([^/]+))?$/.exec(path);
  const view = match && Object.hasOwn(claimViews, match[2] || "") ? claimViews[match[2] || ""] : null;
  if (view && uuid.test(match[1])) {
    return { ...scope, page: "claim", claimId: match[1].toLowerCase(), ...view };
  }
  return { ...scope, page: "notFound" };
}

export function workspaceUrl({ page, claimId, providerId, stage = "intake", tab, chooseClaim }) {
  let path = "/";
  if (page === "queue") path = "/claims";
  if (page === "intake") path = "/claims/import";
  if (page === "stage") path = "/stages/" + slugFor(stage) + (chooseClaim ? "/claims" : "");
  if (page === "claim") {
    const view = Object.entries(claimViews).find(([, entry]) =>
      entry.stage === stage && (entry.tab === (tab ?? defaultTab(stage)))
    );
    path = `/claims/${claimId}${view?.[0] ? "/" + view[0] : ""}`;
  }
  return providerId ? `${path}?${new URLSearchParams({ provider: providerId })}` : path;
}

function defaultTab(stage) {
  return stage === "intake" ? "Overview" : stage === "variance" ? "Contract & Pricing" : null;
}

export const claimStages = [
  { id: "intake", slug: "claim-analysis", title: "Claim & Analysis" },
  { id: "variance", slug: "variance-root-cause", title: "Variance & Root Cause" },
  { id: "pathway", slug: "pathway-evidence", title: "Pathway & Evidence" },
  { id: "financials", slug: "financials-strategy", title: "Financials & Strategy" },
  { id: "idr", slug: "idr-preparation", title: "IDR Preparation" },
];

const slugFor = (id) => claimStages.find((stage) => stage.id === id).slug;

export function stageHref(stage, { chooseClaim = false } = {}) {
  return "#/stages/" + slugFor(stage) + (chooseClaim ? "/claims" : "");
}

export function claimHref(claimId, stage, providerId) {
  return `#/claims/${claimId}/${slugFor(stage)}?provider=${encodeURIComponent(providerId)}`;
}

export function workspaceRoute(hash) {
  const [path, query] = hash.replace(/^#/, "").split("?", 2);
  if (path === "/claims") return { page: "queue" };
  if (path === "/claims/import") return { page: "intake" };
  const segments = path.split("/");
  if (segments[1] === "stages" && (segments.length === 3 || (segments.length === 4 && segments[3] === "claims"))) {
    const stage = claimStages.find(({ slug }) => slug === segments[2]);
    if (stage) return segments.length === 4 ? { page: "stage", stage: stage.id, chooseClaim: true } : { page: "stage", stage: stage.id };
  }
  if (segments[1] === "claims" && segments.length === 4 && uuid.test(segments[2])) {
    const stage = claimStages.find(({ slug }) => slug === segments[3]);
    const providerId = new URLSearchParams(query).get("provider");
    if (stage && (!providerId || uuid.test(providerId))) {
      return { page: "claim", claimId: segments[2], stage: stage.id, providerId };
    }
  }
  return { page: "dashboard" };
}
