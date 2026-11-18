import { DEMO_DISPUTES } from "./operationsDemo";
import { getDemoDisputeWorkspace } from "./disputeWorkspaceDemo";
import { DEMO_NEGOTIATIONS } from "./negotiationDemo";

export interface DemoRevenueClaimRecord {
  claimReference: string;
  disputeId: string;
  disputeReference: string;
  payer: string;
  claimStatus: string;
  serviceDate: string;
  billed: number;
  allowed: number;
  paid: number;
  patientResponsibility: number;
  currency: string;
  a02Reference: string;
  a02Version: number;
  a03Reference: string | null;
  a03State: string;
  a03SampleAmount: number | null;
  benchmarkCategory: string;
}

export interface DemoPayerPerformanceRow {
  payer: string;
  claimVolume: number;
  billed: number;
  allowed: number;
  paid: number;
  patientResponsibility: number;
  potentialFindingCount: number;
  potentialUnderpaymentSample: number;
  disputeVolume: number;
  negotiationStatuses: string[];
  recoveredAmount: null;
}

export const DEMO_REVENUE_CLAIMS: DemoRevenueClaimRecord[] = DEMO_DISPUTES.flatMap((dispute) =>
  getDemoDisputeWorkspace(dispute.id).claims.map((claim) => ({
    claimReference: claim.reference,
    disputeId: dispute.id,
    disputeReference: dispute.reference,
    payer: dispute.payer,
    claimStatus: claim.status,
    serviceDate: claim.serviceDate,
    billed: claim.financials.billed,
    allowed: claim.financials.allowed,
    paid: claim.financials.paid,
    patientResponsibility: claim.financials.patientResponsibility,
    currency: claim.financials.currency,
    a02Reference: claim.a02.reference,
    a02Version: claim.a02.version,
    a03Reference: claim.a03.assessmentReference,
    a03State: claim.a03.state,
    a03SampleAmount: claim.a03.sampleAmount,
    benchmarkCategory: getDemoDisputeWorkspace(dispute.id).evidence.some((item) => item.kind === "Contract" && (item.linkedClaim === claim.reference || item.linkedClaim === "All claims")) ? "Contract reference" : "No linked benchmark reference",
  })),
);

export const DEMO_PAYER_PERFORMANCE: DemoPayerPerformanceRow[] = DEMO_DISPUTES.reduce<DemoPayerPerformanceRow[]>((rows, dispute) => {
  const claims = DEMO_REVENUE_CLAIMS.filter((claim) => claim.payer === dispute.payer);
  if (rows.some((row) => row.payer === dispute.payer)) return rows;
  const associatedNegotiations = DEMO_NEGOTIATIONS.filter((item) => item.payer === dispute.payer);
  rows.push({
    payer: dispute.payer,
    claimVolume: claims.length,
    billed: claims.reduce((sum, item) => sum + item.billed, 0),
    allowed: claims.reduce((sum, item) => sum + item.allowed, 0),
    paid: claims.reduce((sum, item) => sum + item.paid, 0),
    patientResponsibility: claims.reduce((sum, item) => sum + item.patientResponsibility, 0),
    potentialFindingCount: claims.filter((item) => item.a03State === "Potential underpayment" || item.a03State === "Needs evidence review").length,
    potentialUnderpaymentSample: claims.reduce((sum, item) => sum + (item.a03SampleAmount ?? 0), 0),
    disputeVolume: DEMO_DISPUTES.filter((item) => item.payer === dispute.payer).length,
    negotiationStatuses: [...new Set(associatedNegotiations.map((item) => item.status))],
    recoveredAmount: null,
  });
  return rows;
}, []);

export interface DemoRevenueFilters {
  startDate: string;
  endDate: string;
  payer: string;
  claimStatus: string;
  disputeStatus: string;
  financialCategory: string;
  search: string;
}

