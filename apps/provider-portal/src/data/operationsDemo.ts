export interface DemoDispute {
  id: string;
  reference: string;
  payer: string;
  claimCount: number;
  disputedAmount: number;
  status: "Negotiation" | "Evidence review" | "Ready for review";
  dueLabel: string;
  priority: "High" | "Normal";
  owner: string;
  service: string;
}

export const DEMO_DISPUTES: DemoDispute[] = [
  { id: "demo-01", reference: "DEMO-DSP-2048", payer: "Northstar Health Plan", claimCount: 3, disputedAmount: 28450, status: "Negotiation", dueLabel: "In 4 days", priority: "High", owner: "Maya Chen", service: "Emergency medicine" },
  { id: "demo-02", reference: "DEMO-DSP-2052", payer: "Meridian Commercial", claimCount: 2, disputedAmount: 17620, status: "Evidence review", dueLabel: "In 9 days", priority: "Normal", owner: "Jordan Patel", service: "Radiology" },
  { id: "demo-03", reference: "DEMO-DSP-2061", payer: "Summit Benefits", claimCount: 1, disputedAmount: 9400, status: "Ready for review", dueLabel: "In 13 days", priority: "Normal", owner: "Unassigned", service: "Anesthesia" },
  { id: "demo-04", reference: "DEMO-DSP-2070", payer: "Northstar Health Plan", claimCount: 4, disputedAmount: 41280, status: "Evidence review", dueLabel: "In 2 days", priority: "High", owner: "Avery Morgan", service: "Emergency medicine" },
];

export const DEMO_PAYER_METRICS = [
  { payer: "Northstar", rate: 74, volume: 128, color: "#2563a6" },
  { payer: "Meridian", rate: 68, volume: 96, color: "#3b82a0" },
  { payer: "Summit", rate: 61, volume: 74, color: "#7184a2" },
  { payer: "Cedar", rate: 56, volume: 51, color: "#8aa09a" },
];

export const DEMO_RECOVERY_TREND = [
  { month: "Jun", amount: 38 }, { month: "Jul", amount: 44 },
  { month: "Aug", amount: 42 }, { month: "Sep", amount: 58 },
  { month: "Oct", amount: 64 }, { month: "Nov", amount: 71 },
];

export const DEMO_TASKS = [
  { id: "T-14", title: "Confirm negotiation response window", dispute: "DEMO-DSP-2070", due: "Today", owner: "Avery Morgan", urgent: true, done: false },
  { id: "T-18", title: "Review contract benchmark evidence", dispute: "DEMO-DSP-2048", due: "Tomorrow", owner: "Maya Chen", urgent: true, done: false },
  { id: "T-22", title: "Complete evidence checklist", dispute: "DEMO-DSP-2052", due: "Nov 21", owner: "Jordan Patel", urgent: false, done: false },
  { id: "T-25", title: "Confirm claim grouping", dispute: "DEMO-DSP-2061", due: "Nov 25", owner: "Unassigned", urgent: false, done: true },
];

export const DEMO_ACTIVITY = [
  { id: "A-1", title: "A02 analysis completed", detail: "DEMO-CLM-1042 Â· Snapshot v3", when: "Today, 10:42 AM", type: "Analysis" },
  { id: "A-2", title: "Evidence marked for review", detail: "DEMO-DSP-2052 Â· Clinical note", when: "Today, 9:16 AM", type: "Evidence" },
  { id: "A-3", title: "Negotiation response recorded", detail: "DEMO-DSP-2048 Â· Local demo action", when: "Yesterday", type: "Negotiation" },
];

export const DEMO_AGENTS = [
  { id: "A01", name: "Claim Intake & Validation", state: "Implemented", detail: "FHIR normalization, validation, references and duplicate review", input: "FHIR Claim", output: "Staged claim" },
  { id: "A02", name: "Claim Analysis", state: "Implemented", detail: "Financial, consistency, remittance and anomaly analysis", input: "Persisted claim", output: "Versioned analysis" },
  { id: "A03", name: "Underpayment Detection", state: "Implemented", detail: "Deterministic assessment against verified benchmarks", input: "Persisted A02 snapshot", output: "Assessment & findings" },
  { id: "A04", name: "CARC/RARC Intelligence", state: "Placeholder", detail: "Contextual adjustment-code interpretation", input: "Remittance codes", output: "Interpretation" },
  { id: "A05", name: "Federal IDR Eligibility", state: "Placeholder", detail: "Versioned deterministic eligibility rules", input: "Canonical dispute", output: "Eligibility assessment" },
  { id: "A06", name: "Deadline Intelligence", state: "Placeholder", detail: "Deterministic deadline calculations", input: "Dispute events", output: "Deadlines" },
  { id: "A07", name: "Batching Intelligence", state: "Placeholder", detail: "Deterministic grouping with optional suggestions", input: "Eligible claims", output: "Batch proposal" },
];

export const DEMO_INTEGRATIONS = [
  { id: "claims", name: "Claims management system", provider: "FHIR R4", status: "Not connected", description: "Claim intake contract is available. Connection credentials and sync status are not configured in this UI." },
  { id: "remit", name: "Remittance processing", provider: "835 / normalized evidence", status: "Backend route pending", description: "The backend adapter exists, but is not exposed by the active API app or connected to this portal." },
  { id: "identity", name: "Identity & access", provider: "Application session", status: "Connected", description: "Current session and permissions are supplied by the authentication API." },
];
