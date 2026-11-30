import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALLOWED_EXTENSIONS,
  MAX_FILE_SIZE_BYTES,
  DOCUMENT_CATEGORY_LABELS,
  getLatestIntelligenceResult,
  type ClaimDocumentItem,
  type DocumentIntelligenceResult,
} from './documentsApi.ts';

test('A08 constants match backend validation constraints', () => {
  // Max size is 25 MB
  assert.equal(MAX_FILE_SIZE_BYTES, 25 * 1024 * 1024);

  // Supported extensions
  assert.ok(ALLOWED_EXTENSIONS.includes('.pdf'));
  assert.ok(ALLOWED_EXTENSIONS.includes('.png'));
  assert.ok(ALLOWED_EXTENSIONS.includes('.jpg'));
  assert.ok(ALLOWED_EXTENSIONS.includes('.jpeg'));
  assert.ok(ALLOWED_EXTENSIONS.includes('.docx'));
  assert.ok(ALLOWED_EXTENSIONS.includes('.xlsx'));
  assert.equal(ALLOWED_EXTENSIONS.length, 6);
});

test('A08 document category labels cover all required categories', () => {
  assert.equal(DOCUMENT_CATEGORY_LABELS.CLINICAL_RECORD, 'Medical Records / Encounter Notes');
  assert.equal(DOCUMENT_CATEGORY_LABELS.EOB_REMITTANCE, 'EOB / Remittance Advice (835)');
  assert.equal(DOCUMENT_CATEGORY_LABELS.CONTRACT_DOCUMENT, 'Contract / Payer Agreement Schedule');
  assert.equal(DOCUMENT_CATEGORY_LABELS.ADDITIONAL_SUPPORTING_EVIDENCE, 'Itemized Bill / Supporting Evidence');
  assert.equal(DOCUMENT_CATEGORY_LABELS.PRIOR_AUTHORIZATION, 'Prior Authorization Record');
  assert.equal(DOCUMENT_CATEGORY_LABELS.DENIAL_LETTER, 'Payer Denial Letter / Notice');
  assert.equal(DOCUMENT_CATEGORY_LABELS.APPEAL_RESPONSE, 'Internal Appeal Determination');
  assert.equal(DOCUMENT_CATEGORY_LABELS.OTHER, 'Other Supporting Document');
});

test('getLatestIntelligenceResult returns null when document has no A09 runs', () => {
  const doc: ClaimDocumentItem = {
    document_id: 'doc-100',
    organization_id: 'org-100',
    document_type: 'CLINICAL_RECORD',
    document_name: 'chart.pdf',
    filename: 'chart.pdf',
    document_category: 'CLINICAL_RECORD',
    mime_type: 'application/pdf',
    storage_uri: 'storage/doc-100.pdf',
    content_sha256: 'abc123hash',
    file_size_bytes: 4096,
    created_at: '2026-11-25T10:00:00Z',
    metadata: {},
  };

  const result = getLatestIntelligenceResult(doc);
  assert.equal(result, null);
});

test('getLatestIntelligenceResult resolves the latest A09 run from metadata', () => {
  const run1: DocumentIntelligenceResult = {
    document_id: 'doc-100',
    classification: 'OTHER',
    classification_confidence: 0.5,
    extracted_entities: [],
    page_count: 1,
    ocr_preview: 'Page 1 text',
    indexed_chunk_count: 1,
    processing_status: 'PARTIAL',
    processing_warnings: ['CLASSIFICATION_FAILED'],
    processed_at: '2026-11-25T10:05:00Z',
  };

  const run2: DocumentIntelligenceResult = {
    document_id: 'doc-100',
    classification: 'EOB',
    classification_confidence: 0.95,
    extracted_entities: [
      {
        field_name: 'billed_amount',
        extracted_value: '2500.00',
        confidence: 0.98,
        page_number: 1,
      },
    ],
    page_count: 2,
    ocr_preview: 'Page 1 and 2 text',
    indexed_chunk_count: 3,
    processing_status: 'COMPLETED',
    processing_warnings: [],
    processed_at: '2026-11-25T10:15:00Z',
  };

  const doc: ClaimDocumentItem = {
    document_id: 'doc-100',
    organization_id: 'org-100',
    document_type: 'EOB_REMITTANCE',
    document_name: 'eob.pdf',
    filename: 'eob.pdf',
    document_category: 'EOB_REMITTANCE',
    mime_type: 'application/pdf',
    storage_uri: 'storage/doc-100.pdf',
    content_sha256: 'eobhash123',
    file_size_bytes: 128000,
    created_at: '2026-11-25T10:00:00Z',
    metadata: {
      document_intelligence_runs: [run1, run2],
    },
  };

  const result = getLatestIntelligenceResult(doc);
  assert.notEqual(result, null);
  assert.equal(result?.classification, 'EOB');
  assert.equal(result?.classification_confidence, 0.95);
  assert.equal(result?.processing_status, 'COMPLETED');
  assert.equal(result?.extracted_entities.length, 1);
  assert.equal(result?.extracted_entities[0].field_name, 'billed_amount');
  assert.equal(result?.extracted_entities[0].extracted_value, '2500.00');
});

test('getLatestIntelligenceResult handles ERA classification with partial vector warning', () => {
  const eraRun: DocumentIntelligenceResult = {
    document_id: 'doc-era-1',
    classification: 'ERA',
    classification_confidence: 1.0,
    extracted_entities: [],
    page_count: 6,
    ocr_preview: 'Payer Remittance Advice',
    indexed_chunk_count: 0,
    processing_status: 'PARTIAL',
    processing_warnings: ['VECTOR_INDEXING_FAILED'],
    processed_at: '2026-11-25T14:50:00Z',
  };

  const doc: ClaimDocumentItem = {
    document_id: 'doc-era-1',
    organization_id: 'org-100',
    document_type: 'EOB_REMITTANCE',
    document_name: 'payer_143DF5DE_ERA.pdf',
    filename: 'payer_143DF5DE_ERA.pdf',
    document_category: 'EOB_REMITTANCE',
    mime_type: 'application/pdf',
    storage_uri: 'storage/doc-era-1.pdf',
    content_sha256: 'erahash123',
    file_size_bytes: 64000,
    created_at: '2026-11-25T14:49:00Z',
    metadata: {
      document_intelligence_runs: [eraRun],
    },
  };

  const result = getLatestIntelligenceResult(doc);
  assert.equal(result?.classification, 'ERA');
  assert.equal(result?.processing_status, 'PARTIAL');
  assert.deepEqual(result?.processing_warnings, ['VECTOR_INDEXING_FAILED']);
});
