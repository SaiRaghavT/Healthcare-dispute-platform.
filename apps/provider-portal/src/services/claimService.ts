import { requestJson } from "./api/client";
import type {
  ClaimIntakeDetailResponse,
  ClaimIntakeListResponse,
  HealthResponse,
  UnifiedClaimListResponse,
} from "../types/providerPreidr";

const BASE = "/api/v1/provider-preidr";

export const claimService = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/health");
  },

  listStagedClaims(params: {
    intake_status?: string;
    source_system?: string;
    source_claim_id?: string;
    limit?: number;
    offset?: number;
  }): Promise<ClaimIntakeListResponse> {
    const query = new URLSearchParams();
    if (params.intake_status) query.set("intake_status", params.intake_status);
    if (params.source_system) query.set("source_system", params.source_system);
    if (params.source_claim_id) query.set("source_claim_id", params.source_claim_id);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return requestJson<ClaimIntakeListResponse>(
      `${BASE}/claim-intakes${qs ? `?${qs}` : ""}`
    );
  },

  listClaims(params: {
    source_type?: "STAGED" | "CANONICAL";
    intake_status?: string;
    search?: string;
    limit?: number;
    offset?: number;
  }): Promise<UnifiedClaimListResponse> {
    const query = new URLSearchParams();
    if (params.source_type) query.set("source_type", params.source_type);
    if (params.intake_status) query.set("intake_status", params.intake_status);
    if (params.search) query.set("search", params.search);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    return requestJson<UnifiedClaimListResponse>(
      `${BASE}/claims?${query.toString()}`
    );
  },

  getStagedClaim(intakeId: string): Promise<ClaimIntakeDetailResponse> {
    return requestJson<ClaimIntakeDetailResponse>(
      `${BASE}/claim-intakes/${encodeURIComponent(intakeId)}`
    );
  },
};
