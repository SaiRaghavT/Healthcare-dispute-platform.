import { requestJson } from "./api/client";
import type {
  A02PipelineResult,
  ClaimAnalysisHistoryResponse,
  ClaimAnalysisRecord,
} from "../types/providerPreidr";

const BASE = "/api/v1/provider-preidr";

function newExecutionIdempotencyKey(): string {
  return `a02-${globalThis.crypto.randomUUID()}`;
}

export const analysisService = {
  runStagedAnalysis(intakeId: string): Promise<A02PipelineResult> {
    return requestJson<A02PipelineResult>(
      `${BASE}/claim-intakes/${encodeURIComponent(intakeId)}/analysis`,
      { method: "POST", headers: { "Idempotency-Key": newExecutionIdempotencyKey() } }
    );
  },

  runCanonicalAnalysis(disputeClaimId: string): Promise<A02PipelineResult> {
    return requestJson<A02PipelineResult>(
      `${BASE}/dispute-claims/${encodeURIComponent(disputeClaimId)}/analysis`,
      { method: "POST", headers: { "Idempotency-Key": newExecutionIdempotencyKey() } }
    );
  },

  getAnalysisById(analysisId: string): Promise<ClaimAnalysisRecord> {
    return requestJson<ClaimAnalysisRecord>(
      `${BASE}/analysis/${encodeURIComponent(analysisId)}`
    );
  },

  getLatestStagedAnalysis(intakeId: string): Promise<ClaimAnalysisRecord | null> {
    return requestJson<ClaimAnalysisRecord | null>(
      `${BASE}/claim-intakes/${encodeURIComponent(intakeId)}/analysis/latest`
    );
  },

  getLatestCanonicalAnalysis(disputeClaimId: string): Promise<ClaimAnalysisRecord | null> {
    return requestJson<ClaimAnalysisRecord | null>(
      `${BASE}/dispute-claims/${encodeURIComponent(disputeClaimId)}/analysis/latest`
    );
  },

  listStagedHistory(
    intakeId: string,
    params: { limit?: number; offset?: number } = {}
  ): Promise<ClaimAnalysisHistoryResponse> {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return requestJson<ClaimAnalysisHistoryResponse>(
      `${BASE}/claim-intakes/${encodeURIComponent(intakeId)}/analysis/history${
        qs ? `?${qs}` : ""
      }`
    );
  },

  listCanonicalHistory(
    disputeClaimId: string,
    params: { limit?: number; offset?: number } = {}
  ): Promise<ClaimAnalysisHistoryResponse> {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return requestJson<ClaimAnalysisHistoryResponse>(
      `${BASE}/dispute-claims/${encodeURIComponent(disputeClaimId)}/analysis/history${
        qs ? `?${qs}` : ""
      }`
    );
  },
};
