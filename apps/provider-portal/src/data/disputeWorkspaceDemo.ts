export type DemoUnderpaymentState = "Potential underpayment" | "No variance identified" | "Needs evidence review";

export interface DemoDisputeClaim {
  id: string;
  reference: string;
  service: string;
  serviceDate: string;
  status: string;
  financials: {
    billed: number;
    allowed: number;
    paid: number;
    patientResponsibility: number;
    currency: string;
  };
  a02: { reference: string; version: number; status: "Completed" | "Pending"; completedAt: string | null };
  a03: { assessmentReference: string | null; state: DemoUnderpaymentState; sampleAmount: number | null; explanation: string };
}

export interface DemoDisputeEvidence {
  id: string;
  title: string;
  kind: "Remittance" | "Contract" | "Clinical" | "Policy";
  linkedClaim: string;
  reviewState: "Verified" | "Review needed" | "Reference only";
  updatedAt: string;
  note: string;
}

export interface DemoTimelineEvent {
  id: string;
  date: string;
  title: string;
  detail: string;
  actor: string;
  kind: "Intake" | "Analysis" | "Evidence" | "Negotiation" | "Task";
}

export interface DemoWorkspaceDeadline {
  id: string;
  label: string;
  due: string;
  owner: string;
  state: "Upcoming" | "Attention" | "Complete";
}

export interface DemoDisputeWorkspaceRecord {
  disputeId: string;
  eligibility: { state: "Not assessed"; detail: string; owner: string };
  claims: DemoDisputeClaim[];
  evidence: DemoDisputeEvidence[];
  negotiation: DemoTimelineEvent[];
  activity: DemoTimelineEvent[];
  deadlines: DemoWorkspaceDeadline[];
}

const claim = (
  id: string,
  reference: string,
  service: string,
  serviceDate: string,
  billed: number,
  allowed: number,
  paid: number,
  patientResponsibility: number,
  a02Reference: string,
  a02Version: number,
  a02Date: string,
  underpayment: DemoDisputeClaim["a03"]
): DemoDisputeClaim => ({
  id,
  reference,
  service,
  serviceDate,
  status: "Canonical · persisted in sample",
  financials: { billed, allowed, paid, patientResponsibility, currency: "USD" },
  a02: { reference: a02Reference, version: a02Version, status: "Completed", completedAt: a02Date },
  a03: underpayment,
});

