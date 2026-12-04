# PY-02 Mock OCR adapter

PY-02 keeps its native digital-document path: PDF text extraction with `pypdf`,
DOCX extraction with `python-docx`, then the existing classifier and field
extractor. A registered mock OCR fixture is used only for an explicitly selected
synthetic image fixture or when a PDF has no embedded text. A readable digital
PDF is never replaced with fixture values.

The adapter implements the provider-neutral `OCRAdapter` protocol and returns
the validated Pydantic `OCRResult` contract. Its provider and mode are both
reported as `MOCK_OCR`; this is deterministic fixture simulation, not OCR.
Existing `extracted_fields`, field candidates, conflicts, and source references
remain compatible with PY-03, and the central workflow order is unchanged.

PY-03 receives claim ID, service date, billed/allowed/paid amounts, diagnosis
codes, and page-aware source evidence through its existing mapping. PY-04 and
PY-06 consume the extracted billed/allowed/paid amounts. The current downstream
contracts do not interpret CARC/RARC or compare the extracted adjustment
amount; PY-02 preserves those values for display or a later, separately scoped
downstream enhancement.

## Fixture selection

Fixture selection requires both an exact allowlisted filename and its matching
`MOCK_OCR_FIXTURE=<fixture-id>` marker in the uploaded bytes. Images are limited
to JPG/JPEG and PNG. The registered fixtures are:

| Filename | Fixture | Scenario |
|---|---|---|
| `mock-ocr-eob.pdf` | `scanned-eob` | Two-page EOB, financial fields, CARC/RARC |
| `mock-ocr-era.png` | `era-remittance` | ERA financial fields and CARC/RARC |
| `mock-ocr-denial-letter.jpg` | `denial-letter` | Denial-letter claim details |
| `mock-ocr-missing-fields.pdf` | `missing-fields` | Partial EOB |
| `mock-ocr-conflicting-values.png` | `conflicting-values` | Billed-amount conflict across pages |
| `mock-ocr-low-confidence.jpg` | `low-confidence` | Low-confidence EOB fields |
| `mock-ocr-unreadable.pdf` | `unreadable` | Unreadable scanned PDF |

Unregistered names or mismatched markers do not receive simulated values. A
non-fixture image returns a reviewable PY-02 processing error; no production OCR
provider is configured.

## Result example

Amounts are `Decimal` values in the Pydantic model. The JSON-friendly nested
`ocr_result` uses decimal strings and labels all simulated output:

```json
{
  "document_id": "workflow-document-id",
  "document_type": "EOB",
  "extraction_provider": "MOCK_OCR",
  "extraction_mode": "MOCK_OCR",
  "claim_id": "MOCK-CLM-EOB-1001",
  "billed_amount": "1500.00",
  "carc_codes": ["45"],
  "rarc_codes": ["N1"],
  "field_confidence": {"claim_id": 0.94, "billed_amount": 0.94},
  "source_references": [
    {
      "field_name": "paid_amount",
      "page_number": 2,
      "source_snippet": "paid_amount: 900.00",
      "value": "900.00",
      "source_type": "MOCK_FIXTURE"
    }
  ],
  "missing_fields": [],
  "conflicting_fields": [],
  "extraction_status": "SUCCESS"
}
```

CARC/RARC descriptions are explicitly marked as fixture-only simulated text;
they are not official code definitions.

## Tests

Run the focused checks from the repository root:

```powershell
& '.venv\Scripts\python.exe' -B -m pytest -p no:cacheprovider `
  tests\unit\test_mock_ocr_adapter.py `
  tests\unit\test_document_intelligence_agent.py `
  tests\unit\test_document_intelligence_graph.py `
  tests\unit\test_document_extraction_service.py `
  tests\unit\test_document_classification_service.py `
  tests\integration\test_payer_preidr_mock_ocr.py
```

All fixture data is synthetic and these tests do not access PostgreSQL.

## Limitations and replacement

The mock does not render or inspect image pixels, perform OCR, interpret actual
remittance codes, or establish that a claim value is true. It returns controlled
fixture data only. Low-confidence, missing, conflicting, and unreadable results
remain marked for review.

To replace it, implement the existing `OCRAdapter.extract` protocol with a real
provider that returns `OCRResult`. Swap the adapter at the PY-02 extraction
boundary; retain the result schema and the existing downstream `extracted_fields`
and source-reference mappings. No downstream agent or workflow sequence change
is required.
