import { request } from './api.ts';

export type DocumentCategory =
  | 'CLINICAL_RECORD'
  | 'PRIOR_AUTHORIZATION'
  | 'EOB_REMITTANCE'
  | 'DENIAL_LETTER'
  | 'APPEAL_RESPONSE'
  | 'CONTRACT_DOCUMENT'
  | 'MEDICAL_NECESSITY'
  | 'ADDITIONAL_SUPPORTING_EVIDENCE'
  | 'CASE_PACKET'
  | 'OTHER';

export const DOCUMENT_CATEGORY_LABELS: Record<DocumentCategory, string> = {
  CLINICAL_RECORD: 'Medical Records / Encounter Notes',
  EOB_REMITTANCE: 'EOB / Remittance Advice (835)',
  CONTRACT_DOCUMENT: 'Contract / Payer Agreement Schedule',
  ADDITIONAL_SUPPORTING_EVIDENCE: 'Itemized Bill / Supporting Evidence',
  PRIOR_AUTHORIZATION: 'Prior Authorization Record',
  DENIAL_LETTER: 'Payer Denial Letter / Notice',
  APPEAL_RESPONSE: 'Internal Appeal Determination',
  MEDICAL_NECESSITY: 'Certificate of Medical Necessity',
  CASE_PACKET: 'Consolidated Case Packet',
  OTHER: 'Other Supporting Document',
};

export const ALLOWED_EXTENSIONS = ['.pdf', '.png', '.jpg', '.jpeg', '.docx', '.xlsx'] as const;
export const MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024; // 25 MB backend limit

export interface ExtractedEntity {
  field_name: string;
  extracted_value: string;
  confidence: number;
  page_number: number;
  bounding_box?: number[] | null;
  source_context?: string | null;
}

export interface DocumentIntelligenceResult {
  document_id: string;
  claim_id?: string | null;
  classification: string;
  classification_confidence: number;
  extracted_entities: ExtractedEntity[];
  financial_validation?: {
    is_valid?: boolean;
    computed_patient_responsibility?: number;
    discrepancies?: string[];
    [key: string]: unknown;
  } | null;
  page_count: number;
  ocr_preview: string;
  indexed_chunk_count: number;
  processing_status: 'COMPLETED' | 'PARTIAL' | 'FAILED' | 'PROCESSING';
  processing_warnings: string[];
  processed_at: string;
}

export interface A08DocumentVersion {
  document_version_id: string;
  document_id: string;
  version_number: number;
  storage_uri: string;
  content_sha256: string;
  file_size_bytes: number;
  mime_type?: string | null;
  uploaded_by_user_id?: string | null;
  version_notes?: string | null;
  created_at?: string | null;
}

export interface ClaimDocumentItem {
  document_id: string;
  organization_id: string;
  claim_id?: string | null;
  dispute_id?: string | null;
  document_type: string;
  document_name: string;
  filename: string;
  document_category: string;
  mime_type: string;
  storage_uri: string;
  content_sha256: string;
  file_size_bytes: number;
  uploaded_by?: string | null;
  created_at: string;
  metadata?: {
    claim_id?: string;
    canonical_claim_id?: string;
    document_intelligence_runs?: DocumentIntelligenceResult[];
    [key: string]: unknown;
  };
  is_duplicate?: boolean;
}

export interface ClaimDocumentsResponse {
  agent_id: string;
  claim_id?: string | null;
  organization_id: string;
  documents: ClaimDocumentItem[];
  total_count: number;
  executed_at: string;
  status: string;
}

export interface A08UploadResponse {
  message: string;
  document_id: string;
  duplicate: boolean;
  checksum: string;
  storage_uri: string;
  claim_id?: string | null;
  dispute_id?: string | null;
  document_name?: string | null;
  document_type?: string | null;
}

export interface A09ProcessResponse {
  success: boolean;
  message: string;
  result: DocumentIntelligenceResult;
}

/**
 * Helper to extract the latest A09 intelligence run from a document's metadata.
 */
export function getLatestIntelligenceResult(doc: ClaimDocumentItem): DocumentIntelligenceResult | null {
  const runs = doc.metadata?.document_intelligence_runs;
  if (Array.isArray(runs) && runs.length > 0) {
    return runs[runs.length - 1];
  }
  return null;
}

/**
 * Fetch all documents associated with the selected canonical claim.
 */
export async function fetchClaimDocuments(
  claimId: string,
  organizationId?: string
): Promise<ClaimDocumentItem[]> {
  const headers: Record<string, string> = {};
  if (organizationId) {
    headers['X-Provider-Organization-ID'] = organizationId;
  }

  const response = await request<ClaimDocumentsResponse | { documents?: ClaimDocumentItem[] }>(
    `/api/v1/provider-preidr/documents/claim/${claimId}`,
    { headers }
  );
  return response.documents ?? [];
}

/**
 * Ingest and associate an evidentiary document via Agent A08.
 */
export async function uploadClaimDocument(
  claimId: string,
  file: File,
  category: DocumentCategory,
  organizationId?: string,
  disputeId?: string | null,
  notes?: string
): Promise<A08UploadResponse> {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('document_type', category);
  formData.append('claim_id', claimId);
  if (disputeId) formData.append('dispute_id', disputeId);
  if (notes) formData.append('notes', notes);

  const headers: Record<string, string> = {};
  if (organizationId) {
    headers['X-Provider-Organization-ID'] = organizationId;
  }

  return request<A08UploadResponse>('/api/v1/provider-preidr/documents/upload', {
    method: 'POST',
    headers,
    body: formData,
  });
}

/**
 * Explicitly trigger Agent A09 Document Intelligence on a persisted A08 document.
 * MUST be user-invoked and NEVER run automatically.
 */
export async function processDocumentWithA09(
  documentId: string,
  organizationId?: string
): Promise<A09ProcessResponse> {
  const headers: Record<string, string> = {};
  if (organizationId) {
    headers['X-Provider-Organization-ID'] = organizationId;
  }

  return request<A09ProcessResponse>(
    `/api/v1/provider-preidr/document-intelligence/process/${documentId}`,
    {
      method: 'POST',
      headers,
    }
  );
}

/**
 * Retrieve document version history for audit and immutability tracking.
 */
export async function fetchDocumentVersions(
  documentId: string,
  organizationId?: string
): Promise<A08DocumentVersion[]> {
  const headers: Record<string, string> = {};
  if (organizationId) {
    headers['X-Provider-Organization-ID'] = organizationId;
  }

  const response = await request<{ versions: A08DocumentVersion[] }>(
    `/api/v1/provider-preidr/documents/${documentId}/versions`,
    { headers }
  );
  return response.versions ?? [];
}
