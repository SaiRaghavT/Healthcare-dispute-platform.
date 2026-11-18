import { ApiError, requestJson } from "./api/client";
import { underpaymentEndpoints } from "./underpaymentEndpoints";
import type {
  UnderpaymentAssessmentDetailResponse,
  UnderpaymentAssessmentHistoryResponse,
  UnderpaymentAssessmentRequest,
} from "../types/providerPreidr";

export const underpaymentService = {
  executeIndependentAssessment(analysisId: string): Promise<UnderpaymentAssessmentDetailResponse> {
    return requestJson(`/api/v1/provider-preidr/canonical-analysis/${encodeURIComponent(analysisId)}/underpayment`, {
      method: "POST", body: "{}",
    });
  },
  independentHistory(analysisId: string): Promise<{ items: UnderpaymentAssessmentDetailResponse[] }> {
    return requestJson(`/api/v1/provider-preidr/canonical-analysis/${encodeURIComponent(analysisId)}/underpayment/history`);
  },
  /**
   * Execute A03 Underpayment Assessment via path parameter analysis_id.
   * Explicitly evaluates contractual benchmarks against the completed A02 ClaimAnalysis snapshot.
   */
  executeAssessment(
    analysisId: string,
    options: { includePufReferences?: boolean } = {}
  ): Promise<UnderpaymentAssessmentDetailResponse> {
    return requestJson<UnderpaymentAssessmentDetailResponse>(
      underpaymentEndpoints.executeAssessmentUrl(analysisId, options),
      { method: "POST" }
    );
  },

  /**
   * Alternative POST endpoint executing A03 via body payload.
   */
  executeAssessmentByBody(
    payload: UnderpaymentAssessmentRequest,
    options: { includePufReferences?: boolean } = {}
  ): Promise<UnderpaymentAssessmentDetailResponse> {
    return requestJson<UnderpaymentAssessmentDetailResponse>(
      underpaymentEndpoints.executeAssessmentByBodyUrl(options),
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    );
  },

  /**
   * Retrieve a specific underpayment assessment by its primary key ID.
   */
  getAssessmentById(
    assessmentId: string
  ): Promise<UnderpaymentAssessmentDetailResponse> {
    return requestJson<UnderpaymentAssessmentDetailResponse>(
      underpaymentEndpoints.getAssessmentByIdUrl(assessmentId)
    );
  },

  /**
   * Retrieve the latest active underpayment assessment for a given A02 analysis.
   * Returns null if no assessment has been executed yet (404).
   */
  async getLatestAssessment(
    analysisId: string
  ): Promise<UnderpaymentAssessmentDetailResponse | null> {
    try {
      return await requestJson<UnderpaymentAssessmentDetailResponse>(
        underpaymentEndpoints.getLatestAssessmentUrl(analysisId)
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        return null;
      }
      throw err;
    }
  },

  /**
   * Retrieve full version history of underpayment assessments for a given A02 analysis.
   */
  getAssessmentHistory(
    analysisId: string
  ): Promise<UnderpaymentAssessmentHistoryResponse> {
    return requestJson<UnderpaymentAssessmentHistoryResponse>(
      underpaymentEndpoints.getAssessmentHistoryUrl(analysisId)
    );
  },
};
