# Provider Pre-IDR Engine — 15-Agent Input/Output Contract Specification

**Document Version:** 1.0.0-PROPOSED  
**Status:** PROPOSED Baseline — Core Invariants Approved; Shared Envelope & Cross-Agent Handoffs Subject to Joint D1/D2 Coordination  
**Primary Standards:** 45 CFR § 149 (No Surprises Act), CMS Federal IDR Operations Rules (2024–2026), ASC X12N 835 / 837 Standards, HL7 FHIR R4  
**Audience:** Developer 1 (D1), Developer 2 (D2), Technical Architect, Integration Engineers

---

## Table of Contents
1. [Architectural Context & System Invariants](#1-architectural-context--system-invariants)
2. [Developer Ownership & Boundaries](#2-developer-ownership--boundaries)
3. [Common Agent Execution Envelope (PROPOSED)](#3-common-agent-execution-envelope-proposed)
4. [Agent-Specific Contracts (A01–A15)](#4-agent-specific-contracts-a01a15)
   - [Phase 1: Intake & Document Processing (A01, A08, A09)](#phase-1-intake--document-processing)
   - [Phase 2: Claim Financial & Benchmark Intelligence (A02, A11, A03, A04)](#phase-2-claim-financial--benchmark-intelligence)
   - [Phase 3: Regulatory & Procedural Assessment (A05, A06, A10)](#phase-3-regulatory--procedural-assessment)
   - [Phase 4: Batching & Consolidated Strategy (A07, A12, A14, A13)](#phase-4-batching--consolidated-strategy)
   - [Phase 5: IDR Preparation Package (A15)](#phase-5-idr-preparation-package)
5. [Cross-Agent Dependency Contracts & Execution Policies](#5-cross-agent-dependency-contracts--execution-policies)
6. [Data Integrity, Safety & Security Rules](#6-data-integrity-safety--security-rules)
7. [Decision Register & Unresolved Architectural Matters](#7-decision-register--unresolved-architectural-matters)

---

## 1. Architectural Context & System Invariants

The Provider Pre-IDR Engine operates as a **modular monolith** providing intelligence, analytical auditing, statutory validation, and dispute preparation for out-of-network healthcare claims prior to the Federal Independent Dispute Resolution (IDR) process under the No Surprises Act (45 CFR § 149).

### Core Architectural Invariants
1. **System of Record:** **PostgreSQL** is the sole authoritative system of record. Qdrant serves strictly as a vector indexing/retrieval cache and is never the source of document truth, provenance, or security permissions.
2. **Dual-Mode Reusability:** Every agent must encapsulate its core business logic in a standalone, independently callable service. API routes, background workers, CLI tools, and LangGraph workflow nodes must execute the **exact same underlying service classes**.
3. **Product Boundary Separation:** Provider Pre-IDR owns analysis, evidence readiness, underpayment calculation, batching logic, and preparation. **Provider CRM exclusively owns operational execution**, including Open Negotiation Notices, external payer communications, settlement agreements, formal Federal IDR Portal submissions, and certified IDR entity communications. Provider Pre-IDR never contacts payers or portals directly.
4. **Deterministic Calculation Standard:** All financial amounts, interest penalties, fee allocations, and thresholds must strictly use **Python `Decimal`** with explicit rounding (`ROUND_HALF_UP`). IEEE floating-point arithmetic is prohibited.
5. **Fail-Closed Legal Rules:** Regulatory eligibility (A05) and statutory deadlines (A06) must evaluate deterministic, versioned rules. In the presence of missing, ambiguous, or unverified facts, agents must return `INSUFFICIENT_DATA` or `UNRESOLVED` and fail closed. Silently assuming legal facts (e.g., assuming ER place of service or out-of-network status) is strictly prohibited.
6. **Zero Fabrication Policy:** No agent may fabricate evidence, synthesize fictitious contractual terms, invent payer payment amounts, or manufacture artificial dispute history.

---

## 2. Developer Ownership & Boundaries

Per `PROJECT_RULES.md` and `AGENTS.md`, system ownership is strictly divided between Developer 1 (D1) and Developer 2 (D2):

| Developer | Scope | Agents Owned | Primary Domain |
|:---|:---:|:---|:---|
| **Developer 1 (D1)** | Core Claim & Regulatory Intelligence | **A01, A02, A03, A04, A05, A06, A07** | Claims, Remittance Financials, Underpayments, CARC/RARC, Federal Eligibility, Deadlines, Batching |
| **Developer 2 (D2)** | Document, Evidence & Strategy Intelligence | **A08, A09, A10, A11, A12, A13, A14, A15** | Document Intake, OCR/Extraction, Evidence Readiness, Fee Benchmarks, Financial Consolidation, BATNA, Payer Intelligence, IDR Prep Package |

*Shared contracts, database schemas, graph state definitions, API gateway routing, authentication middleware, and Alembic migrations require mutual coordination and sign-off.*

---

## 3. Common Agent Execution Envelope (PROPOSED)

To prevent tight coupling while guaranteeing auditable execution, all 15 agents consume and emit a standardized execution envelope.

> **Status:** `PROPOSED — Requires D1/D2 Coordination and Sign-off`

### 3.1 Envelope Schema Definition

```python
class AgentExecutionStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    VALIDATION_FAILURE = "VALIDATION_FAILURE"
    HALTED = "HALTED"
    FAILED = "FAILED"

class InputSnapshotReference(BaseModel):
    agent_id: str
    result_id: UUID
    result_version: int
    snapshot_hash: str  # SHA-256 hash of serialized upstream payload

class CommonExecutionEnvelope(BaseModel):
    # Mandatory Multi-Tenant & Entity Identity
    tenant_id: UUID
    organization_id: UUID
    claim_id: UUID
    dispute_id: Optional[UUID] = None  # Populated once claim is linked to formal dispute

    # Agent Execution Metadata
    agent_id: str                      # e.g., "A01_CLAIM_INTAKE", "A02_CLAIM_ANALYSIS"
    execution_id: UUID                 # Unique per run invocation
    result_id: UUID                    # Unique identifier of the persisted outcome record
    result_version: int = 1            # Monotonically increasing version per claim/dispute
    schema_version: str = "1.0.0"      # Contract schema version

    # Execution State
    execution_status: AgentExecutionStatus
    created_at: datetime               # UTC timestamp of invocation start
    completed_at: datetime             # UTC timestamp of completion

    # Upstream Lineage & Provenance Tracking
    input_references: Dict[str, InputSnapshotReference] = Field(default_factory=dict)
    input_hashes: Dict[str, str] = Field(default_factory=dict)  # Raw input SHA-256 hashes
    source_artifact_references: List[UUID] = Field(default_factory=list)  # Supporting doc IDs

    # Governance & Model Tracing
    ruleset_version: Optional[str] = None   # Regulatory / statutory logic version
    model_version: Optional[str] = None     # LLM / ML model tag if invoked (e.g. "llama3.2:latest")
    prompt_version: Optional[str] = None    # Prompt template version if LLM utilized

    # Human-in-the-Loop Audit Flags
    human_reviewed: bool = False
    reviewed_by: Optional[UUID] = None
    reviewed_at: Optional[datetime] = None
    review_notes: Optional[str] = None

    # Error Diagnostic Context (populated when status != SUCCESS)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    validation_issues: List[str] = Field(default_factory=list)

    # Agent Specific Domain Payload
    payload: Dict[str, Any]            # Detailed agent-specific model dump
```

### 3.2 Provenance, Versioning & Invalidation Rules
1. **Upstream Referencing:** When an agent consumes an upstream output (e.g., A03 consuming A02), it must store the upstream `(result_id, result_version, snapshot_hash)`.
2. **Snapshot Hashing:** The `snapshot_hash` is computed over the deterministic, sorted JSON serialization of the input payload using SHA-256.
3. **Staleness Invalidation:** A downstream result is marked **STALE** if the upstream entity emits a new `result_version` or if the input hash changes. Stale outputs must not be submitted to A15 without re-evaluation.
4. **Idempotent Replay:** Calling an agent with identical inputs and identical `snapshot_hash` must return the existing immutable record rather than creating a redundant database row.
5. **Human Override Precedence:** An agent result where `human_reviewed == True` cannot be silently overwritten by automated re-execution; an override requires explicit user confirmation and version incrementation.

---

## 4. Agent-Specific Contracts (A01–A15)

---

### Phase 1: Intake & Document Processing

```
               ┌────────────────┐
               │ A01: Claim     │
               │ Intake         │
               └───────┬────────┘
                       │ Canonical Claim
                       ▼
┌────────────────┐     ┌────────────────┐
│ Provider Files │────►│ A08: Document  │
└────────────────┘     │ Intake         │
                       └───────┬────────┘
                               │ Verified Raw Storage
                               ▼
                       ┌────────────────┐
                       │ A09: Document  │
                       │ Intelligence   │
                       └────────────────┘
```

#### A01 — Claim Intake & Validation
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Remediation required for graph DB reload)
* **Purpose:** Validate, normalize, and register inbound healthcare claims from FHIR R4 or clearinghouse sources into canonical records.
* **Responsibilities:**
  1. Ingest raw 837/FHIR payloads, validating mandatory fields against standard structural rules.
  2. Perform duplicate detection against historical provider claims.
  3. Emit an immutable `CanonicalClaim` and `CanonicalClaimLine` records with deterministic UUIDs.
  4. Track revisions via audit logs when amended claims are submitted.
* **Explicit Non-Responsibilities:**
  - Must NOT determine Federal IDR eligibility (reserved for A05).
  - Must NOT calculate underpayment or compare against benchmarks (reserved for A02/A03).
* **Required Input Fields:**
  - `organization_id` (UUID)
  - `claim_source` (str: `"FHIR_R4"`, `"837P"`, `"837I"`, `"MANUAL"`)
  - `raw_payload` (dict / bytes)
  - `patient_control_number` (str)
  - `service_lines` (list of line item dictionaries with CPT/HCPCS, billed charge, units, date of service)
* **Optional Input Fields:**
  - `dispute_id` (UUID)
  - `source_system_id` (str)
  - `billing_provider_npi` (str)
* **Input Validation Rules:**
  - Line-item charges must be strictly non-negative `Decimal`.
  - Service dates must be ISO 8601 formatted and cannot be in the future.
  - Duplicate check: Same `organization_id` + `billing_provider_npi` + `patient_control_number` + identical line items triggers `REPLAY_DETECTED`.
* **Output Fields:**
  - `claim_id` (UUID)
  - `intake_status` (enum: `"ACCEPTED"`, `"REJECTED"`, `"QUARANTINED"`, `"REVISION_REGISTERED"`)
  - `canonical_claim` (Pydantic model containing normalized header, provider, diagnosis, and service lines)
  - `source_hash` (str: SHA-256 of raw input)
  - `duplicate_review_required` (bool)
* **Upstream / Downstream:**
  - Upstream: None (Entry point for claim data).
  - Downstream: A02, A05, A06, A07, A08, A15.
* **Persistence & Provenance:** Persisted to `canonical_claims` and `canonical_claim_lines` in PostgreSQL. Raw payload saved to secure storage with SHA-256 checksum.

---

#### A08 — Document Intake
* **Ownership:** Developer 2 (D2)
* **Status:** `VERIFIED EXISTING`
* **Purpose:** Ingest, inspect, deduplicate, and persist unstructured supporting files associated with claims or disputes.
* **Responsibilities:**
  1. Enforce file size limits, verify magic bytes (PDF, TIFF, PNG, JPEG), and calculate SHA-256 checksums.
  2. Deduplicate files content-addressably per tenant.
  3. Store originals immutably in content-addressed document storage.
  4. Associate file records with `claim_id` or `dispute_id`.
* **Explicit Non-Responsibilities:**
  - Must NOT perform OCR, text extraction, or classification (reserved for A09).
  - Must NOT evaluate whether the document satisfies statutory checklists (reserved for A10).
* **Required Input Fields:**
  - `organization_id` (UUID)
  - `file_bytes` (bytes)
  - `filename` (str)
  - `document_category` (enum: `CLINICAL_RECORD`, `EOB_REMITTANCE`, `DENIAL_LETTER`, `CONTRACT_DOCUMENT`, `OTHER`)
* **Optional Input Fields:**
  - `claim_id` (UUID)
  - `dispute_id` (UUID)
  - `uploaded_by` (UUID)
* **Input Validation Rules:**
  - File size must be between 1 byte and 50 MB.
  - Magic bytes must strictly match MIME headers; file extension spoofing must fail closed.
* **Output Fields:**
  - `document_id` (UUID)
  - `storage_uri` (str)
  - `content_sha256` (str)
  - `mime_type` (str)
  - `file_size_bytes` (int)
  - `is_duplicate` (bool)
  - `intake_status` (enum: `"STORED"`, `"DUPLICATE_REUSED"`, `"REJECTED"`)
* **Upstream / Downstream:**
  - Upstream: External file upload / A01 claim context.
  - Downstream: A09 (Document Intelligence), A10 (Evidence Readiness).
* **Persistence & Provenance:** Persisted in PostgreSQL table `documents`. Raw bytes saved to secure disk storage addressed by `content_sha256`.

---

#### A09 — Document Intelligence
* **Ownership:** Developer 2 (D2)
* **Status:** `VERIFIED EXISTING`
* **Purpose:** Perform OCR, layout analysis, entity extraction, and classification on documents ingested by A08.
* **Responsibilities:**
  1. Classify documents (e.g., Operative Report, EOB, Denial Letter, Contract) with confidence scores.
  2. Extract structured entities (CARC/RARC codes, billed/allowed amounts, procedure codes, dates).
  3. Chunk text and generate vector embeddings for semantic retrieval in Qdrant.
  4. Track exact page numbers and bounding boxes for every extracted entity.
* **Explicit Non-Responsibilities:**
  - Must NOT synthesize legal arguments or rebuttals (reserved for A04/A13).
  - Must NOT invent or interpolate unreadable OCR text.
* **Required Input Fields:**
  - `document_id` (UUID)
  - `organization_id` (UUID)
* **Optional Input Fields:**
  - `claim_id` (UUID)
  - `target_entities` (list[str])
* **Output Fields:**
  - `document_id` (UUID)
  - `classification` (str)
  - `classification_confidence` (Decimal: 0.00 to 1.00)
  - `extracted_entities` (list of objects with `field_name`, `extracted_value`, `confidence`, `page_number`, `bounding_box`)
  - `ocr_text_preview` (str)
  - `indexed_chunks_count` (int)
  - `extraction_status` (enum: `"SUCCESS"`, `"LOW_CONFIDENCE_REVIEW_NEEDED"`, `"OCR_FAILED"`)
* **Upstream / Downstream:**
  - Upstream: A08 (Document Intake).
  - Downstream: A04 (CARC/RARC), A10 (Evidence Readiness), A11 (Contract Pricing), A15.
* **Persistence & Provenance:** Extracted entities saved to PostgreSQL `extracted_entities`. Chunk embeddings mirrored to Qdrant collection `document_chunks` with `(document_id, page_number)` payload metadata.

---

### Phase 2: Claim Financial & Benchmark Intelligence

```
┌────────────────┐     ┌────────────────┐
│ A01: Canonical │     │ Remittance     │
│ Claim          │     │ (ERA / 835)    │
└───────┬────────┘     └───────┬────────┘
        │                      │
        └──────────┬───────────┘
                   ▼
        ┌────────────────┐
        │ A02: Claim     │
        │ Analysis       │
        └───────┬────────┘
                │
                ├────────────────────────────────────────┐
                │ A02 Financial Snapshot                 │
                ▼                                        ▼
        ┌────────────────┐                       ┌────────────────┐
        │ A04: CARC/RARC │                       │ A03: Under-    │
        │ Intelligence   │                       │ payment Engine │
        └────────────────┘                       └───────▲────────┘
                                                         │ Verified
                                                 ┌───────┴────────┐
                                                 │ A11: Contract  │
                                                 │ Pricing        │
                                                 └────────────────┘
```

#### A02 — Claim Analysis
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Workflow node wiring required)
* **Purpose:** Compare canonical claim charges against active accepted remittance evidence to produce an immutable, versioned financial analysis snapshot.
* **Responsibilities:**
  1. Reconcile claim line items with ERA/835 service lines.
  2. Calculate line-level and claim-level financial totals: billed charge, allowable amount, paid amount, contractual adjustment, patient responsibility (deductible, coinsurance, copay).
  3. Validate calculation balances using exact Decimal arithmetic:  
     $$\text{Billed} = \text{Allowed} + \text{Contractual Adjustment} + \text{Disallowed}$$  
     $$\text{Allowed} = \text{Payer Paid} + \text{Patient Responsibility}$$
  4. Generate and persist an immutable financial snapshot with a cryptographic `snapshot_hash`.
* **Explicit Non-Responsibilities:**
  - Must NOT determine whether underpayment occurred relative to contracted rates (reserved for A03).
  - Must NOT invent missing payment lines (applies 3-valued logic: `EVALUATED`, `UNPAID_DENIED`, `MISSING_REMITTANCE`).
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `remittance_id` (UUID) — active, accepted remittance
* **Output Fields:**
  - `analysis_id` (UUID)
  - `analysis_version` (int)
  - `snapshot_hash` (str: SHA-256)
  - `total_billed_amount` (Decimal)
  - `total_allowed_amount` (Decimal)
  - `total_paid_amount` (Decimal)
  - `total_patient_responsibility` (Decimal)
  - `line_analyses` (list of line items with exact Decimal amounts, adjudication status, and adjustment groups)
  - `has_payment_anomaly` (bool)
  - `evaluated_at` (datetime)
* **Upstream / Downstream:**
  - Upstream: A01 (Canonical Claim), Remittance Processor.
  - Downstream: A03 (Underpayment Detection), A04 (CARC/RARC), A12 (Financial Analysis).
* **Persistence & Provenance:** Persisted to `claim_analyses` and `claim_line_analyses` in PostgreSQL. Marked immutable via database triggers.

---

#### A11 — Contract & Pricing Intelligence
* **Ownership:** Developer 2 (D2)
* **Status:** `VERIFIED EXISTING` (Candidate Term Extraction) / `PROPOSED` (Verified Benchmark Persistence)
* **Purpose:** Extract reimbursement terms from managed care contracts and manage human verification to produce verified reimbursement benchmarks.
* **Responsibilities:**
  1. Identify contract documents and extract candidate pricing terms referencing procedure codes or fee schedules.
  2. Clearly mark all automated extractions as `PricingTermCandidate` (`requires_human_review = True`).
  3. Provide human-in-the-loop review interface for contract analysts to confirm contractual benchmark rates.
  4. Emit verified benchmark records with complete contractual citations (contract ID, section, page, effective dates).
* **Explicit Non-Responsibilities:**
  - Automated candidates must **never** be passed to A03 as proof of underpayment without human verification.
  - Must NOT calculate claim underpayment (reserved for A03).
* **Required Input Fields:**
  - `dispute_id` (UUID) or `claim_id` (UUID)
  - `organization_id` (UUID)
* **Output Fields (Candidate Stage):**
  - `candidates` (list of `PricingTermCandidate` with `term_kind`, `candidate_value`, `source_text`, `page_number`, `requires_human_review=True`)
* **Output Fields (Verified Handoff to A03):**
  - `benchmark_id` (UUID)
  - `benchmark_status` (enum: `"VERIFIED"`, `"UNVERIFIED_CANDIDATE"`, `"REJECTED"`)
  - `payer_id` (str)
  - `service_code` (str)
  - `rate_amount` (Decimal)
  - `currency` (str: `"USD"`)
  - `rate_basis` (enum: `"FEE_SCHEDULE"`, `"PERCENT_OF_BILLED"`, `"PERCENT_OF_MEDICARE"`, `"CASE_RATE"`)
  - `effective_start_date` (date)
  - `effective_end_date` (date)
  - `verified_by` (UUID)
  - `verified_at` (datetime)
  - `source_clause_citation` (str)
* **Upstream / Downstream:**
  - Upstream: A08 (Contract Documents), A09 (Extracted Contract Text).
  - Downstream: A03 (Underpayment Detection), A12 (Financial Analysis).
* **Persistence:** Contract candidates and verified benchmarks stored in PostgreSQL tables `contract_benchmarks` and `verified_pricing_benchmarks`.

---

#### A03 — Underpayment Detection
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Standalone Service) / `PROPOSED` (Graph Node Direct Handoff)
* **Purpose:** Determine whether statutory or contractual underpayment occurred by evaluating the exact A02 financial snapshot against verified A11 benchmarks.
* **Responsibilities:**
  1. Validate that the input A02 analysis ID, version, and `snapshot_hash` match the authoritative PostgreSQL record.
  2. Consume **only human-verified** contractual benchmarks from A11 as proof of contractual underpayment.
  3. Treat CMS PUF and regional peer averages strictly as contextual reference signals, never as legal proof of underpayment.
  4. Perform deterministic Decimal comparison:  
     $$\text{Underpayment Amount} = \max(0, \text{Verified Benchmark} - \text{Total Allowed})$$
  5. Produce line-level underpayment findings preserving input provenance hashes.
* **Explicit Non-Responsibilities:**
  - Must NOT recalculate A02 financial analysis (must consume snapshot as frozen truth).
  - Must NOT auto-execute upon A02 completion; must be **explicitly invoked**.
  - LLMs must NOT perform or alter financial calculations.
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `analysis_id` (UUID)
  - `analysis_version` (int)
  - `snapshot_hash` (str)
  - `verified_benchmark_id` (UUID)
* **Output Fields:**
  - `underpayment_id` (UUID)
  - `underpayment_status` (enum: `"POTENTIAL_UNDERPAYMENT_DETECTED"`, `"NO_UNDERPAYMENT"`, `"INSUFFICIENT_DATA"`, `"REFERENCE_SIGNAL_ONLY"`)
  - `total_underpayment_amount` (Decimal)
  - `underpayment_findings` (list of line findings with `line_number`, `allowed_amount`, `benchmark_amount`, `underpayment_amount`, `provenance_snapshot_hash`)
  - `evaluated_at` (datetime)
* **Upstream / Downstream:**
  - Upstream: A02 (Financial Snapshot), A11 (Verified Benchmark).
  - Downstream: A12 (Financial Analysis), A13 (BATNA / Strategy), A15.
* **Persistence & Provenance:** Persisted to PostgreSQL `underpayment_assessments` and `underpayment_findings`.

---

#### A04 — CARC/RARC Intelligence
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Remediation required for code `N56`)
* **Purpose:** Interpret remittance Claim Adjustment Reason Codes (CARC) and Remittance Advice Remark Codes (RARC), identify downcoding, and generate clinical rebuttals.
* **Responsibilities:**
  1. Normalize and validate CARC/RARC codes against official ASC X12 / CMS catalogs.
  2. Detect true downcoding patterns: triggered by **CARC 150** (*"Payer deems information submitted does not support this level of service"*) or procedure code reductions. (Note: RARC `N56` represents invalid code selection and is cataloged as billing mismatch, not unilateral downcoding).
  3. Synthesize structured dispute arguments and clinical rebuttals using local Ollama (`llama3.2:latest`) or deterministic fallback templates.
  4. Link rebuttal arguments to extracted clinical evidence from A09.
* **Explicit Non-Responsibilities:**
  - LLM must NOT invent payer policies or hallucinate non-existent code meanings.
  - Must NOT alter claim financial amounts.
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `carc_codes` (list[str])
  - `rarc_codes` (list[str])
* **Optional Input Fields:**
  - `billed_amount` (Decimal)
  - `allowed_amount` (Decimal)
  - `clinical_summary` (str) — Extracted by A09
  - `source_document_citations` (list of document IDs & page numbers)
* **Output Fields:**
  - `assessment_id` (UUID)
  - `is_downcoded` (bool)
  - `overall_denial_category` (str: `"MEDICAL_NECESSITY"`, `"UNBUNDLING"`, `"PRIOR_AUTH_MISSING"`, `"IMPROPER_DOWNCODING"`, etc.)
  - `interpreted_codes` (list of interpreted CARC/RARC objects with official description and plain language meaning)
  - `clinical_rebuttal` (str)
  - `recommended_dispute_arguments` (list[str])
  - `llm_enhanced` (bool)
* **Upstream / Downstream:**
  - Upstream: A02 (Remittance Details), A09 (Clinical Context).
  - Downstream: A13 (Negotiation Strategy), A14 (Payer Intelligence), A15.
* **Persistence:** Persisted to PostgreSQL `carc_rarc_assessments`.

---

### Phase 3: Regulatory & Procedural Assessment

```
                      ┌────────────────────────┐
                      │ Canonical Claim + Fact │
                      └───────────┬────────────┘
                                  │
         ┌────────────────────────┼────────────────────────┐
         ▼                        ▼                        ▼
┌────────────────┐       ┌────────────────┐       ┌────────────────┐
│ A05: Federal   │       │ A06: Deadline  │       │ A10: Evidence  │
│ Eligibility    │       │ Intelligence   │       │ Readiness      │
└────────────────┘       └────────────────┘       └────────────────┘
```

#### A05 — Federal IDR Eligibility
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Remediation required for missing fact assumptions)
* **Purpose:** Determine whether a dispute is eligible for the Federal IDR process under 45 CFR § 149, subject to Specified State Law (All-Payer Model / State Mandate), or excluded.
* **Responsibilities:**
  1. Evaluate plan coverage type (ERISA self-insured vs. state-regulated fully insured vs. Federal/Medicare).
  2. Verify provider network status and facility network status.
  3. Determine service category eligibility: Emergency Services (POS 23/21), Non-Emergency Services at In-Network Facility (POS 19/22), or Air Ambulance.
  4. Check for valid statutory Notice & Consent exceptions.
  5. Route to Federal IDR vs. State Specific Law (e.g., NY, TX, CA state balance billing laws).
  6. Apply statutory administrative fee rules ($15 per party for disputes initiated on or after June 11, 2026).
  7. **Fail-closed:** Emit `INSUFFICIENT_DATA` if coverage type, network status, or place of service are missing. Never assume facts.
* **Explicit Non-Responsibilities:**
  - Must NOT submit disputes to CMS or portals.
  - Must NOT use a simple boolean as the sole output; must provide legal rationale.
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `coverage_type` (enum: `COMMERCIAL_SELF_INSURED`, `COMMERCIAL_FULLY_INSURED`, `MEDICARE`, `MEDICAID`, etc.)
  - `network_status` (enum: `OUT_OF_NETWORK`, `IN_NETWORK`)
  - `place_of_service` (str)
* **Optional Input Fields:**
  - `facility_network_status` (str)
  - `provider_specialty` (str)
  - `state_of_service` (str)
  - `notice_and_consent_given` (bool)
  - `service_date` (date)
* **Output Fields:**
  - `eligibility_id` (UUID)
  - `status` (enum: `"ELIGIBLE"`, `"INELIGIBLE"`, `"UNRESOLVED"`, `"INSUFFICIENT_DATA"`)
  - `statutory_regime` (enum: `"FEDERAL_NSA"`, `"SPECIFIED_STATE_LAW"`, `"MEDICARE_EXCLUDED"`, `"INELIGIBLE"`)
  - `state_law_name` (Optional[str])
  - `service_type` (str: `"EMERGENCY"`, `"NON_EMERGENCY_IN_NETWORK_FACILITY"`, `"AIR_AMBULANCE"`, `"OTHER"`)
  - `federal_admin_fee` (Decimal: `15.00` if eligible on/after June 11, 2026)
  - `eligibility_reasons` (list[str])
  - `missing_facts` (list[str])
  - `governing_citation` (str)
* **Upstream / Downstream:**
  - Upstream: A01 (Claim Attributes), A09 (Extracted Policy Facts).
  - Downstream: A06 (Deadlines), A07 (Batching), A13, A15.
* **Persistence:** Persisted to PostgreSQL `idr_eligibility_determinations`.

---

#### A06 — Deadline Intelligence
* **Ownership:** Developer 1 (D1)
* **Status:** `VERIFIED EXISTING` (Remediation required for missing remittance date default)
* **Purpose:** Calculate statutory deadlines across the dispute lifecycle under 45 CFR § 149 and 2026 CMS Operations Rules using deterministic business day calendars and holiday observance.
* **Responsibilities:**
  1. Calculate official US Federal Holidays (5 U.S.C. § 6103) with weekend observance rules.
  2. Track distinct statutory milestones:
     - **Open Negotiation Initiation:** 30 business days from remittance receipt date.
     - **Open Negotiation Period:** 30 business days from portal notice submission (`open_negotiation_notice_date`).
     - **Federal IDR Initiation:** 4 business days following open negotiation expiration.
     - **Certified IDR Entity Selection:** 3 business days following IDR initiation.
     - **Final Offer & Admin Fee Submission:** 10 business days following entity selection.
  3. Evaluate statutory Cooling-Off periods:
     - If no prior determination: strictly `NOT_APPLICABLE` (no manufactured cooling-off).
     - Prior single dispute: 90 calendar days prohibition lockout $\rightarrow$ 30 business days subsequent window.
     - Prior batched dispute: 30 business days prohibition lockout $\rightarrow$ 4 business days subsequent window.
  4. Generate procedural advisory narrative via local Ollama (`llama3.2:latest`) or deterministic rules.
  5. Halt with error if `remittance_date` is missing; **never default trigger dates to `today()`**.
* **Explicit Non-Responsibilities:**
  - Must NOT file notices or calendar events externally.
  - LLMs must NOT determine or recalculate dates.
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `remittance_date` (date) — Mandatory initial payment / denial notice date
* **Optional Input Fields:**
  - `dispute_type` (enum: `SINGLE`, `BATCHED`)
  - `open_negotiation_notice_date` (date)
  - `open_negotiation_end_date` (date)
  - `idr_initiation_date` (date)
  - `prior_dispute` (object with `prior_determination_date`, `prior_dispute_type`, `same_payer_party`, `overlapping_service_code`)
  - `as_of_date` (date)
* **Output Fields:**
  - `deadline_evaluation_id` (UUID)
  - `current_dispute_stage` (str)
  - `overall_urgency` (enum: `"CRITICAL"`, `"WARNING"`, `"HEALTHY"`, `"EXPIRED"`)
  - `next_deadline_name` (str)
  - `next_deadline_date` (date)
  - `business_days_to_next_deadline` (int)
  - `milestones` (list of `DeadlineMilestone` objects)
  - `cooling_off_assessment` (`CoolingOffAssessment` object)
  - `procedural_narrative` (str)
  - `recommended_actions` (list[str])
* **Upstream / Downstream:**
  - Upstream: A01/Remittance (Trigger Dates), A05 (Eligibility Regime).
  - Downstream: A07 (Batching), A13 (Negotiation Strategy), A15.
* **Persistence:** Persisted to PostgreSQL `deadline_assessments`.

---

#### A10 — Evidence Readiness
* **Ownership:** Developer 2 (D2)
* **Status:** `VERIFIED EXISTING`
* **Purpose:** Audit persisted documents and extracted entities against statutory Federal IDR evidence checklists to determine filing completeness.
* **Responsibilities:**
  1. Check document presence for required stages (Initiation, Entity Selection, Final Offer).
  2. Verify that mandatory evidentiary items (Itemized Bill, ERA/835, Clinical Records proving acuity, Physician Credentials, Notice & Consent copies if applicable) are processed by A08/A09.
  3. Classify evidence status: `SATISFIED`, `MISSING`, `INCOMPLETE`, `UNREADABLE`.
  4. Enforce strict truthfulness: **never fabricate document chunks or mark uningested files as ready**.
* **Explicit Non-Responsibilities:**
  - Evidence readiness is NOT the same as legal eligibility (does not replace A05).
  - Must NOT fetch external documents automatically.
* **Required Input Fields:**
  - `claim_id` (UUID)
  - `organization_id` (UUID)
  - `stage` (enum: `INITIATION`, `ENTITY_SELECTION`, `OFFER_SUBMISSION`, `GENERAL`)
* **Output Fields:**
  - `assessment_id` (UUID)
  - `readiness_status` (enum: `"READY"`, `"PARTIALLY_READY"`, `"NOT_READY"`, `"INSUFFICIENT_DATA"`)
  - `findings` (list of checklist items with requirement description, category, and status)
  - `missing_requirements` (list[str])
  - `evaluated_document_count` (int)
* **Upstream / Downstream:**
  - Upstream: A08 (Document Records), A09 (Extracted Entities).
  - Downstream: A13 (Negotiation Strategy), A15 (IDR Preparation).
* **Persistence:** Persisted to PostgreSQL `evidence_readiness_assessments`.

---

### Phase 4: Batching & Consolidated Strategy

```
┌────────────────┐     ┌────────────────┐
│ A05: Eligible  │     │ A06: Statutory │
│ Claims         │     │ Deadlines      │
└───────┬────────┘     └───────┬────────┘
        │                      │
        └──────────┬───────────┘
                   ▼
        ┌────────────────┐
        │ A07: Batching  │
        │ Intelligence   │
        └────────────────┘
```

#### A07 — Batching Intelligence
* **Ownership:** Developer 1 (D1)
* **Status:** `PROPOSED — Requires Implementation`
* **Purpose:** Aggregate candidate claims into legally compliant batched dispute packages under 45 CFR § 149.510(c)(3) and CMS Federal IDR Operations Rules.
* **Responsibilities:**
  1. Enforce statutory batching criteria:
     - **Same Provider/Group:** Same National Provider Identifier (NPI) or same healthcare facility.
     - **Same Payer / Issuer:** Identical insurance plan or issuer.
     - **Same or Similar Items/Services:** Codes within the same clinical sub-specialty or service code family (CPT/HCPCS).
     - **Statutory Period Window:** Dates of service or open negotiation periods occurring within the same 30-business-day open negotiation window.
     - **Line Item Thresholds:** Conform to CMS batching size limits (e.g., maximum 25 line items per batched dispute under revised rules).
  2. Consume A05 eligibility and A06 deadline status to ensure all grouped claims have active, non-expired statutory windows.
  3. Emit structured batch groupings with legal justification or per-claim incompatibility reasons.
* **Explicit Non-Responsibilities:**
  - Must NOT force batching if fee structures or clinical complexities make single disputes more advantageous.
  - Must NOT override upstream A05 eligibility determinations.
* **Required Input Fields:**
  - `candidate_claim_ids` (list[UUID])
  - `organization_id` (UUID)
* **Output Fields:**
  - `batching_run_id` (UUID)
  - `batched_groups` (list of groups, each with `group_id`, `claim_ids`, `service_code_family`, `payer_id`, `provider_npi`, `total_billed`, `total_underpaid`)
  - `incompatible_claims` (list of claims rejected from batches with specific statutory violation reasons)
  - `governing_batching_ruleset` (str)
* **Upstream / Downstream:**
  - Upstream: A01, A05 (Eligibility), A06 (Deadlines).
  - Downstream: A13 (Negotiation Strategy), A15 (IDR Preparation).
* **Persistence:** Persisted to PostgreSQL `batched_dispute_groups`.

---

#### A12 — Financial Analysis
* **Ownership:** Developer 2 (D2)
* **Status:** `PROPOSED — Requires Implementation`
* **Purpose:** Aggregate multi-claim or service-line financial outputs from A02, A03, and A11 into consolidated financial exposure and recovery models.
* **Responsibilities:**
  1. Aggregate total billed, allowed, paid, and contractual underpayment balances across complex claims or batched disputes.
  2. Compute Net Financial Exposure:  
     $$\text{Net Recoverable Exposure} = \sum \text{Underpayments} - \text{Administrative Fees} - \text{Arbitration Costs}$$
  3. Model settlement recovery scenarios (e.g., 50th percentile QPA, 80th percentile benchmark, 100% contracted rate).
  4. Ensure zero double-counting across claim lines.
* **Explicit Non-Responsibilities:**
  - Must NOT recalculate A02 adjudication math.
  - Missing financial data must NEVER be silently coerced to zero.
* **Required Input Fields:**
  - `claim_ids` (list[UUID])
  - `organization_id` (UUID)
  - `analysis_snapshot_references` (list[InputSnapshotReference])
  - `underpayment_references` (list[InputSnapshotReference])
* **Output Fields:**
  - `consolidation_id` (UUID)
  - `total_billed_exposure` (Decimal)
  - `total_underpayment_exposure` (Decimal)
  - `net_projected_recovery` (Decimal)
  - `scenario_projections` (dict of recovery scenarios with amounts and probability factors)
* **Upstream / Downstream:**
  - Upstream: A02, A03, A11.
  - Downstream: A13 (BATNA / Strategy), A15.
* **Persistence:** Persisted to PostgreSQL `consolidated_financial_analyses`.

---

#### A14 — Root Cause & Payer Intelligence
* **Ownership:** Developer 2 (D2)
* **Status:** `PROPOSED — Requires Implementation`
* **Purpose:** Analyze longitudinal claim, remittance, and denial patterns to identify systemic payer adjudication behaviors, downcoding trends, and root causes.
* **Responsibilities:**
  1. Analyze historical remittance data for specific payers across defined cohorts and time windows.
  2. Identify statistically significant denial patterns (e.g., repetitive CARC 50 denials by Payer X on CPT 99285).
  3. Track payer settlement behaviors during open negotiations.
  4. Strictly distinguish statistical correlation from factual causation.
* **Explicit Non-Responsibilities:**
  - Must NOT present unverified conjecture as factual legal findings.
  - Must NOT execute CRM payer tracking.
* **Required Input Fields:**
  - `organization_id` (UUID)
  - `payer_id` (str)
  - `cohort_claim_ids` (list[UUID])
  - `lookback_window_days` (int: default 365)
* **Output Fields:**
  - `intelligence_id` (UUID)
  - `payer_adjudication_profile` (object with denial rates, average downcode rate, dispute success rate)
  - `systemic_issues_detected` (list of pattern findings with sample size, statistical significance, and CARC/RARC combinations)
  - `recommended_counter_strategies` (list[str])
* **Upstream / Downstream:**
  - Upstream: A02, A04 (CARC/RARC Intelligence), Historical Remittance DB.
  - Downstream: A13 (BATNA & Negotiation), A15.
* **Persistence:** Persisted to PostgreSQL `payer_intelligence_profiles`.

---

#### A13 — BATNA & Negotiation Strategy
* **Ownership:** Developer 2 (D2)
* **Status:** `PROPOSED — Requires Implementation`
* **Purpose:** Synthesize financial exposure, evidence readiness, payer intelligence, and statutory factors to generate Best Alternative to a Negotiated Agreement (BATNA) and negotiation parameters.
* **Responsibilities:**
  1. Calculate deterministic reservation price (walk-away floor):  
     $$\text{Reservation Price} = \text{Net Expected IDR Value} - \text{Non-Refundable IDR Admin Fees (\$15)} - \text{Entity Fees}$$
  2. Generate recommended target settlement amount and opening negotiation offer.
  3. Leverage local Ollama / Grok to synthesize negotiation narratives and clinical dispute letters based on A04 and A10 evidence.
  4. Apply strict Role-Based Access Control (RBAC) to protect confidential provider walk-away floors.
* **Explicit Non-Responsibilities:**
  - Must NOT execute negotiations or transmit offers to payers (Provider CRM owns execution).
  - LLM must NOT fabricate financial reservation limits.
* **Required Input Fields:**
  - `claim_id` (UUID) or `dispute_id` (UUID)
  - `organization_id` (UUID)
  - `financial_analysis_id` (UUID)
  - `underpayment_assessment_id` (UUID)
  - `evidence_readiness_id` (UUID)
* **Output Fields:**
  - `strategy_id` (UUID)
  - `recommended_opening_offer` (Decimal)
  - `target_settlement_amount` (Decimal)
  - `minimum_acceptable_amount` (Decimal) — Restricted access
  - `batna_analysis` (object with IDR win probability, cost projection, net value)
  - `negotiation_talking_points` (list[str])
  - `draft_negotiation_letter` (str)
* **Upstream / Downstream:**
  - Upstream: A04, A05, A06, A07, A10, A12, A14.
  - Downstream: A15 (IDR Preparation), Provider CRM (via approved handoff).
* **Persistence:** Persisted to PostgreSQL `negotiation_strategies`.

---

### Phase 5: IDR Preparation Package

```
┌────────────────────────────────────────────────────────┐
│ Verified & Approved Outputs from Agents A01–A14        │
└───────────────────────────┬────────────────────────────┘
                            │
                            ▼
                ┌────────────────────────┐
                │ A15: IDR Preparation   │
                │ Package Engine         │
                └───────────┬────────────┘
                            │
                            ▼
                ┌────────────────────────┐
                │ Certified Manifest &   │
                │ Human Sign-Off Gate    │
                └────────────────────────┘
```

#### A15 — IDR Preparation
* **Ownership:** Developer 2 (D2)
* **Status:** `PROPOSED — Requires Implementation`
* **Purpose:** Assemble, validate, and package all approved upstream outputs into an immutable, audit-ready Federal IDR filing package for human review and CRM handoff.
* **Responsibilities:**
  1. Validate that all mandatory upstream dependencies are satisfied: A01 (Claim), A02 (Analysis), A05 (Eligible), A06 (Within Deadlines), A10 (Ready Evidence), A03/A12 (Financials).
  2. Assemble the complete dispute manifest referencing exact upstream `(result_id, version, snapshot_hash)`.
  3. Generate PDF case summaries and bundle supporting documents with index exhibits.
  4. Enforce mandatory **Authorized Human Review Sign-Off** before a package can be marked `CERTIFIED_FOR_CRM`.
* **Explicit Non-Responsibilities:**
  - Must NOT submit the package to the CMS Federal IDR Portal (Portal submission belongs to Provider CRM).
  - Must NOT communicate with the certified IDR entity or opposing payer.
* **Required Input Fields:**
  - `dispute_id` (UUID)
  - `organization_id` (UUID)
  - Upstream snapshot references: `claim_id`, `a02_id`, `a03_id`, `a05_id`, `a06_id`, `a10_id`
* **Output Fields:**
  - `package_id` (UUID)
  - `package_version` (int)
  - `package_status` (enum: `"DRAFT"`, `"PENDING_HUMAN_REVIEW"`, `"APPROVED"`, `"REJECTED"`, `"CERTIFIED_FOR_CRM"`)
  - `manifest` (structured manifest containing exact checksums and versions of all included exhibits)
  - `bundled_package_storage_uri` (str: path to signed ZIP/PDF bundle)
  - `unresolved_deficiencies` (list[str])
  - `certified_by` (Optional[UUID])
  - `certified_at` (Optional[datetime])
* **Upstream / Downstream:**
  - Upstream: A01, A02, A03, A04, A05, A06, A07, A10, A11, A12, A13, A14.
  - Downstream: Provider CRM Gateway.
* **Persistence & Provenance:** Persisted to PostgreSQL `idr_packages` and `idr_package_manifests`.

---

## 5. Cross-Agent Dependency Contracts & Execution Policies

### 5.1 Formal Dependency Flow

| Target Agent | Strict Prerequisites | Concurrency Mode | Invalidation Trigger |
|:---|:---|:---:|:---|
| **A01** | Raw Claim Payload | Standalone | Upstream file re-upload |
| **A08** | Ingested Files + Tenant Scope | Concurrent with A01 | File content update |
| **A09** | A08 Document Stored | Sequential post-A08 | Document re-intake |
| **A02** | A01 Canonical Claim + Active Remittance | Standalone Explicit | New remittance or revised claim |
| **A11** | A08/A09 Contract Extraction | Concurrent with Phase 2 | Contract document update |
| **A03** | Exact Persisted A02 + Verified A11 Benchmark | Standalone Explicit | A02 version increment / benchmark revocation |
| **A04** | A02 Adjudication Context | Autonomous when A02 ready | Adjudication update |
| **A05** | A01 Claim Facts + Policy Coverage | Autonomous | Plan fact change / Notice & Consent update |
| **A06** | Remittance Trigger Date + Jurisdiction | Autonomous | Remittance date correction |
| **A10** | A08 Records + A09 Entities | Autonomous | Document add/remove |
| **A07** | Multiple A05 Eligible Claims + A06 Deadlines | Batch Pipeline | Claim status change |
| **A12** | A02 + A03 + A11 Financials | Post-Phase 2 Aggregation | Line financial modification |
| **A14** | Historical Remittance + A04 Intelligence | Asynchronous Analytics | New remittance batch ingested |
| **A13** | A03 + A10 + A12 + A14 Outputs | Strategy Synthesis | Underpayment or readiness change |
| **A15** | Approved Outputs A01–A14 | Final Package Gate | Any upstream version change |

### 5.2 Invocation Policies
1. **Explicit vs. Automatic Execution:**
   - **A02 (Claim Analysis)** and **A03 (Underpayment Detection)** must be **explicitly invoked** by an authorized user or scheduled workflow; they must never trigger unconstrained cascading runs.
2. **Parallel Branches:**
   - Once A01 and Remittance evidence are registered, **A05 (Eligibility)**, **A06 (Deadlines)**, and **A10 (Evidence Readiness)** may execute in parallel.
3. **No Silent Cascades:**
   - An update to an A01 claim does not automatically re-run the entire pipeline. It sets a `STALE_SNAPSHOT` flag on downstream records and pauses for workflow orchestration.

---

## 6. Data Integrity, Safety & Security Rules

1. **Deterministic Financial Math:**
   - Float (`float`, `DOUBLE PRECISION`) is strictly forbidden for financial calculations. Python `Decimal` with 2 to 4 decimal places must be used in all domain logic.
2. **Timezone & Date Standards:**
   - Database timestamps must use `TIMESTAMP WITH TIME ZONE` and be recorded in UTC.
   - Statutory countdowns (30 business days, 90 calendar days) use date-only (`datetime.date`) arithmetic based on the official place of service local calendar and US Federal Holidays (5 U.S.C. § 6103).
3. **Tenant Security:**
   - Every database query and cache lookup must include `organization_id` in the `WHERE` clause. Cross-tenant leakage is a critical security violation.
4. **LLM Operational Bounds:**
   - System local Ollama (`llama3.2:latest`) or approved cloud LLMs are restricted to narrative drafting, clinical rebuttal formatting, and summarization. LLMs are prohibited from computing numbers, altering fee schedules, or fabricating statutory legal dates.

---

## 7. Decision Register & Unresolved Architectural Matters

The following unresolved decisions require formal review and mutual sign-off by **Developer 1 (D1)** and **Developer 2 (D2)**:

| # | Architectural Decision Needed | Proposed Recommendation | Approval Required | Impact |
|:---:|:---|:---|:---:|:---|
| **DR-01** | **Shared Execution Envelope Adoption** | Standardize all agents on `CommonExecutionEnvelope` with input snapshot SHA-256 hashes. | Joint D1 & D2 | Cross-agent handoff contracts & workflow telemetry |
| **DR-02** | **A11 to A03 Benchmark Handoff Format** | Enforce a cryptographic signature or explicit DB state (`is_verified=True`, `verified_by`) before A03 consumes contract benchmarks. | Joint D1 & D2 | Prevents automated unverified contract text from creating false underpayments |
| **DR-03** | **Shared Alembic Migration Ownership** | Designate one developer or a locked serial numbering system (e.g. `YYYYMMDD_XXXX`) for shared migration scripts to prevent merge collisions. | Joint D1 & D2 / Project Owner | Database schema stability |
| **DR-04** | **A07 Batching Algorithm Constraints** | Limit Phase 1 batching to identical NPI, identical payer, and identical CPT section with $\le 25$ lines per CMS 2026 rules. | D1 Approval | Agent A07 implementation scope |
| **DR-05** | **Provider CRM Handoff Contract** | Finalize export format for A15 $\rightarrow$ CRM: signed JSON manifest + PDF package bundle. | Joint D1 & D2 / CRM Owner | Product boundary between Pre-IDR and CRM |
| **DR-06** | **Stale Result Invalidation Policy** | Implement soft invalidation (status flag `STALE_UPSTREAM_MODIFIED`) rather than hard deletes when claims are amended. | Joint D1 & D2 | Audit trail preservation & idempotency |

---
*End of Specification. Maintained under Provider Pre-IDR Engineering Governance.*
