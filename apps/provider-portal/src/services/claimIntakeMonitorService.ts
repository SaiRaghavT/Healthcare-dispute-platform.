import type { ClaimIntakeDetailResponse, ClaimIntakeLineResponse, ClaimIntakeSummaryResponse } from "../types/providerPreidr";
import { requestJson } from "./api/client";

interface Registration {
  intake_id: string;
  canonical_claim_id: string;
  registration_version: number;
  resource_version: string | null;
  registered_at: string;
  supersedes_canonical_claim_id: string | null;
}

export interface IntakeMonitorPage {
  items: ClaimIntakeSummaryResponse[];
  counts: Record<string, number>;
  total: number;
  configuration_available: boolean;
  sources: {
    provider_organization_id: string;
    source_system: string;
    configured: boolean | null;
    last_successful_receipt: string | null;
  }[];
}

export interface IntakeMonitorDetail {
  intake: ClaimIntakeDetailResponse;
  source_claim: {
    provenance?: { resource_version?: string | null };
    selected_business_identifier?: { value?: string } | null;
    patient_reference?: string;
    provider_reference?: string;
    payer_reference?: string;
    date_of_service?: string;
    billed_amount?: string | number;
    currency?: string;
    diagnoses?: unknown[];
    lines?: (Pick<ClaimIntakeLineResponse, "line_number" | "service_code" | "service_date" | "source_net_amount" | "currency"> & {
      service_period?: { start?: string; end?: string };
      modifier_concepts?: { selected?: { code?: string }; coding: { code?: string }[] }[];
    })[];
  };
  registrations: Registration[];
  related_receipts: Pick<ClaimIntakeSummaryResponse, "intake_id" | "intake_status" | "claim_received_date">[];
  review_events: { event_type: string; occurred_at: string; outcome: string | null; automatic_registration: boolean | null }[];
  adjudications: {
    adjudication_id: string;
    active_for_payment: boolean;
    evidence: {
      claim_status_code?: string;
      payer_claim_control_number?: string | null;
      payer_paid_amount?: { amount: string; currency: string } | null;
      payer_reported_allowed_amount?: { amount: string; currency: string } | null;
    };
  }[];
  a02_ready: boolean;
}

const base = "/api/v1/provider-preidr/claim-intake-monitor";
export const claimIntakeMonitorService = {
  list: (limit: number, offset: number) =>
    requestJson<IntakeMonitorPage>(`${base}?limit=${limit}&offset=${offset}`),
  listExplorer: (limit: number, offset: number) =>
    requestJson<Pick<IntakeMonitorPage, "items" | "total">>(`${base}?explorer=true&limit=${limit}&offset=${offset}`),
  detail: (id: string) => requestJson<IntakeMonitorDetail>(`${base}/${encodeURIComponent(id)}`),
};
