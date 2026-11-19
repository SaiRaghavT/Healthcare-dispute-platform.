import { requestJson } from "./api/client";
import type { CanonicalClaimRecord, CanonicalAnalysisRecord } from "./canonicalClaimContract";
import { encodeExternalClaimEnvelope } from "./canonicalClaimContract";
export type { CanonicalClaimRecord, CanonicalAnalysisRecord } from "./canonicalClaimContract";
export { parseExternalClaimFile } from "./canonicalClaimContract";

const base = "/api/v1/provider-preidr/organizations";
const tenant = (id: string) => `${base}/${encodeURIComponent(id)}`;
export const canonicalClaimService = {
  importClaim(provider: string, sourceSystem: string, claim: unknown) {
    return requestJson<{ intake_id: string; intake_status: string }>(`${tenant(provider)}/claim-imports`, {
      method: "POST", body: JSON.stringify({ source_system: sourceSystem, claim }),
    });
  },
  importClaimText(provider: string, sourceSystem: string, originalText: string) {
    return requestJson<{ intake_id: string; intake_status: string }>(`${tenant(provider)}/claim-submissions?source_system=${encodeURIComponent(sourceSystem)}`, {
      method: "POST", body: encodeExternalClaimEnvelope(sourceSystem, originalText),
    });
  },
  list(provider: string) {
    return requestJson<{ items: CanonicalClaimRecord[] }>(`${tenant(provider)}/canonical-claims`);
  },
  analyze(provider: string, claim: string) {
    return requestJson<CanonicalAnalysisRecord>(`${tenant(provider)}/canonical-claims/${encodeURIComponent(claim)}/analysis`, { method: "POST" });
  },
  associateRemittance(provider: string, claim: string, record: string) {
    return requestJson<{ decision_id: string; status: string }>(`${tenant(provider)}/canonical-claims/${encodeURIComponent(claim)}/remittance-associations`, {
      method: "POST", body: JSON.stringify({ adjudication_record_id: record }),
    });
  },
  linkDispute(provider: string, claim: string, disputeId: string, reason: string) {
    return requestJson<{ dispute_claim_id: string; idempotent: boolean }>(`${tenant(provider)}/canonical-claims/${encodeURIComponent(claim)}/dispute-link`, {
      method: "POST", body: JSON.stringify({ dispute_id: disputeId, reason }),
    });
  },
  history(provider: string, claim: string) {
    return requestJson<{ items: CanonicalAnalysisRecord[] }>(`${tenant(provider)}/canonical-claims/${encodeURIComponent(claim)}/analysis/history`);
  },
};

