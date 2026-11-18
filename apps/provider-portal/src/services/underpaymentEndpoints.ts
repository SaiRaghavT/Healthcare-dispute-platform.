export const BASE_UNDERPAYMENT_PATH = "/api/v1/provider-preidr";

export const underpaymentEndpoints = {
  executeAssessmentUrl: (
    analysisId: string,
    options: { includePufReferences?: boolean } = {}
  ): string => {
    const includePuf = options.includePufReferences ?? true;
    const query = new URLSearchParams({
      include_puf_references: String(includePuf),
    });
    return `${BASE_UNDERPAYMENT_PATH}/analysis/${encodeURIComponent(analysisId)}/underpayment?${query.toString()}`;
  },

  executeAssessmentByBodyUrl: (
    options: { includePufReferences?: boolean } = {}
  ): string => {
    const includePuf = options.includePufReferences ?? true;
    const query = new URLSearchParams({
      include_puf_references: String(includePuf),
    });
    return `${BASE_UNDERPAYMENT_PATH}/underpayment/assess?${query.toString()}`;
  },

  getAssessmentByIdUrl: (assessmentId: string): string => {
    return `${BASE_UNDERPAYMENT_PATH}/underpayment/${encodeURIComponent(assessmentId)}`;
  },

  getLatestAssessmentUrl: (analysisId: string): string => {
    return `${BASE_UNDERPAYMENT_PATH}/analysis/${encodeURIComponent(analysisId)}/underpayment/latest`;
  },

  getAssessmentHistoryUrl: (analysisId: string): string => {
    return `${BASE_UNDERPAYMENT_PATH}/analysis/${encodeURIComponent(analysisId)}/underpayment/history`;
  },
};

