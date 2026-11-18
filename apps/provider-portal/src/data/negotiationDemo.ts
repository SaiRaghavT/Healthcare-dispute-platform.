import type { DemoTimelineEvent } from "./disputeWorkspaceDemo";

export type NegotiationStatus = "Not Started" | "Draft" | "Offer Submitted" | "Counteroffer Received" | "Under Review" | "Accepted" | "Rejected" | "Closed";
export type NegotiationOfferType = "Initial Offer" | "Revised Offer" | "Settlement Proposal" | "Good-Faith Offer";

export interface DemoNegotiationRecord {
  id: string;
  reference: string;
  disputeId: string;
  disputeReference: string;
  payer: string;
  provider: string;
  claimReferences: string[];
  originalDisputedAmount: number;
  providerProposedAmount: number | null;
  providerOfferDate?: string | null;
  payerOfferedAmount: number | null;
  negotiatedAmount: number | null;
  status: NegotiationStatus;
  owner: string;
  lastActivity: string;
  offerType: NegotiationOfferType;
  rationale: string;
  internalNotes: string;
  counterofferNotes: string | null;
  responseNotes: string;
  activity: DemoTimelineEvent[];
}

export interface NegotiationOfferDraft {
  amount: number;
  date: string;
  type: NegotiationOfferType;
  rationale: string;
  supportingEvidenceIds: string[];
  internalNotes: string;
}

