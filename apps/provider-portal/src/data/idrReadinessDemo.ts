export type ReadinessSectionKey =
  | "Claim information"
  | "A02 analysis"
  | "A03 underpayment findings"
  | "Evidence completeness"
  | "Federal IDR eligibility"
  | "Deadline information"
  | "Batching"
  | "Required actions";

export type ReadinessStatus =
  | "Complete"
  | "Incomplete"
  | "Pending Review"
  | "Not Assessed"
  | "Requires Attention"
  | "Not Applicable";

export interface ReadinessRequirementDefinition {
  id: string;
  section: ReadinessSectionKey;
  requirement: string;
  description: string;
}

export interface DemoReadinessCaseContext {
  providerName: string;
  assignedOwner: string;
  preparationStatus: string;
  lastUpdated: string;
  eligibility: {
    status: "Not Assessed";
    assessmentReference: null;
    lastAssessedAt: null;
    supportingInformation: string[];
    outstandingInformation: string[];
  };
  batching: {
    proposedGroup: string;
    status: "Suggested grouping · demo";
    rationale: string;
    outstandingInformation: string[];
  };
}

export const DEMO_IDR_READINESS_CASES: Record<string, DemoReadinessCaseContext> = {
  "demo-01": { providerName: "Northstar Sample Medical Group", assignedOwner: "Maya Chen", preparationStatus: "Evidence review · demo", lastUpdated: "Nov 14, 2026 · 3:10 PM", eligibility: { status: "Not Assessed", assessmentReference: null, lastAssessedAt: null, supportingInformation: ["Sample claim group is available for review."], outstandingInformation: ["No A05 assessment is connected.", "An authorized reviewer must confirm applicable case facts."] }, batching: { proposedGroup: "Emergency medicine · sample group A", status: "Suggested grouping · demo", rationale: "Claims share a sample service family and service date in this fixture. This is not an A07 grouping decision.", outstandingInformation: ["No A07 service or grouping decision is connected.", "Grouping criteria have not been assessed."] } },
  "demo-02": { providerName: "Meridian Sample Imaging Center", assignedOwner: "Jordan Patel", preparationStatus: "Evidence review · demo", lastUpdated: "Nov 12, 2026 · 2:20 PM", eligibility: { status: "Not Assessed", assessmentReference: null, lastAssessedAt: null, supportingInformation: ["Sample radiology claim group is available."], outstandingInformation: ["No A05 assessment is connected.", "Eligibility inputs have not been reviewed by an authorized assessor."] }, batching: { proposedGroup: "Radiology · sample group B", status: "Suggested grouping · demo", rationale: "The sample claims share a radiology service family. No batch eligibility rule is applied.", outstandingInformation: ["No A07 service or grouping decision is connected."] } },
  "demo-03": { providerName: "Summit Sample Anesthesia Partners", assignedOwner: "Unassigned", preparationStatus: "Needs evidence review · demo", lastUpdated: "Nov 08, 2026 · 9:00 AM", eligibility: { status: "Not Assessed", assessmentReference: null, lastAssessedAt: null, supportingInformation: ["One sample anesthesia claim is listed."], outstandingInformation: ["No A05 assessment is connected.", "An authorized reviewer must confirm applicable case facts."] }, batching: { proposedGroup: "Anesthesia · sample group C", status: "Suggested grouping · demo", rationale: "A single sample claim is shown. No batching eligibility or group optimization has been performed.", outstandingInformation: ["No A07 service or grouping decision is connected.", "Group size and criteria are not assessed."] } },
  "demo-04": { providerName: "Northstar Sample Emergency Care", assignedOwner: "Avery Morgan", preparationStatus: "Evidence review · demo", lastUpdated: "Nov 14, 2026 · 9:05 AM", eligibility: { status: "Not Assessed", assessmentReference: null, lastAssessedAt: null, supportingInformation: ["Sample claim records and evidence references are displayed."], outstandingInformation: ["No A05 assessment is connected.", "An authorized reviewer must confirm applicable case facts."] }, batching: { proposedGroup: "Emergency medicine · sample group D", status: "Suggested grouping · demo", rationale: "Claims share a sample service family and service date in this fixture. This is not an A07 grouping decision.", outstandingInformation: ["No A07 service or grouping decision is connected."] } },
};

export const IDR_READINESS_REQUIREMENTS: ReadinessRequirementDefinition[] = [
  { id: "claim-group", section: "Claim information", requirement: "Canonical claim group identified", description: "Confirm each claim belongs to this dispute and inspect its claim record." },
  { id: "a02-snapshots", section: "A02 analysis", requirement: "A02 snapshots available for review", description: "Read existing analysis references and status. This workspace never runs A02." },
  { id: "a03-assessments", section: "A03 underpayment findings", requirement: "A03 assessment references reviewed", description: "Inspect persisted assessment references and findings; do not treat them as eligibility findings." },
  { id: "evidence-review", section: "Evidence completeness", requirement: "Associated evidence references reviewed", description: "Confirm source documents and references with an authorized reviewer. Sample evidence is not an attached document." },
  { id: "federal-idr", section: "Federal IDR eligibility", requirement: "Federal IDR eligibility assessment", description: "Eligibility is not assessed in this frontend. An authorized backend assessment is required." },
  { id: "deadline-source", section: "Deadline information", requirement: "Deadline source and dates confirmed", description: "Only sample operational reminders are shown. No statutory deadlines are calculated here." },
  { id: "batching", section: "Batching", requirement: "Claim grouping assessed", description: "A07 owns batching decisions. Any grouping shown here is an illustrative suggestion only." },
  { id: "required-actions", section: "Required actions", requirement: "Outstanding review actions addressed", description: "Review evidence gaps and analysis findings; local acknowledgements do not persist." },
];
