export type TaskCategory =
  | "Claim Review"
  | "Evidence Review"
  | "Remittance Review"
  | "Underpayment Review"
  | "Eligibility Review"
  | "Dispute Preparation"
  | "Negotiation"
  | "General Follow-up";

export type TaskStatus = "Not Started" | "In Progress" | "Pending Review" | "Completed" | "Blocked";
export type TaskPriority = "High" | "Normal" | "Low";

export interface DeadlineCenterTask {
  id: string;
  title: string;
  description: string;
  disputeId: string;
  disputeReference: string;
  claimReference: string | null;
  category: TaskCategory;
  owner: string;
  priority: TaskPriority;
  dueDate: string;
  status: TaskStatus;
  nextAction: string;
  supportingEvidence: string[];
  notes: string;
  activity: { id: string; date: string; title: string; detail: string; actor: string; kind: "Task" }[];
}

export interface DeadlineCenterDeadline {
  id: string;
  reference: string;
  disputeId: string;
  disputeReference: string;
  category: string;
  dueDate: string;
  source: string;
  assessmentStatus: "Not Assessed";
  lastUpdated: string;
}

export const DEADLINE_DEMO_AS_OF = "2026-11-15";
export const DEADLINE_DEMO_CURRENT_USER = "Avery Morgan";

const task = (id: string, title: string, description: string, disputeId: string, disputeReference: string, claimReference: string | null, category: TaskCategory, owner: string, priority: TaskPriority, dueDate: string, status: TaskStatus, nextAction: string, supportingEvidence: string[] = []): DeadlineCenterTask => ({
  id, title, description, disputeId, disputeReference, claimReference, category, owner, priority, dueDate, status, nextAction, supportingEvidence, notes: "",
  activity: [{ id: `${id}-created`, date: "2026-11-14T10:00:00", title: "Demo task added", detail: "Illustrative local task record; no task service is connected.", actor: `${owner} · demo`, kind: "Task" }],
});

export const DEMO_DEADLINE_TASKS: DeadlineCenterTask[] = [
  task("T-14", "Confirm negotiation response window", "Review the sample negotiation reminder and confirm the applicable source with an authorized reviewer.", "demo-04", "DEMO-DSP-2070", "DEMO-CLM-1201", "Negotiation", "Avery Morgan", "High", "2026-11-15", "In Progress", "Confirm source and record the reviewer outcome."),
  task("T-18", "Review contract benchmark evidence", "Review the illustrative rate exhibit reference for the linked dispute.", "demo-01", "DEMO-DSP-2048", "DEMO-CLM-1042", "Evidence Review", "Maya Chen", "High", "2026-11-16", "Pending Review", "Open the evidence reference in Evidence Center.", ["DEMO-E-1014"]),
  task("T-22", "Complete evidence checklist", "Review the sample evidence references and record any missing items locally.", "demo-02", "DEMO-DSP-2052", "DEMO-CLM-1086", "Evidence Review", "Jordan Patel", "Normal", "2026-11-21", "Not Started", "Review evidence completeness."),
  task("T-25", "Confirm claim grouping", "Review the illustrative claim grouping information. This is not an A07 assessment.", "demo-03", "DEMO-DSP-2061", "DEMO-CLM-1128", "Dispute Preparation", "Unassigned", "Low", "2026-11-25", "Completed", "No further local action recorded."),
  task("T-28", "Review remittance reference", "Check the 835-related demonstration reference and matching context.", "demo-02", "DEMO-DSP-2052", "DEMO-CLM-1086", "Remittance Review", "Jordan Patel", "Normal", "2026-11-18", "In Progress", "Compare the source reference with the persisted remittance service when available.", ["DEMO-E-2011"]),
  task("T-31", "Review potential underpayment finding", "Read the existing A03 reference and supporting context. Do not rerun analysis from this task center.", "demo-03", "DEMO-DSP-2061", "DEMO-CLM-1128", "Underpayment Review", "Avery Morgan", "High", "2026-11-19", "Pending Review", "Open the dispute workspace and review the A03 reference."),
  task("T-34", "Request eligibility assessment", "Federal IDR eligibility remains Not Assessed in this frontend.", "demo-04", "DEMO-DSP-2070", null, "Eligibility Review", "Avery Morgan", "High", "2026-11-20", "Blocked", "Use an authorized A05 workflow when available."),
  task("T-37", "Confirm claim record details", "Check the associated demo claim reference against the canonical claim workspace.", "demo-01", "DEMO-DSP-2048", "DEMO-CLM-1042", "Claim Review", "Maya Chen", "Low", "2026-11-23", "Not Started", "Open Claims Workspace and verify the claim reference."),
  task("T-41", "Follow up on missing contract source", "Capture a follow-up note for the sample contract evidence source.", "demo-04", "DEMO-DSP-2070", "DEMO-CLM-1215", "General Follow-up", "Avery Morgan", "Normal", "2026-11-14", "Not Started", "Record source details after reviewer confirmation.", ["DEMO-E-4012"]),
  task("T-44", "Prepare dispute review packet", "Collect the listed references before the next manual dispute review.", "demo-01", "DEMO-DSP-2048", null, "Dispute Preparation", "Maya Chen", "Normal", "2026-11-27", "In Progress", "Open the dispute workspace and review outstanding items."),
];

export const DEMO_DEADLINE_RECORDS: DeadlineCenterDeadline[] = [
  { id: "dl-10", reference: "DEMO-A06-10", disputeId: "demo-01", disputeReference: "DEMO-DSP-2048", category: "Review reminder", dueDate: "2026-11-19", source: "Demo reminder fixture · no A06 assessment", assessmentStatus: "Not Assessed", lastUpdated: "2026-11-14" },
  { id: "dl-20", reference: "DEMO-A06-20", disputeId: "demo-02", disputeReference: "DEMO-DSP-2052", category: "Evidence review reminder", dueDate: "2026-11-24", source: "Demo reminder fixture · no A06 assessment", assessmentStatus: "Not Assessed", lastUpdated: "2026-11-14" },
  { id: "dl-30", reference: "DEMO-A06-30", disputeId: "demo-03", disputeReference: "DEMO-DSP-2061", category: "Owner assignment reminder", dueDate: "2026-11-28", source: "Demo reminder fixture · no A06 assessment", assessmentStatus: "Not Assessed", lastUpdated: "2026-11-14" },
  { id: "dl-40", reference: "DEMO-A06-40", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", category: "Negotiation review reminder", dueDate: "2026-11-17", source: "Demo reminder fixture · no A06 assessment", assessmentStatus: "Not Assessed", lastUpdated: "2026-11-14" },
  { id: "dl-41", reference: "DEMO-A06-41", disputeId: "demo-04", disputeReference: "DEMO-DSP-2070", category: "Clinical evidence review reminder", dueDate: "2026-11-16", source: "Demo reminder fixture · no A06 assessment", assessmentStatus: "Not Assessed", lastUpdated: "2026-11-14" },
];
