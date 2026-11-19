# Provider Pre-IDR agent workflow

The agent connections in this document are the integration target. Develop and verify each agent separately before adding shared orchestration. Tests use synthetic persisted input records and do not need to execute upstream agents.

## Standalone agents

- `backend.app.a01:app` exposes provider intake, claim reads, and registration. Both provider submission endpoints register eligible new claims automatically. Replayed or conflicting receipts retain their existing identity and review status. Dispute linkage and remittance association remain in the combined API.

- `backend.app.a02:app` exposes A02 claim analysis. Its canonical API accepts a claim reference and reads the registered claim and accepted active payer remittance from persistence. A user must explicitly request execution. A02 writes a versioned analysis snapshot and source hash.
- `backend.app.a03:app` exposes A03 underpayment detection. It reads the exact saved A02 analysis, verifies its provenance, and resolves verified contractual benchmarks from persistence. A user must explicitly request execution. A03 persists its findings and preserves the referenced analysis version and hash.
- Both run under the existing authentication and tenant membership policy. Use an already authorized application identity. The combined portal API continues to expose the existing paths.
- Test mutating endpoints on a designated disposable PostgreSQL target. The local application database is not a test target by default.

Run the standalone A01 application with `python -m uvicorn backend.app.a01:app --host 127.0.0.1 --port 8001`. Before sending test claims, supply a trusted FHIR source configuration in the test process and use an authenticated principal with `claim:import` and active membership in that exact provider. The PostgreSQL acceptance suite requires an explicitly enabled disposable target at schema revision `20261118_0017` and a separately reviewed catalog SHA-256 pin.

## Future integration dependencies

| Agent | Inputs | Persisted output |
|---|---|---|
| A01 Claim Intake | Existing provider claim and trusted source metadata | Canonical claim, version, source hash, validation and duplicate findings |
| A08 Document Intake | A01 claim reference and provider documents | Original file versions and claim associations |
| A09 Document Intelligence | A08 originals and metadata | Classification, extraction and page-level evidence |
| A02 Claim Analysis | A01 claim, accepted active ERA/835 and applicable supporting facts | Versioned claim and service-line analysis snapshot |
| A11 Contract and Pricing | Verified contracts, rates, dates and claim context | Applicable verified contractual benchmarks |
| A03 Underpayment Detection | Exact persisted A02 snapshot and applicable verified A11 benchmarks | Deterministic findings and evidence references |
| A04 CARC/RARC Intelligence | A02 adjudication and authoritative code versions | Contextual explanations and source references |
| A05 Federal IDR Eligibility | Claim, adjudication, applicable rules and available evidence | Deterministic eligibility and rationale |
| A06 Deadline Intelligence | Trigger dates, correspondence and applicable rules | Deadlines, provenance and alerts |
| A10 Evidence Readiness | A08 inventory, A09 extraction and defined requirements | Completeness and missing evidence findings |
| A14 Root Cause and Payer Intelligence | Payer history, adjudication, and applicable A04 findings | Evidence-backed patterns and root causes |
| A07 Batching | Claim characteristics, A05 eligibility and A06 deadlines | Validated groups with rationale |
| A12 Financial Consolidation | A02, A03 and A11 outputs | Consolidated financial exposure |
| A13 BATNA and Negotiation | A12, A14, A05, A06, A07, A10 and applicable A04 outputs | Strategy, recommendations and access-controlled limits |
| A15 IDR Preparation | Applicable persisted A01–A14 outputs | Versioned preparation package for authorized human review |

Supporting files enter A08. Structured ERA/835 enters the remittance processor. A05, A06 and A10 can run independently when their inputs are available. Later orchestration should pass versioned record references and preserve tenant scope, provenance and execution audit. A02 and A03 remain explicit actions. A15 prepares the package for review and does not submit it. The A01 approval policy must be agreed separately before integration.
