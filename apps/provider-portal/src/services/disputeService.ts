import { requestJson } from "./api/client";
import type {
  DisputeClaimListResponse,
  DisputeClaimResponse,
} from "../types/providerPreidr";

const BASE = "/api/v1/provider-preidr";

export const disputeService = {
  listDisputeClaims(
    disputeId: string,
    params: { limit?: number; offset?: number } = {}
  ): Promise<DisputeClaimListResponse> {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return requestJson<DisputeClaimListResponse>(
      `${BASE}/disputes/${encodeURIComponent(disputeId)}/claims${qs ? `?${qs}` : ""}`
    );
  },

  getDisputeClaim(
    disputeId: string,
    disputeClaimId: string
  ): Promise<DisputeClaimResponse> {
    return requestJson<DisputeClaimResponse>(
      `${BASE}/disputes/${encodeURIComponent(disputeId)}/claims/${encodeURIComponent(
        disputeClaimId
      )}`
    );
  },
};