export function getFilteredDemoClaims(filters: DemoRevenueFilters): DemoRevenueClaimRecord[] {
  return DEMO_REVENUE_CLAIMS.filter((claim) => {
    const dispute = DEMO_DISPUTES.find((item) => item.id === claim.disputeId);
    const query = `${claim.claimReference} ${claim.disputeReference} ${claim.payer} ${claim.a02Reference} ${claim.a03Reference ?? ""}`.toLowerCase();
    const financialMatch = filters.financialCategory === "All financial" || filters.financialCategory === "Claim financials"
      || (filters.financialCategory === "Potential underpayment" && (claim.a03State === "Potential underpayment" || claim.a03State === "Needs evidence review"))
      || (filters.financialCategory === "Contract benchmark" && claim.benchmarkCategory !== "No linked benchmark reference")
      || (filters.financialCategory === "Negotiation amounts" && DEMO_NEGOTIATIONS.some((item) => item.disputeId === claim.disputeId && (item.providerProposedAmount !== null || item.payerOfferedAmount !== null)));
    return claim.serviceDate >= filters.startDate && claim.serviceDate <= filters.endDate
      && (filters.payer === "All payers" || claim.payer === filters.payer)
      && (filters.claimStatus === "All claim statuses" || claim.claimStatus === filters.claimStatus)
      && (filters.disputeStatus === "All dispute statuses" || dispute?.status === filters.disputeStatus)
      && financialMatch && query.includes(filters.search.trim().toLowerCase());
  });
}

export function getFilteredDemoPayers(filters: DemoRevenueFilters): DemoPayerPerformanceRow[] {
  const filteredClaims = getFilteredDemoClaims(filters);
  const filteredDisputes = DEMO_DISPUTES.filter((dispute) => filteredClaims.some((claim) => claim.disputeId === dispute.id));
  const payers = [...new Set(filteredClaims.map((claim) => claim.payer))];
  return payers.map((payer) => {
    const claims = filteredClaims.filter((claim) => claim.payer === payer);
    const disputes = filteredDisputes.filter((dispute) => dispute.payer === payer);
    const negotiations = DEMO_NEGOTIATIONS.filter((item) => disputes.some((dispute) => item.disputeId === dispute.id));
    return {
      payer,
      claimVolume: claims.length,
      billed: claims.reduce((sum, item) => sum + item.billed, 0),
      allowed: claims.reduce((sum, item) => sum + item.allowed, 0),
      paid: claims.reduce((sum, item) => sum + item.paid, 0),
      patientResponsibility: claims.reduce((sum, item) => sum + item.patientResponsibility, 0),
      potentialFindingCount: claims.filter((item) => item.a03State === "Potential underpayment" || item.a03State === "Needs evidence review").length,
      potentialUnderpaymentSample: claims.reduce((sum, item) => sum + (item.a03SampleAmount ?? 0), 0),
      disputeVolume: disputes.length,
      negotiationStatuses: [...new Set(negotiations.map((item) => item.status))],
      recoveredAmount: null,
    };
  });
}

export const DEMO_REVENUE_TRENDS = {
  potentialUnderpayment: [
    { month: "Aug", amount: 16 }, { month: "Sep", amount: 19 }, { month: "Oct", amount: 23 }, { month: "Nov", amount: 22 },
  ],
  disputeValues: [
    { range: "Under $10k", count: 1 }, { range: "$10k–$25k", count: 1 }, { range: "$25k–$40k", count: 1 }, { range: "$40k+", count: 1 },
  ],
  historicalFinancials: [
    { month: "Aug", billed: 60, allowed: 32, paid: 29 }, { month: "Sep", billed: 72, allowed: 38, paid: 35 },
    { month: "Oct", billed: 81, allowed: 45, paid: 41 }, { month: "Nov", billed: 76, allowed: 42, paid: 39 },
  ],
};

export const DEMO_REVENUE_OUTCOMES = {
  confirmedRecoveredAmount: null as number | null,
  note: "No confirmed recovery amount is exposed by the current frontend services.",
};

export const DEMO_REVENUE_SUMMARY = {
  billed: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.billed, 0),
  allowed: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.allowed, 0),
  paid: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.paid, 0),
  patientResponsibility: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.patientResponsibility, 0),
  potentialUnderpaymentAmount: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.potentialUnderpaymentSample, 0),
  potentialFindingCount: DEMO_PAYER_PERFORMANCE.reduce((sum, item) => sum + item.potentialFindingCount, 0),
  disputedAmount: DEMO_DISPUTES.reduce((sum, item) => sum + item.disputedAmount, 0),
  negotiatedAmount: DEMO_NEGOTIATIONS.reduce((sum, item) => sum + (item.status === "Accepted" || item.status === "Closed" ? item.negotiatedAmount ?? 0 : 0), 0),
  acceptedOfferAmount: DEMO_NEGOTIATIONS.reduce((sum, item) => sum + (item.status === "Accepted" ? item.negotiatedAmount ?? 0 : 0), 0),
  assessedUnderpaymentAmount: null as number | null,
  confirmedRecoveredAmount: null as number | null,
};
