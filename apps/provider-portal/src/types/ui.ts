import type { ClaimAnalysisRecord, DisputeClaimResponse, SourceType } from "./providerPreidr";

export type NavSection =
  | "dashboard"
  | "claims-list"
  | "disputes"
  | "analysis-run"
  | "analysis-history"
  | "workflows"
  | "dispute-workspace"
  | "negotiation"
  | "idr-readiness"
  | "evidence"
  | "deadlines"
  | "payer-intelligence"
  | "integrations"
  | "developer"
  | "settings"
  | "audit";

export interface ServiceLineFormItem {
  key: string;
  procedureCode: string;
  procedureDescription: string;
  diagnosisCode: string;
  quantity: string;
  billedAmount: string;
  serviceDate: string;
  placeOfService: string;
}

export interface NewClaimFormData {
  submissionType: "NEW_CLAIM" | "EXISTING_DISPUTE";
  disputeId: string;
  claimNumber: string;
  sourceSystem: string;
  patientReference: string;
  providerReference: string;
  payerReference: string;
  dateOfService: string;
  placeOfService: string;
  claimType: string;
  claimStatus: string;
  totalBilledAmount: string;
  currency: string;
  lines: ServiceLineFormItem[];
}

export interface AppNotification {
  id: string;
  timestamp: string;
  title: string;
  detail: string;
  tone: "info" | "success" | "warning" | "error";
}

export interface SessionDisputeRecord {
  disputeId: string;
  claims: DisputeClaimResponse[];
  lastLoadedAt: string;
}

export interface DevTraceEntry {
  id: string;
  agent: "A01 Claim Intake" | "A02 Claim Analysis";
  action: string;
  inputSource: SourceType | "FHIR_JSON";
  sourceRef: string;
  status: "SUCCESS" | "ERROR";
  durationMs: number;
  summary: string;
  errorDetail?: string;
  timestamp: string;
}

export interface AppSettings {
  maskSensitiveRefs: boolean;
  confirmBeforeAnalysis: boolean;
  developerMode: boolean;
  defaultPageSize: number;
}

export interface CrossScreenSelection {
  sourceType: SourceType;
  sourceId: string;
  disputeId?: string | null;
  analysisId?: string | null;
  analysisRecord?: ClaimAnalysisRecord | null;
}