export const DEMO_NEGOTIATIONS: DemoNegotiationRecord[] = [
  { id: "NG-2048-A", reference: "DEMO-NG-2048-A", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", payer: "Northstar Health Plan", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1042", "DEMO-CLM-1049", "DEMO-CLM-1056"], originalDisputedAmount: 28450, providerProposedAmount: 24000, providerOfferDate: "2026-11-12", payerOfferedAmount: 19900, negotiatedAmount: null, status: "Counteroffer Received", owner: "Maya Chen", lastActivity: "2026-11-14 3:10 PM · demo", offerType: "Initial Offer", rationale: "Review the contracted emergency service rate and supported claim records.", internalNotes: "Illustrative negotiation note; verify supporting records before use.", counterofferNotes: "Sample payer response reference. No communication was received or sent.", responseNotes: "", activity: [{ id: "ng-2048-a-1", date: "Nov 13, 2026 · 11:25 AM", title: "Negotiation created", detail: "Demonstration record created for UI review.", actor: "Workflow · demo", kind: "Negotiation" }, { id: "ng-2048-a-2", date: "Nov 14, 2026 · 3:10 PM", title: "Payer counteroffer received · demo", detail: "Illustrative payer amount; no actual payer communication exists.", actor: "Sample data · demo", kind: "Negotiation" }] },
  { id: "NG-2048-B", reference: "DEMO-NG-2048-B", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", payer: "Northstar Health Plan", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1042"], originalDisputedAmount: 12000, providerProposedAmount: 9800, payerOfferedAmount: null, negotiatedAmount: null, status: "Draft", owner: "Maya Chen", lastActivity: "2026-11-13 9:20 AM · demo", offerType: "Initial Offer", rationale: "Draft offer for illustrative review only.", internalNotes: "", counterofferNotes: null, responseNotes: "", activity: [{ id: "ng-2048-b-1", date: "Nov 13, 2026 · 9:20 AM", title: "Provider offer drafted · demo", detail: "Local sample record; no offer has been sent.", actor: "Maya Chen · demo", kind: "Negotiation" }] },
  { id: "NG-2052-A", reference: "DEMO-NG-2052-A", disputeId: "demo-02", disputeReference: "DEMO-DSP-2052", payer: "Meridian Commercial", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1086", "DEMO-CLM-1093"], originalDisputedAmount: 17620, providerProposedAmount: 15200, payerOfferedAmount: null, negotiatedAmount: null, status: "Offer Submitted", owner: "Jordan Patel", lastActivity: "2026-11-12 2:20 PM · demo", offerType: "Good-Faith Offer", rationale: "Review imaging benchmark references and claim documentation.", internalNotes: "Submitted state is illustrative only.", counterofferNotes: null, responseNotes: "", activity: [{ id: "ng-2052-a-1", date: "Nov 12, 2026 · 2:20 PM", title: "Offer submitted · demo", detail: "Displayed as a sample state; not transmitted to a payer.", actor: "Jordan Patel · demo", kind: "Negotiation" }] },
  { id: "NG-2052-B", reference: "DEMO-NG-2052-B", disputeId: "demo-02", disputeReference: "DEMO-DSP-2052", payer: "Meridian Commercial", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1093"], originalDisputedAmount: 8200, providerProposedAmount: 6900, payerOfferedAmount: 6100, negotiatedAmount: null, status: "Under Review", owner: "Jordan Patel", lastActivity: "2026-11-11 10:05 AM · demo", offerType: "Revised Offer", rationale: "Illustrative revised offer rationale.", internalNotes: "Review current evidence references.", counterofferNotes: "Sample counteroffer notes; no actual response exists.", responseNotes: "", activity: [{ id: "ng-2052-b-1", date: "Nov 11, 2026 · 10:05 AM", title: "Response under review · demo", detail: "Local review state only.", actor: "Jordan Patel · demo", kind: "Negotiation" }] },
  { id: "NG-2061-A", reference: "DEMO-NG-2061-A", disputeId: "demo-03", disputeReference: "DEMO-DSP-2061", payer: "Summit Benefits", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1128"], originalDisputedAmount: 9400, providerProposedAmount: 8100, payerOfferedAmount: 7600, negotiatedAmount: 7800, status: "Accepted", owner: "Avery Morgan", lastActivity: "2026-11-10 4:05 PM · demo", offerType: "Settlement Proposal", rationale: "Illustrative sample negotiation rationale.", internalNotes: "Outcome is fabricated demonstration data and not an actual settlement.", counterofferNotes: "Sample counteroffer details.", responseNotes: "Sample acceptance; no real agreement or payment is represented.", activity: [{ id: "ng-2061-a-1", date: "Nov 10, 2026 · 4:05 PM", title: "Accepted · demo outcome", detail: "Illustrative outcome; no real agreement or payer communication exists.", actor: "Sample data · demo", kind: "Negotiation" }] },
  { id: "NG-2070-A", reference: "DEMO-NG-2070-A", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", payer: "Northstar Health Plan", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1201", "DEMO-CLM-1215"], originalDisputedAmount: 41280, providerProposedAmount: 36000, payerOfferedAmount: 21500, negotiatedAmount: null, status: "Rejected", owner: "Avery Morgan", lastActivity: "2026-11-09 1:18 PM · demo", offerType: "Initial Offer", rationale: "Illustrative disputed service review.", internalNotes: "Sample rejected status; no actual communication exists.", counterofferNotes: "No payer response is available in a connected service.", responseNotes: "", activity: [{ id: "ng-2070-a-1", date: "Nov 09, 2026 · 1:18 PM", title: "Rejected · demo outcome", detail: "Illustrative status only; not an actual payer decision.", actor: "Sample data · demo", kind: "Negotiation" }] },
  { id: "NG-2070-B", reference: "DEMO-NG-2070-B", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", payer: "Northstar Health Plan", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1208", "DEMO-CLM-1222"], originalDisputedAmount: 20000, providerProposedAmount: 17600, payerOfferedAmount: 18200, negotiatedAmount: 18200, status: "Closed", owner: "Avery Morgan", lastActivity: "2026-11-08 11:00 AM · demo", offerType: "Revised Offer", rationale: "Illustrative completed negotiation record.", internalNotes: "Closed is a sample record state only.", counterofferNotes: "Illustrative response data.", responseNotes: "", activity: [{ id: "ng-2070-b-1", date: "Nov 08, 2026 · 11:00 AM", title: "Closed · demo record", detail: "Sample closure; not evidence of a real payer agreement.", actor: "Sample data · demo", kind: "Negotiation" }] },
  { id: "NG-2061-B", reference: "DEMO-NG-2061-B", disputeId: "demo-03", disputeReference: "DEMO-DSP-2061", payer: "Summit Benefits", provider: "Feuji Medical Group · demo", claimReferences: ["DEMO-CLM-1128"], originalDisputedAmount: 7100, providerProposedAmount: null, payerOfferedAmount: null, negotiatedAmount: null, status: "Not Started", owner: "Unassigned", lastActivity: "2026-11-07 9:00 AM · demo", offerType: "Initial Offer", rationale: "", internalNotes: "", counterofferNotes: null, responseNotes: "", activity: [{ id: "ng-2061-b-1", date: "Nov 07, 2026 · 9:00 AM", title: "Negotiation record created · demo", detail: "No offer activity is recorded in this sample.", actor: "Workflow · demo", kind: "Negotiation" }] },
];

export const DEMO_NEGOTIATION_ANALYTICS = {
  amountDistribution: [
    { range: "Under $10k", count: 3, color: "#60a5fa" },
    { range: "$10k–$20k", count: 2, color: "#2563a6" },
    { range: "$20k–$30k", count: 2, color: "#14b8a6" },
    { range: "$30k+", count: 1, color: "#f59e0b" },
  ],
  recoveryTrend: [
    { month: "Aug", proposed: 22, payer: 14 },
    { month: "Sep", proposed: 28, payer: 19 },
    { month: "Oct", proposed: 31, payer: 21 },
    { month: "Nov", proposed: 26, payer: 18 },
  ],
};