export const DEMO_DISPUTE_WORKSPACES: Record<string, DemoDisputeWorkspaceRecord> = {
  "demo-01": {
    disputeId: "demo-01",
    eligibility: { state: "Not assessed", detail: "A05 is not connected. This workspace does not determine Federal IDR eligibility or filing readiness.", owner: "Provider review required" },
    claims: [
      claim("dc-1042", "DEMO-CLM-1042", "Emergency evaluation", "2026-10-18", 8500, 4200, 3800, 400, "DEMO-A02-1042-v3", 3, "Nov 12, 2026 · 10:42 AM", { assessmentReference: "DEMO-A03-1042-v1", state: "Potential underpayment", sampleAmount: 400, explanation: "Illustrative comparison to a verified contract benchmark in this mock record. Review source evidence before operational use." }),
      claim("dc-1049", "DEMO-CLM-1049", "CT imaging", "2026-10-18", 10250, 6600, 6600, 0, "DEMO-A02-1049-v2", 2, "Nov 11, 2026 · 2:16 PM", { assessmentReference: "DEMO-A03-1049-v1", state: "No variance identified", sampleAmount: null, explanation: "Sample assessment record shows no contractual variance for the reviewed line." }),
      claim("dc-1056", "DEMO-CLM-1056", "Emergency facility", "2026-10-18", 9700, 5100, 4900, 200, "DEMO-A02-1056-v1", 1, "Nov 10, 2026 · 9:05 AM", { assessmentReference: "DEMO-A03-1056-v1", state: "Needs evidence review", sampleAmount: 200, explanation: "Illustrative variance is pending a reviewer check of the linked remittance and contractual rate evidence." }),
    ],
    evidence: [
      { id: "DEMO-E-1008", title: "835 remittance advice", kind: "Remittance", linkedClaim: "DEMO-CLM-1042", reviewState: "Verified", updatedAt: "Nov 12, 2026", note: "Sample reference only; no document is attached." },
      { id: "DEMO-E-1011", title: "Executed rate schedule", kind: "Contract", linkedClaim: "DEMO-CLM-1042", reviewState: "Review needed", updatedAt: "Nov 10, 2026", note: "Benchmark verification is represented for demonstration; source document is not available." },
      { id: "DEMO-E-1016", title: "Emergency department record", kind: "Clinical", linkedClaim: "DEMO-CLM-1056", reviewState: "Review needed", updatedAt: "Nov 08, 2026", note: "Sample evidence row; clinical documentation is not stored in this frontend." },
      { id: "DEMO-E-1020", title: "Payer policy excerpt", kind: "Policy", linkedClaim: "All claims", reviewState: "Reference only", updatedAt: "Nov 05, 2026", note: "Contextual reference; not proof of contractual underpayment." },
    ],
    negotiation: [
      { id: "neg-01", date: "Nov 14, 2026 · 3:10 PM", title: "Initial position drafted", detail: "Sample note: request review of the contracted emergency evaluation rate.", actor: "Maya Chen · demo", kind: "Negotiation" },
      { id: "neg-02", date: "Nov 13, 2026 · 11:25 AM", title: "Payer response window noted", detail: "Illustrative timeline entry; no payer communication is connected.", actor: "Maya Chen · demo", kind: "Negotiation" },
    ],
    activity: [
      { id: "act-01", date: "Nov 14, 2026 · 3:10 PM", title: "Negotiation position drafted", detail: "A local sample event for the workspace.", actor: "Maya Chen · demo", kind: "Negotiation" },
      { id: "act-02", date: "Nov 12, 2026 · 10:42 AM", title: "A02 snapshot completed", detail: "DEMO-A02-1042-v3 · persisted snapshot is represented by sample data.", actor: "Workflow · demo", kind: "Analysis" },
      { id: "act-03", date: "Nov 10, 2026 · 4:30 PM", title: "Contract evidence review requested", detail: "Sample review assignment; no task service is connected.", actor: "Jordan Patel · demo", kind: "Evidence" },
      { id: "act-04", date: "Nov 08, 2026 · 9:12 AM", title: "Canonical claim group assembled", detail: "Three illustrative canonical claim records.", actor: "A01 · demo", kind: "Intake" },
    ],
    deadlines: [
      { id: "dl-01", label: "Negotiation response window", due: "In 4 days · Nov 19, 2026", owner: "Maya Chen", state: "Attention" },
      { id: "dl-02", label: "Contract evidence review", due: "Tomorrow · Nov 16, 2026", owner: "Jordan Patel", state: "Upcoming" },
      { id: "dl-03", label: "Confirm claim grouping", due: "Complete · Nov 12, 2026", owner: "Maya Chen", state: "Complete" },
    ],
  },
  "demo-02": {
    disputeId: "demo-02",
    eligibility: { state: "Not assessed", detail: "Eligibility rules and submission windows require A05 and verified case facts. Neither is available in this demo workspace.", owner: "Provider review required" },
    claims: [
      claim("dc-1086", "DEMO-CLM-1086", "Diagnostic radiology", "2026-09-22", 9800, 5200, 4800, 400, "DEMO-A02-1086-v2", 2, "Nov 09, 2026 · 1:18 PM", { assessmentReference: "DEMO-A03-1086-v1", state: "Potential underpayment", sampleAmount: 400, explanation: "Illustrative benchmark variance; confirm contract, coding, and remittance evidence." }),
      claim("dc-1093", "DEMO-CLM-1093", "Advanced imaging", "2026-09-22", 7820, 4300, 4300, 0, "DEMO-A02-1093-v1", 1, "Nov 07, 2026 · 10:30 AM", { assessmentReference: "DEMO-A03-1093-v1", state: "No variance identified", sampleAmount: null, explanation: "Sample assessment record shows no contractual variance for the reviewed line." }),
    ],
    evidence: [
      { id: "DEMO-E-2011", title: "835 remittance advice", kind: "Remittance", linkedClaim: "DEMO-CLM-1086", reviewState: "Verified", updatedAt: "Nov 11, 2026", note: "Sample reference only; no document is attached." },
      { id: "DEMO-E-2014", title: "Imaging rate exhibit", kind: "Contract", linkedClaim: "DEMO-CLM-1093", reviewState: "Review needed", updatedAt: "Nov 10, 2026", note: "Sample contract reference; verification is not represented as completed." },
    ],
    negotiation: [{ id: "neg-20", date: "Nov 12, 2026 · 2:20 PM", title: "Negotiation not started", detail: "No sample payer exchange is recorded for this dispute.", actor: "Workflow · demo", kind: "Negotiation" }],
    activity: [{ id: "act-20", date: "Nov 09, 2026 · 1:18 PM", title: "A02 snapshot completed", detail: "DEMO-A02-1086-v2.", actor: "Workflow · demo", kind: "Analysis" }, { id: "act-21", date: "Nov 08, 2026 · 8:40 AM", title: "Evidence review opened", detail: "Sample workflow event.", actor: "Jordan Patel · demo", kind: "Evidence" }],
    deadlines: [{ id: "dl-20", label: "Complete evidence checklist", due: "In 9 days · Nov 24, 2026", owner: "Jordan Patel", state: "Upcoming" }],
  },
  "demo-03": {
    disputeId: "demo-03",
    eligibility: { state: "Not assessed", detail: "No eligibility decision is available. Refer to an authorized reviewer and the applicable A05 workflow when connected.", owner: "Unassigned" },
    claims: [claim("dc-1128", "DEMO-CLM-1128", "Anesthesia", "2026-10-02", 9400, 3900, 3600, 300, "DEMO-A02-1128-v1", 1, "Nov 06, 2026 · 4:05 PM", { assessmentReference: "DEMO-A03-1128-v1", state: "Needs evidence review", sampleAmount: 300, explanation: "Illustrative finding awaiting contract benchmark and remittance evidence review." })],
    evidence: [{ id: "DEMO-E-3018", title: "Anesthesia remittance", kind: "Remittance", linkedClaim: "DEMO-CLM-1128", reviewState: "Review needed", updatedAt: "Nov 07, 2026", note: "Sample reference only." }],
    negotiation: [{ id: "neg-30", date: "Nov 08, 2026 · 9:00 AM", title: "Negotiation not started", detail: "No sample payer exchange is recorded for this dispute.", actor: "Workflow · demo", kind: "Negotiation" }],
    activity: [{ id: "act-30", date: "Nov 06, 2026 · 4:05 PM", title: "A02 snapshot completed", detail: "DEMO-A02-1128-v1.", actor: "Workflow · demo", kind: "Analysis" }],
    deadlines: [{ id: "dl-30", label: "Assign dispute owner", due: "In 13 days · Nov 28, 2026", owner: "Unassigned", state: "Upcoming" }],
  },
  "demo-04": {
    disputeId: "demo-04",
    eligibility: { state: "Not assessed", detail: "This illustrative dispute has no Federal IDR eligibility assessment. A05 decisions are not made by this frontend.", owner: "Avery Morgan · sample" },
    claims: [
      claim("dc-1201", "DEMO-CLM-1201", "Emergency facility", "2026-10-28", 11800, 6100, 5600, 500, "DEMO-A02-1201-v2", 2, "Nov 13, 2026 · 8:40 AM", { assessmentReference: "DEMO-A03-1201-v1", state: "Potential underpayment", sampleAmount: 500, explanation: "Illustrative benchmark finding; confirm rate provenance and adjudication evidence." }),
      claim("dc-1208", "DEMO-CLM-1208", "Emergency evaluation", "2026-10-28", 10600, 5700, 5700, 0, "DEMO-A02-1208-v1", 1, "Nov 12, 2026 · 12:02 PM", { assessmentReference: "DEMO-A03-1208-v1", state: "No variance identified", sampleAmount: null, explanation: "Sample assessment record shows no contractual variance for the reviewed line." }),
      claim("dc-1215", "DEMO-CLM-1215", "CT imaging", "2026-10-28", 10200, 5400, 5000, 400, "DEMO-A02-1215-v1", 1, "Nov 12, 2026 · 11:15 AM", { assessmentReference: "DEMO-A03-1215-v1", state: "Needs evidence review", sampleAmount: 400, explanation: "Illustrative finding pending source evidence validation." }),
      claim("dc-1222", "DEMO-CLM-1222", "Emergency facility", "2026-10-28", 8680, 4780, 4780, 0, "DEMO-A02-1222-v1", 1, "Nov 11, 2026 · 3:55 PM", { assessmentReference: "DEMO-A03-1222-v1", state: "No variance identified", sampleAmount: null, explanation: "Sample assessment record shows no contractual variance for the reviewed line." }),
    ],
    evidence: [
      { id: "DEMO-E-4010", title: "835 remittance advice", kind: "Remittance", linkedClaim: "DEMO-CLM-1201", reviewState: "Verified", updatedAt: "Nov 13, 2026", note: "Sample reference only." },
      { id: "DEMO-E-4012", title: "Emergency services rate sheet", kind: "Contract", linkedClaim: "DEMO-CLM-1215", reviewState: "Review needed", updatedAt: "Nov 12, 2026", note: "Sample rate sheet; source file is not attached." },
      { id: "DEMO-E-4016", title: "Clinical documentation index", kind: "Clinical", linkedClaim: "All claims", reviewState: "Review needed", updatedAt: "Nov 10, 2026", note: "Index only; not a clinical record." },
    ],
    negotiation: [{ id: "neg-40", date: "Nov 14, 2026 · 9:05 AM", title: "Response window approaching", detail: "Sample task reminder; no external communication is connected.", actor: "Avery Morgan · demo", kind: "Negotiation" }],
    activity: [{ id: "act-40", date: "Nov 14, 2026 · 9:05 AM", title: "Response window reminder added", detail: "Sample workflow event.", actor: "Avery Morgan · demo", kind: "Task" }, { id: "act-41", date: "Nov 13, 2026 · 8:40 AM", title: "A02 snapshot completed", detail: "DEMO-A02-1201-v2.", actor: "Workflow · demo", kind: "Analysis" }, { id: "act-42", date: "Nov 10, 2026 · 3:00 PM", title: "Evidence review opened", detail: "Sample workflow event.", actor: "Avery Morgan · demo", kind: "Evidence" }],
    deadlines: [{ id: "dl-40", label: "Negotiation response window", due: "In 2 days · Nov 17, 2026", owner: "Avery Morgan", state: "Attention" }, { id: "dl-41", label: "Clinical evidence review", due: "Tomorrow · Nov 16, 2026", owner: "Avery Morgan", state: "Upcoming" }],
  },
};

export function getDemoDisputeWorkspace(disputeId: string): DemoDisputeWorkspaceRecord {
  return DEMO_DISPUTE_WORKSPACES[disputeId] ?? DEMO_DISPUTE_WORKSPACES["demo-01"];
}
