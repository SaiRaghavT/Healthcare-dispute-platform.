import type { SourceType } from "./providerPreidr";

export type EvidenceCategory =
  | "Claim documents"
  | "Remittance evidence"
  | "EOB documents"
  | "835 records"
  | "Contract benchmarks"
  | "Medical records"
  | "Correspondence"
  | "Other supporting documents";

export type DemoEvidenceStatus =
  | "Received"
  | "Pending Review"
  | "Reviewed"
  | "Verified"
  | "Rejected"
  | "Missing Information";

export interface DemoEvidenceActivity {
  id: string;
  timestamp: string;
  action: string;
  actor: string;
  detail: string;
}

export interface DemoEvidenceRecord {
  id: string;
  title: string;
  category: EvidenceCategory;
  claimReference: string | null;
  disputeId: string | null;
  disputeReference: string | null;
  source: string;
  createdAt: string;
  illustrativeFormat: string;
  status: DemoEvidenceStatus;
  verificationRequired: boolean;
  metadata: Record<string, string>;
  notes: string[];
  serviceLines: string[];
  financialRelevance: { label: string; amount: number; currency: string; explanation: string } | null;
  remittance: {
    batchReference: string;
    transactionReference: string;
    adjudicationReference: string;
    reconciliationStatus: string;
    matchingStatus: string;
    billed: number;
    allowed: number;
    paid: number;
    currency: string;
  } | null;
  activity: DemoEvidenceActivity[];
  previewAvailable: false;
}

export type EvidenceNavigationContext =
  | { kind: "claim"; sourceType: SourceType; sourceId: string; claimReference: string; disputeId?: string | null }
  | { kind: "demo-dispute"; demoDisputeId: string; disputeReference: string }
  | { kind: "demo-readiness"; demoDisputeId: string; disputeReference: string; claimReference?: string };

