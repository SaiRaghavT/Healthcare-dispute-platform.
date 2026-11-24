# DEVELOPER 1 ARCHITECTURAL CONNECTIVITY AUDIT (A01–A07)
## Provider Pre-IDR Engine — Comprehensive Cross-Agent & LangGraph Integration Verification

**Audit Date:** November 21, 2026  
**Auditor:** Developer 1 (D1 Lead Architect & AI Systems Engineer)  
**Assigned Ownership:** A01–A07 (Claim & Regulatory Intelligence)  
**Governing Documents (Source of Truth):**
- `PROJECT_RULES.md` (Approved Baseline)
- `AGENT_CONTRACTS.md` (Version 1.0.0-PROPOSED)
- `IMPLEMENTATION_PLAN.md` (Version 1.0.0)
- `docs/provider-preidr-agent-workflow.md`
- `docs/a02-financial-evidence-contract.md` (v1.1)
- `docs/a01-a02-a03-verification.md`
- `AGENTS.md` & `README.md`

---

## A. Executive Summary

This audit evaluates the architectural connectivity, data contracts, execution boundaries, and workflow integration for Developer 1's agents (**A01 through A07**) across the Provider Pre-IDR Engine.

The primary finding is that while **individual domain services and standalone API endpoints for A01–A07 are functionally implemented and verified by extensive unit/integration tests**, their **architectural connectivity across the LangGraph orchestration engine, database persistence layers, and the React frontend contains significant discrepancies, incomplete handoffs, and serialization distortions** compared to the documented system specification.

### Quantitative Summary of Connections
| Connection Category | Count | Status Notes |
|---|:---:|---|
| **Total Analyzed Integration Points** | **28** | Cross-agent data handoffs, graph edges, and API/UI routes |
| **Fully Verified & Functioning Connections** | **11** | Clean data flow, contracts matched, tests passing |
| **Broken Connections** | **7** | Node stubs, auto-triggering without guards, missing state checks |
| **Missing Connections** | **6** | Tables missing (A04/A05 DB), UI endpoints uncalled, A05/A06 unread by A07 |
| **Topology Distortions / Undocumented Serializations** | **4** | Linearization of documented parallel branches; arbitrary sequencing |

---

## B. Documented Architecture Baseline

According to `PROJECT_RULES.md`, `AGENT_CONTRACTS.md`, and `IMPLEMENTATION_PLAN.md`:

```
Phase 1: Intake & Docs       A01 (Claim Intake) ─────────────────────────┐
                             A08 (Doc Intake) ────► A09 (OCR/Extract)    │
                                                                         │
Phase 2: Financial Recon     Remittance (835) ────► A02 (Claim Analysis) ◄┘
                                                           │
                             A11 (Verified Benchmark) ─────┼─────────────► A04 (CARC/RARC)
                                   │                       ▼
                                   └──────────────► A03 (Underpayment)
                                                           │
Phase 3: Regulatory Checks   A01 Facts ───────────► A05 (Federal Eligibility) ──┐
                             Trigger Dates ───────► A06 (Deadlines) ────────────┼──► [Parallel]
                             A08/A09 Docs ────────► A10 (Readiness) ────────────┘
                                                           │
Phase 4: Batch & Strategy    A05 (Eligible) + A06 ─► A07 (Batching Intelligence)
                             A02 + A03 + A11 ─────► A12 (Consolidated Exposure)
                             A04 + Remittance ────► A14 (Payer Intelligence)
                             A10 + A12 + A14 ─────► A13 (BATNA & Strategy)
                                                           │
Phase 5: Package Assembly    Approved A01–A14 ────► A15 (IDR Preparation Package)
                                                           │
CRM Operational Boundary     Provider CRM Gateway ◄─ [Human Certification Gate]
```

### Key Architectural Invariants Defined in Documentation:
1. **System of Record:** PostgreSQL is the sole authoritative system of record. Every agent result that is consumed downstream must be persisted to a designated table with immutable versioning and SHA-256 snapshot hashes (`AGENT_CONTRACTS.md` §1 & §3).
2. **Dual-Mode Reusability:** Every agent must encapsulate its core business logic in a standalone service callable by API endpoints, CLI tools, and LangGraph workflow nodes using the **exact same underlying service classes** (`AGENT_CONTRACTS.md` §1.2).
3. **Explicit vs. Automatic Invocation:**
   - **A02** and **A03** must be **explicitly invoked**; A03 must **never** run automatically after A02 (`PROJECT_RULES.md` §5.2).
   - **A06** requires explicit opt-in (`run_deadline_intelligence=True`).
   - **A07** requires explicit opt-in (`run_batching_intelligence=True`).
4. **Parallel Execution in Phase 3:** Once A01 and Remittance evidence are registered, **A05 (Eligibility)**, **A06 (Deadlines)**, and **A10 (Evidence Readiness)** are independent and documented to run in parallel (`AGENT_CONTRACTS.md` §5.2).
5. **Fail-Closed Statutory Gates:** A05 and A06 must fail closed when mandatory facts are missing; they must never invent or default dates or legal facts (`PROJECT_RULES.md` §7, `AGENT_CONTRACTS.md` §1.5).
6. **Zero Recalculation:** Downstream agents must consume frozen upstream snapshots; A03 and A12 must never recalculate A02 financials.

---

## C. Agent Connectivity Matrix (A01–A07)

| Agent | Expected Upstream | Actual Upstream | Expected Downstream | Actual Downstream | Status | Details / Defect Reference |
|:---|:---|:---|:---|:---|:---:|:---|
| **A01** Claim Intake & Validation | External FHIR R4 / 837 payload or provider submission | FHIR payloads via `/claims/intake` and `/claim-submissions` | A02, A05, A06, A07, A08, A15 | A08, A02, A05, A06, A07 via LangGraph state | **PASS** | Promotes claim attributes to top-level state; canonical records persisted in PostgreSQL `canonical_claims`. |
| **A02** Claim Analysis | A01 canonical claim + active accepted ERA/835 remittance | In Standalone: DB query on `canonical_claims` + `remittance_records`. In LangGraph: `state["financial_analysis"]` | A03, A04, A12 | Standalone: API consumers. In LangGraph: `a03` and `a04` | **PARTIAL** | Standalone API is verified. In LangGraph, `node_a02_claim_analysis` is a pass-through STUB that does not invoke `ClaimAnalysisOrchestrator` or write DB snapshots (**ISSUE-01**). |
| **A03** Underpayment Detection | Persisted A02 snapshot (`snapshot_hash`) + verified A11 benchmark | Standalone: DB query on `claim_analyses` + contractual benchmarks. In LangGraph: `state["contractual_benchmark"]` | A12, A13, A15 | Standalone: API consumers. In LangGraph: `a04_carc_rarc` | **BROKEN** | Standalone API is verified. In LangGraph, `node_a03_underpayment_detection` uses inline subtraction without calling `UnderpaymentService`, lacks DB persistence, and auto-executes without an explicit invocation guard (**ISSUE-02**, **ISSUE-03**). |
| **A04** CARC/RARC Intelligence | A02 adjudication + A09 extracted clinical summary | In LangGraph: `state["carc_codes"]`, `state["extracted_entities"]`, and `state["financial_analysis"]` | A13, A14, A15, Frontend UI | In LangGraph: `a05_federal_idr_eligibility` (arbitrary edge) | **PARTIAL** | Full service logic and Ollama/deterministic rebuttals verified. However, A04 has NO PostgreSQL table/migration (**ISSUE-04**), its output dead-ends in state without downstream D2 consumers, and it has NO frontend UI view (**ISSUE-05**). |
| **A05** Federal IDR Eligibility | A01 claim facts + policy coverage/network status | In LangGraph: Promoted state attributes from A01 | A06, A07, A13, A15, Frontend UI | In LangGraph: `a06_deadline_intelligence` | **PARTIAL** | Strict fail-closed logic and $15 fee verified. However, A05 has NO PostgreSQL table/migration (**ISSUE-06**), A07 fails to inspect A05 eligibility (**ISSUE-07**), and the frontend shows hardcoded "Not Assessed" (**ISSUE-08**). |
| **A06** Deadline Intelligence | Verified payment receipt date/ref + A05 regime | In LangGraph: `verified_payment_receipt_date`, `idr_statutory_regime` from A05 | A07, A13, A15, Operations UI | In LangGraph: `a10_evidence_readiness` | **PASS / PARTIAL** | Real service and PostgreSQL persistence (`deadline_assessments`) verified. Connected to A05 regime. However, in graph A06 transitions to A10 arbitrarily (**ISSUE-09**), and A07 fails to consume A06's timing assessment (**ISSUE-10**). |
| **A07** Batching Intelligence | A01 candidate claims + A05 eligibility + A06 deadlines | In LangGraph: Reconstructed claims from `state["canonical_claim"]` | A13, A15, Operations UI | In LangGraph: `END` | **PARTIAL** | Real Ollama/deterministic service, rules, and DB persistence (`a07_batch_assessment`) verified. However, in LangGraph it ignores A05 eligibility and A06 deadlines (**ISSUE-07**, **ISSUE-10**), and the UI uses hardcoded demo claims (**ISSUE-11**). |

---

## D. LangGraph Connectivity Matrix

Detailed analysis of the compiled graph topology in `backend/app/modules/provider_preidr/graph/workflow.py`:

| Source Node | Target Node | Expected Condition (Docs) | Actual Condition in Code | State Fields Transferred | Status | Defect Reference |
|:---|:---|:---|:---|:---|:---:|:---|
| `__start__` | `a01_intake` | Unconditional entry | `set_entry_point("a01_intake")` | `claim_id`, `organization_id`, `raw_payload`, `canonical_claim` | **PASS** | Entry point properly bound. |
| `a01_intake` | `a08_document_intake` | Claim registered successfully | `route_after_a01`: `state.get("is_claim_registered") == True` | Promoted: `place_of_service`, `provider_specialty`, `state_of_service`, `coverage_type`, `network_status` | **PASS** | Validates registration and promotes routing attributes. |
| `a01_intake` | `END` | Registration failed or missing claim | `not state.get("is_claim_registered")` | `errors`, `halt_reason` | **PASS** | Fails closed on missing claim. |
| `a08_document_intake` | `a09_document_intelligence` | Sequential document extraction | Normal edge (`workflow.add_edge`) | `ingested_documents` | **PASS** | Documents handed to OCR/extraction. |
| `a09_document_intelligence` | `bridge_remittance` | Remittance evidence gating | Normal edge (`workflow.add_edge`) | `extracted_entities`, `extracted_eob` | **PASS** | Connects document entities to bridge. |
| `bridge_remittance` | `a02_claim_analysis` | Accepted active remittance present | `route_after_remittance_bridge`: `has_active_remittance == True` | `has_active_remittance`, `remittance_record_id` | **PASS** | Properly gates A02 on remittance. |
| `bridge_remittance` | `a05_federal_idr_eligibility` | No remittance, but deadline intelligence requested on denial receipt | `route_after_remittance_bridge`: `not has_active_remittance and run_deadline_intelligence and verified_payment_receipt_date` | `verified_payment_receipt_date`, `payment_receipt_evidence_ref` | **PASS** | Allows deadline routing on denial receipts. |
| `bridge_remittance` | `END` | No remittance and no deadline request | `else -> END` | `halt_reason` | **PASS** | Safe termination when prerequisites unmet. |
| `a02_claim_analysis` | `a03_underpayment_detection` | **Explicit user request** + verified contractual benchmark | `route_after_a02`: `state.get("snapshot_hash") and state.get("contractual_benchmark")` | `analysis_id`, `snapshot_hash`, `financial_analysis` | **BROKEN** | **Violation of PROJECT_RULES §5.2:** Auto-triggers without explicit invocation flag (**ISSUE-02**). |
| `a02_claim_analysis` | `a04_carc_rarc` | No contractual benchmark in state | `route_after_a02`: `else -> a04_carc_rarc` | `financial_analysis`, `carc_codes`, `rarc_codes` | **PASS** | Bypasses A03 when benchmark unavailable. |
| `a03_underpayment_detection` | `a04_carc_rarc` | Sequential execution | Normal edge (`workflow.add_edge`) | `underpayment_status`, `potential_underpayment_amount` | **PASS** | Continues pipeline after underpayment check. |
| `a04_carc_rarc` | `a05_federal_idr_eligibility` | Parallel Phase 3 branch | Normal edge (`workflow.add_edge`) | `carc_rarc_analysis`, `clinical_rebuttal` | **DISTORTION** | Serializes independent Phase 3 agents into a linear pipeline (**ISSUE-12**). |
| `a05_federal_idr_eligibility` | `a06_deadline_intelligence` | Explicit opt-in (`run_deadline_intelligence=True`) | `route_after_a05`: `state.get("run_deadline_intelligence") == True` | `idr_statutory_regime`, `is_idr_eligible` | **PASS** | Respects explicit A06 invocation flag and passes jurisdiction. |
| `a05_federal_idr_eligibility` | `a10_evidence_readiness` | A06 not requested | `route_after_a05`: `else -> a10_evidence_readiness` | `idr_statutory_regime` | **PASS** | Fallback path when deadlines unrequested. |
| `a06_deadline_intelligence` | `a10_evidence_readiness` | Parallel Phase 3 branch | Normal edge (`workflow.add_edge`) | `next_deadline_name`, `next_deadline_date`, `deadline_milestones` | **DISTORTION** | Sequences A10 after A06 rather than after A09 (**ISSUE-09**). |
| `a10_evidence_readiness` | `a07_batching_intelligence` | Explicit opt-in (`run_batching_intelligence=True`) | `route_after_a10`: `state.get("run_batching_intelligence") == True` | `readiness_status`, `canonical_claim` | **PASS** | Respects explicit A07 invocation flag. |
| `a10_evidence_readiness` | `END` | A07 not requested | `route_after_a10`: `else -> END` | `readiness_status` | **PASS** | Natural pipeline termination when batching unneeded. |
| `a07_batching_intelligence` | `END` | Batch evaluation complete | Normal edge (`workflow.add_edge`) | `batched_groups`, `incompatible_batch_claims` | **PASS** | Pipeline terminates at A07. |

---

## E. Data Contract Matrix

Comparison of documented Pydantic / SQLAlchemy schemas vs. actual data payloads exchanged:

| Connection / Boundary | Documented Required Input (`AGENT_CONTRACTS.md`) | Actual Implementation Input | Documented Required Output | Actual Implementation Output | Status |
|:---|:---|:---|:---|:---|:---:|
| **A01 $\rightarrow$ State** | `organization_id`, `raw_payload`, `service_lines` | Ingested via API; promoted in `node_a01_intake` | `claim_id`, `canonical_claim`, `source_hash`, `is_claim_registered` | `claim_id`, `canonical_claim`, `is_claim_registered`, promoted POS/specialty/state | **PASS** |
| **A02 $\rightarrow$ A03** | `analysis_id`, `analysis_version`, `snapshot_hash` (matching PostgreSQL) | In Standalone: Exact DB match verified. In Graph: `state.get("snapshot_hash")` | `underpayment_id`, `underpayment_status`, `total_underpayment_amount`, line findings | In Standalone: Complete. In Graph: Simple dict with inline string amounts | **BROKEN (in Graph)** |
| **A09 $\rightarrow$ A04** | Document entities: `CARC_CODE`, `RARC_CODE`, `CLINICAL_SUMMARY`, `PATIENT_ACUITY` | `node_a04_carc_rarc` parses `extracted_entities` for exact fields | `assessment_id`, `clinical_rebuttal`, `is_downcoded`, `recommended_dispute_arguments` | `output.clinical_rebuttal`, `output.is_downcoded`, `output.recommended_dispute_arguments` | **PASS** |
| **A01 $\rightarrow$ A05** | `coverage_type`, `network_status`, `place_of_service`, `provider_specialty`, `state_of_service` | Promoted top-level state fields in `node_a01_intake` | `is_eligible`, `statutory_regime`, `federal_admin_fee`, `exclusion_reasons` | `is_idr_eligible`, `idr_statutory_regime`, `idr_federal_admin_fee` ($15) | **PASS** |
| **A05 $\rightarrow$ A06** | `statutory_regime` (Federal NSA vs Specified State Law), `claim_id`, `remittance_date` | `state.get("idr_statutory_regime")`, `verified_payment_receipt_date`, `payment_receipt_evidence_ref` | `next_deadline_name`, `next_deadline_date`, `milestones`, `cooling_off_assessment` | `next_deadline_name`, `next_deadline_date`, `milestones`, `deadline_analysis` | **PASS** |
| **A05 $\rightarrow$ A07** | List of claims confirmed `is_idr_eligible == True` | `node_a07_batching_intelligence` inspects ONLY `state["canonical_claim"]` | `proposed_batches` containing ONLY eligible claims | Groups proposed without verifying A05 eligibility | **BROKEN** |
| **A06 $\rightarrow$ A07** | Active statutory window & non-prohibited cooling-off status | `node_a07_batching_intelligence` parses only receipt date | Claims rejected if deadline expired or cooling-off prohibited | Deadlines/cooling-off from A06 are never evaluated by A07 | **BROKEN** |
| **A04 $\rightarrow$ DB** | `carc_rarc_assessments` table (`AGENT_CONTRACTS.md` line 435) | None (transient in-memory return) | Persisted assessment record | Table does not exist in PostgreSQL | **MISSING** |
| **A05 $\rightarrow$ DB** | `idr_eligibility_determinations` table (`AGENT_CONTRACTS.md` line 494) | None (transient in-memory return) | Persisted eligibility record | Table does not exist in PostgreSQL | **MISSING** |
| **A06 $\rightarrow$ DB** | `deadline_assessments` table (`AGENT_CONTRACTS.md` line 544) | Handled by `assessment_repository.py` | Persisted assessment record | Persisted in `deadline_assessments` (migration 0018) | **PASS** |
| **A07 $\rightarrow$ DB** | `batched_dispute_groups` / `a07_batch_assessment` (`AGENT_CONTRACTS.md` line 620) | Handled by `assessment_repository.py` | Persisted assessment record | Persisted in `a07_batch_assessment` (migration 0021) | **PASS** |

---

## F. Missing, Broken, and Distorted Connections

### ISSUE-01: Agent A02 is a Stub in LangGraph Workflow
- **Severity:** HIGH
- **Component Affected:** `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a02_claim_analysis`)
- **Documented Behavior:** A02 must execute `ClaimAnalysisOrchestrator.analyze_claim` against the canonical claim and active remittance, computing exact line-level balances and freezing a persisted analysis snapshot in PostgreSQL.
- **Actual Implementation:** Lines 266–305 of `nodes.py` simply check if `state.get("financial_analysis")` exists and echoes it back. It does not invoke the orchestrator or write to PostgreSQL.
- **Workflow Impact:** The LangGraph workflow cannot calculate claim financials from scratch; it requires an external process to pre-compute and inject financials into state.
- **Recommended Correction:** Wire `node_a02_claim_analysis` to instantiate `ClaimAnalysisOrchestrator` using the session database connection when `analysis_id` is not pre-populated.

---

### ISSUE-02: Agent A03 Auto-Triggers Without Explicit Invocation Guard
- **Severity:** HIGH
- **Component Affected:** `backend/app/modules/provider_preidr/graph/workflow.py` (`route_after_a02`)
- **Documented Behavior:** `PROJECT_RULES.md` §5.2 states: *"A02 and A03 are explicitly invoked. A03 must not run automatically after A02."*
- **Actual Implementation:** In `workflow.py`, `route_after_a02` automatically branches to `a03_underpayment_detection` whenever `snapshot_hash` and `contractual_benchmark` are present in state, without checking an explicit user flag.
- **Workflow Impact:** A03 executes unprompted during automated workflow runs, violating the explicit-action design standard.
- **Recommended Correction:** Add `run_underpayment_detection: bool = False` to `ProviderPreIdrState`, and update `route_after_a02` to require `state.get("run_underpayment_detection", False)`.

---

### ISSUE-03: Agent A03 Uses Inline Math Instead of Domain Service in LangGraph
- **Severity:** HIGH
- **Component Affected:** `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a03_underpayment_detection`)
- **Documented Behavior:** A03 must invoke `UnderpaymentService`, validating input snapshot provenance against the database and persisting findings to `underpayment_assessments` and `underpayment_findings`.
- **Actual Implementation:** Lines 355–373 of `nodes.py` perform crude inline subtraction (`diff = benchmark_amount - allowed_amount`) without calling `UnderpaymentService` and without persisting records.
- **Workflow Impact:** Dual-mode reusability is broken. Workflow results bypass database audit trails and finding builders.
- **Recommended Correction:** Refactor `node_a03_underpayment_detection` to invoke `UnderpaymentService.assess_underpayment`.

---

### ISSUE-04: Agent A04 Missing PostgreSQL Persistence Schema
- **Severity:** MEDIUM
- **Component Affected:** `backend/app/modules/provider_preidr/models/` and Alembic migrations
- **Documented Behavior:** `AGENT_CONTRACTS.md` line 435 states: *"Persistence: Persisted to PostgreSQL `carc_rarc_assessments`."*
- **Actual Implementation:** There is no model or migration for `carc_rarc_assessments`. Results exist solely in memory.
- **Workflow Impact:** Rebuttals and CARC/RARC analyses cannot be audited historically across user sessions without re-running the agent.
- **Recommended Correction:** Create SQLAlchemy model `CarcRarcAssessmentRecord` and Alembic migration `20261122_0022_a04_carc_rarc_assessment.py`.

---

### ISSUE-05: Agent A04 Has Zero Frontend Integration
- **Severity:** MEDIUM
- **Component Affected:** `apps/provider-portal/src/features/`
- **Documented Behavior:** Provider analysts must be able to view CARC/RARC interpretations, downcoding warnings, and generated clinical rebuttals.
- **Actual Implementation:** `ClaimWorkspaceContent.tsx` has no tab for CARC/RARC intelligence. The clinical rebuttal is completely absent from the UI.
- **Workflow Impact:** Analysts cannot review or copy dispute arguments produced by A04.
- **Recommended Correction:** Add a "Denial Intelligence & Rebuttal" sub-panel or tab in `ClaimWorkspaceContent.tsx` displaying A04's output.

---

### ISSUE-06: Agent A05 Missing PostgreSQL Persistence Schema
- **Severity:** MEDIUM
- **Component Affected:** `backend/app/modules/provider_preidr/models/` and Alembic migrations
- **Documented Behavior:** `AGENT_CONTRACTS.md` line 494 states: *"Persistence: Persisted to PostgreSQL `idr_eligibility_determinations`."*
- **Actual Implementation:** No model or migration exists for `idr_eligibility_determinations`.
- **Workflow Impact:** Eligibility decisions cannot be referenced by version in formal dispute manifests.
- **Recommended Correction:** Create SQLAlchemy model `IdrEligibilityRecord` and Alembic migration `20261122_0023_a05_eligibility_determination.py`.

---

### ISSUE-07: Agent A07 Ignores Upstream A05 Eligibility Determinations
- **Severity:** CRITICAL
- **Component Affected:** `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a07_batching_intelligence`)
- **Documented Behavior:** `PROJECT_RULES.md` §5.5 & `AGENT_CONTRACTS.md` line 604: *"A07 consumes A05 eligibility ... to ensure all grouped claims have active, non-expired statutory windows and are eligible."*
- **Actual Implementation:** In `node_a07_batching_intelligence` (lines 716–766), candidate claims are packaged directly from `state["canonical_claim"]` without checking `state.get("is_idr_eligible")`. If A05 marked the claim ineligible, A07 still includes it in batching generation.
- **Workflow Impact:** Legally ineligible claims can be proposed for batched Federal IDR disputes, risking statutory rejection and wasted administrative fees.
- **Recommended Correction:** In `node_a07_batching_intelligence`, check `if state.get("is_idr_eligible") is False: reject claim with statutory ineligibility note`.

---

### ISSUE-08: Frontend Displays Mock "Not Assessed" for A05 Federal IDR Eligibility
- **Severity:** MEDIUM
- **Component Affected:** `apps/provider-portal/src/data/idrReadinessDemo.ts` and `apps/provider-portal/src/features/readiness/`
- **Documented Behavior:** The readiness screen and claim detail view should reflect the real A05 evaluation from the backend.
- **Actual Implementation:** Hardcoded in `idrReadinessDemo.ts`: *"No A05 assessment is connected. An authorized reviewer must confirm applicable case facts."* No API service calls `POST /api/v1/provider-preidr/federal-idr/evaluate`.
- **Workflow Impact:** Users cannot see the Federal IDR eligibility status, statutory regime, or $15 administrative fee in the portal.
- **Recommended Correction:** Create `federalIdrService.ts` and surface eligibility badges in `ClaimDetailView.tsx`.

---

### ISSUE-09: LangGraph Topology Sequentially Links A06 to A10
- **Severity:** LOW
- **Component Affected:** `backend/app/modules/provider_preidr/graph/workflow.py` (`route_after_a05` and normal edge `a06 -> a10`)
- **Documented Behavior:** A10 evaluates document completeness from A08/A09. It has no dependency on statutory deadlines calculated by A06.
- **Actual Implementation:** The graph pipes `a06_deadline_intelligence -> a10_evidence_readiness` because the graph is strictly linear.
- **Workflow Impact:** Delays A10 execution until A06 completes; if A06 halts with an error, A10 does not run.
- **Recommended Correction:** Branch A05, A06, and A10 from A09 in parallel, or document the intentional linearization rationale in `workflow.py`.

---

### ISSUE-10: Agent A07 Ignores Upstream A06 Deadline Status
- **Severity:** CRITICAL
- **Component Affected:** `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a07_batching_intelligence`)
- **Documented Behavior:** `AGENT_CONTRACTS.md` line 604 & Audit Instructions: *"A07 consumes A06 deadline assessment and does not independently recalculate deadlines."*
- **Actual Implementation:** `node_a07_batching_intelligence` does not read `state.get("deadline_analysis")` or `state.get("is_deadline_expired")`. It only parses the raw receipt date.
- **Workflow Impact:** Expired disputes or claims currently in a cooling-off prohibition lockout can be incorrectly batched.
- **Recommended Correction:** Pass `state.get("deadline_analysis")` into `BatchCandidateClaim` and have `batching_rules.py` verify that `is_deadline_expired == False` and cooling-off is not prohibited.

---

### ISSUE-11: Frontend Batching View Disconnected from Real Backend Claims
- **Severity:** MEDIUM
- **Component Affected:** `apps/provider-portal/src/features/operations/BatchingWorkspaceView.tsx`
- **Documented Behavior:** The batching workspace should allow users to select from real canonical claims retrieved from the backend.
- **Actual Implementation:** `BatchingWorkspaceView.tsx` uses hardcoded `INITIAL_DEMO_CLAIMS` and falls back to a mock demo assessment if the backend endpoint fails.
- **Workflow Impact:** Users cannot batch real claims ingested through A01.
- **Recommended Correction:** Replace `INITIAL_DEMO_CLAIMS` with a fetch to `GET /api/v1/provider-preidr/organizations/{org_id}/canonical-claims`.

---

### ISSUE-12: Complete Graph Workflow Route Never Called by Frontend
- **Severity:** HIGH
- **Component Affected:** `apps/provider-portal/src/` (Global)
- **Documented Behavior:** The portal should provide an action to run the end-to-end agent workflow for a claim.
- **Actual Implementation:** The FastAPI route `POST /api/v1/provider-preidr/workflow/claims/{claim_id}/run` is never referenced anywhere in `apps/provider-portal`.
- **Workflow Impact:** The LangGraph workflow is exercised only in backend unit/integration tests, never by the human UI.
- **Recommended Correction:** Add a "Run Complete Agent Workflow" action in `ClaimLifecycleStepper.tsx` or `ClaimDetailView.tsx` calling `/workflow/claims/{claim_id}/run`.

---

## G. Developer Ownership Boundary (D1 vs D2 vs Shared)

| Issue ID | Description | Ownership | Can D1 Fix Independently? | Coordination Required |
|:---|:---|:---:|:---:|:---|
| **ISSUE-01** | Wire real `ClaimAnalysisOrchestrator` in `node_a02_claim_analysis` | **D1** | **YES** | D1 owns A02. Affects shared `nodes.py` but stays within D1 scope. |
| **ISSUE-02** | Add explicit invocation guard to `route_after_a02` for A03 | **D1** | **YES** | D1 owns A02 and A03. Requires adding field to `ProviderPreIdrState`. |
| **ISSUE-03** | Replace inline subtraction in `node_a03_underpayment_detection` with `UnderpaymentService` | **D1** | **YES** | D1 owns A03. Stays within D1 domain logic. |
| **ISSUE-04** | Create PostgreSQL persistence table for A04 CARC/RARC | **D1** | **YES (Coordinated Migration)** | D1 owns A04; shared migration numbering protocol applies. |
| **ISSUE-05** | Add Frontend UI view for A04 Clinical Rebuttals | **D1** | **YES** | D1 owns A04 presentation layer in portal. |
| **ISSUE-06** | Create PostgreSQL persistence table for A05 IDR Eligibility | **D1** | **YES (Coordinated Migration)** | D1 owns A05; shared migration numbering protocol applies. |
| **ISSUE-07** | Enforce A05 eligibility check inside `node_a07_batching_intelligence` | **D1** | **YES** | Both A05 and A07 are owned by D1. |
| **ISSUE-08** | Connect Frontend to A05 Federal IDR Eligibility API | **D1** | **YES** | D1 owns A05 presentation layer. |
| **ISSUE-09** | Re-architect LangGraph Phase 3 parallel execution | **SHARED** | **NO** | Graph topology affects D2's A10 node. Requires joint D1/D2 approval. |
| **ISSUE-10** | Enforce A06 deadline/cooling-off check inside `node_a07_batching_intelligence` | **D1** | **YES** | Both A06 and A07 are owned by D1. |
| **ISSUE-11** | Connect `BatchingWorkspaceView.tsx` to real registered claims | **D1** | **YES** | D1 owns A07 presentation layer. |
| **ISSUE-12** | Wire frontend button to `POST /workflow/claims/{claim_id}/run` | **SHARED** | **COORDINATED** | UI invokes full pipeline containing D1 and D2 nodes. |

---

## H. Implemented Architecture Diagram

The Mermaid diagram below reflects the **actual implemented architecture**, distinguishing verified connections, broken connections, missing persistence, and explicit invocation guards:

```mermaid
flowchart TD
    subgraph Phase1["Phase 1: Claim Intake & Documents"]
        RawClaim["Inbound Claim Payload"] -->|API Intake| A01["A01: Claim Intake & Validation<br/>(Persisted: canonical_claims)"]
        RawDocs["Supporting Files"] -->|API Upload| A08["A08: Document Intake<br/>(Persisted: documents)"]
        A01 -->|"route_after_a01<br/>[VERIFIED]"| A08
        A08 -->|Normal Edge| A09["A09: Document Intelligence<br/>(Extracted Entities & OCR)"]
    end

    subgraph Phase2["Phase 2: Financial Reconciliation"]
        A09 -->|Normal Edge| BridgeRemit{"bridge_remittance<br/>(Has Remittance?)"}
        BridgeRemit -->|"Yes: route_after_remittance_bridge"| A02["A02: Claim Analysis<br/>[BROKEN: Stub in Graph - ISSUE-01]"]
        A02 -->|"route_after_a02<br/>[BROKEN: Auto-Triggers - ISSUE-02]"| A03["A03: Underpayment Detection<br/>[BROKEN: Inline Math - ISSUE-03]"]
        A02 -->|"No Benchmark in State"| A04["A04: CARC/RARC Intelligence<br/>[MISSING DB: ISSUE-04]"]
        A03 -->|Normal Edge| A04
        A09 -.->|"Clinical Summary Entities<br/>[VERIFIED]"| A04
    end

    subgraph Phase3["Phase 3: Regulatory & Procedural"]
        A04 -->|"Arbitrary Linear Edge<br/>[DISTORTION: ISSUE-12]"| A05["A05: Federal IDR Eligibility<br/>[MISSING DB: ISSUE-06]"]
        BridgeRemit -.->|"Denial Receipt Only"| A05
        A01 -.->|"Promoted POS/Coverage/Network<br/>[VERIFIED]"| A05
        A05 -->|"Explicit: run_deadline_intelligence<br/>[VERIFIED]"| A06["A06: Deadline Intelligence<br/>(Persisted: deadline_assessments)"]
        A05 -.->|"Passes idr_statutory_regime<br/>[VERIFIED]"| A06
        A05 -->|"Deadlines Unrequested"| A10["A10: Evidence Readiness<br/>(Statutory Checklists)"]
        A06 -->|"Arbitrary Linear Edge<br/>[DISTORTION: ISSUE-09]"| A10
    end

    subgraph Phase4["Phase 4: Batching & Future Agents"]
        A10 -->|"Explicit: run_batching_intelligence<br/>[VERIFIED]"| A07["A07: Batching Intelligence<br/>(Persisted: a07_batch_assessment)"]
        A05 x-.-x|"IGNORING ELIGIBILITY<br/>[BROKEN: ISSUE-07]"| A07
        A06 x-.-x|"IGNORING DEADLINES<br/>[BROKEN: ISSUE-10]"| A07
        A07 -->|Normal Edge| GraphEnd["END"]
        A10 -->|"Batching Unrequested"| GraphEnd
    end

    subgraph FrontendUI["React Provider Portal"]
        UI_Claim["ClaimDetailView<br/>(Tabs: Overview, Analysis, Underpayment)"]
        UI_A04["A04 Clinical Rebuttals<br/>[MISSING VIEW: ISSUE-05]"]
        UI_A05["A05 Eligibility<br/>[HARDCODED DEMO: ISSUE-08]"]
        UI_A06["DeadlineCenterView<br/>(Direct A06 API - Standalone)"]
        UI_A07["BatchingWorkspaceView<br/>[DISCONNECTED: Demo Claims - ISSUE-11]"]
        UI_Workflow["Workflow Trigger<br/>[DISCONNECTED: Route Uncalled - ISSUE-12]"]
    end

    classDef pass stroke:#16a34a,stroke-width:2px;
    classDef broken stroke:#dc2626,stroke-width:2px,stroke-dasharray: 5 5;
    classDef missing stroke:#d97706,stroke-width:2px,stroke-dasharray: 2 2;
    classDef distortion stroke:#9333ea,stroke-width:2px;

    class A01,A08,A09,A06,BridgeRemit,GraphEnd pass;
    class A02,A03 broken;
    class A04,A05,UI_A04,UI_A05,UI_A07,UI_Workflow missing;
    class A10 distortion;
```

---

## I. Architectural Acceptance Checklist

| # | Architectural Requirement | Governing Document Reference | Implemented Status | Verification Evidence / Analysis |
|:---:|:---|:---|:---:|:---|
| 1 | A01 validates FHIR R4 claims, detects duplicates, and emits canonical records | `PROJECT_RULES` §4, `AGENT_CONTRACTS` §4.1 | **PASS** | `a01_claim_intake/` and `canonical_claims` table with duplicate checks. |
| 2 | A01 promotes claim attributes (POS, specialty, state, coverage) to top-level state | `docs/provider-preidr-agent-workflow.md` §1 | **PASS** | `node_a01_intake` extracts and sets fields in `ProviderPreIdrState`. |
| 3 | A02 consumes registered claim and active accepted remittance | `PROJECT_RULES` §4, `AGENT_CONTRACTS` §4.2 | **PASS (Standalone)** / **FAIL (Graph)** | Standalone API verifies active remittance; LangGraph node is a stub. |
| 4 | A02 uses Python Decimal with 2 to 4 decimal places for all financial math | `PROJECT_RULES` §6.1, `AGENT_CONTRACTS` §1.4 | **PASS** | Decimal throughout `financial_calculator.py` and `remittance_financial_projection.py`. |
| 5 | A02 produces immutable, versioned snapshot with SHA-256 hash | `PROJECT_RULES` §6, `AGENT_CONTRACTS` §4.2 | **PASS** | Stored in PostgreSQL `claim_analyses` with database trigger immutability. |
| 6 | A03 is explicitly invoked; never runs automatically after A02 | `PROJECT_RULES` §5.2 | **FAIL** | In LangGraph, `route_after_a02` auto-routes to A03 when benchmark exists. |
| 7 | A03 consumes exact A02 snapshot without recalculating financials | `PROJECT_RULES` §5.3, `AGENT_CONTRACTS` §4.3 | **PASS (Standalone)** / **PARTIAL (Graph)** | Standalone checks DB hash; graph node consumes `state["snapshot_hash"]`. |
| 8 | A03 distinguishes contractual benchmarks from CMS PUF / peer averages | `PROJECT_RULES` §5.4, `AGENT_CONTRACTS` §4.3 | **PASS** | Both standalone and graph classify PUF as `REFERENCE_SIGNAL_ONLY`. |
| 9 | A04 interprets CARC/RARC codes using authoritative catalogs | `PROJECT_RULES` §4, `AGENT_CONTRACTS` §4.4 | **PASS** | Catalog validated; `N56` is billing mismatch; CARC 150 triggers downcoding. |
| 10 | A04 consumes clinical narrative and acuity context from A09 | `AGENT_CONTRACTS` §4.4 | **PASS** | `node_a04_carc_rarc` extracts clinical text from A09 entities. |
| 11 | A04 persists assessment outcomes to PostgreSQL | `AGENT_CONTRACTS` §4.4 (line 435) | **FAIL** | No `carc_rarc_assessments` table, model, or migration exists. |
| 12 | A05 uses deterministic, versioned rules and fails closed on missing facts | `PROJECT_RULES` §7, `AGENT_CONTRACTS` §4.5 | **PASS** | Evaluates 45 CFR § 149; missing POS/coverage returns `INSUFFICIENT_DATA`. |
| 13 | A05 gates $15 federal administrative fee on dates $\ge$ June 11, 2026 | `AGENT_CONTRACTS` §4.5 | **PASS** | Tested and verified in `statutory_rules.py`. |
| 14 | A05 persists eligibility determinations to PostgreSQL | `AGENT_CONTRACTS` §4.5 (line 494) | **FAIL** | No `idr_eligibility_determinations` table, model, or migration exists. |
| 15 | A06 evaluates statutory deadlines from verified receipt dates without defaults | `PROJECT_RULES` §4, `AGENT_CONTRACTS` §4.6 | **PASS** | Rejects missing dates; calculates 30-day, 4-day, 3-day, 10-day milestones. |
| 16 | A06 does not automatically trigger A07 | `PROJECT_RULES` §5, Master Codex Prompt §4 | **PASS** | A06 transitions to A10; A07 requires explicit `run_batching_intelligence=True`. |
| 17 | A06 results are persisted with complete event provenance | `AGENT_CONTRACTS` §4.6 | **PASS** | Persisted in `deadline_assessments` and `deadline_events` tables. |
| 18 | A07 enforces CMS FY2026 batching rules ($\le 50$ lines, same NPI/payer, 3 pathways) | `AGENT_CONTRACTS` §4.7, CMS 2026 Notice | **PASS** | Full deterministic rules implemented and verified (53 tests). |
| 19 | A07 uses Ollama only when explicitly enabled; falls back gracefully | Master Codex Prompt §4, Acceptance Criteria | **PASS** | `use_ollama_batching` configuration field; error fallback verified. |
| 20 | A07 consumes upstream A05 eligibility and A06 deadline status | `PROJECT_RULES` §5.5, `AGENT_CONTRACTS` §4.7 | **FAIL** | `node_a07_batching_intelligence` ignores `is_idr_eligible` and `deadline_analysis`. |
| 21 | A07 persists batch assessments to PostgreSQL | `AGENT_CONTRACTS` §4.7, Migration 0021 | **PASS** | Persisted in `a07_batch_assessment` (verified on disposable cluster). |
| 22 | Common Execution Envelope standardizes all agent results with input hashes | `AGENT_CONTRACTS` §3 (DR-01) | **DOCUMENTATION CONFLICT** | Marked **PROPOSED** in `AGENT_CONTRACTS.md`; not yet adopted by D1/D2 services. |
| 23 | React Frontend connects to LangGraph connected workflow route | Master Codex Prompt §8 | **FAIL** | `POST /workflow/claims/{claim_id}/run` is uncalled by frontend. |
| 24 | React Frontend surfaces A04 Clinical Rebuttals and A05 Eligibility | Master Codex Prompt §8 | **FAIL** | No UI views or API services exist for A04 and A05 in frontend. |

---

## J. Prioritized Action Plan for Developer 1 (D1)

The following items are prioritized for D1 implementation upon user approval:

### Phase 1: High-Priority Graph & Logic Corrections (D1 Independent)
1. **Fix ISSUE-07 (A07 Eligibility Gate):** In `node_a07_batching_intelligence`, verify `state.get("is_idr_eligible") == True`. If false, partition claims into `incompatible_claims` with an explicit statutory ineligibility citation.
2. **Fix ISSUE-10 (A07 Deadline Gate):** In `node_a07_batching_intelligence`, verify that `state.get("is_deadline_expired") == False` and that the cooling-off period is not actively prohibited.
3. **Fix ISSUE-02 (A03 Explicit Invocation Guard):** Add `run_underpayment_detection: bool` to `ProviderPreIdrState`, and update `route_after_a02` so A03 executes only when explicitly requested by the caller.
4. **Fix ISSUE-01 (A02 Real Service Wiring):** Wire `node_a02_claim_analysis` to invoke `ClaimAnalysisOrchestrator.analyze_claim` using the session database connection when financial analysis is not pre-computed.
5. **Fix ISSUE-03 (A03 Real Service Wiring):** Wire `node_a03_underpayment_detection` to invoke `UnderpaymentService.assess_underpayment` and persist findings to PostgreSQL.

### Phase 2: Persistence & Schema Completeness (D1 Independent / Coordinated Migration)
6. **Fix ISSUE-04 (A04 Persistence):** Add `CarcRarcAssessmentRecord` model and Alembic migration `20261122_0022_a04_carc_rarc_assessment.py`.
7. **Fix ISSUE-06 (A05 Persistence):** Add `IdrEligibilityRecord` model and Alembic migration `20261122_0023_a05_eligibility_determination.py`.

### Phase 3: Frontend Connectivity (D1 Presentation Layer)
8. **Fix ISSUE-05 (A04 UI Panel):** Add a "Denial Intelligence & Rebuttals" card to `ClaimWorkspaceContent.tsx`.
9. **Fix ISSUE-08 (A05 UI Badge):** Replace hardcoded demo text in readiness view with a call to the A05 evaluation endpoint.
10. **Fix ISSUE-11 (A07 Real Claims):** Connect `BatchingWorkspaceView.tsx` to fetch registered claims from `GET /api/v1/provider-preidr/organizations/{org_id}/canonical-claims`.

### Phase 4: Shared Coordination with Developer 2 (D2)
11. **Fix ISSUE-09 & ISSUE-12 (Graph Phase 3 Topology & Frontend Workflow Trigger):** Coordinate with D2 to allow parallel execution of A05, A06, and A10, and mount the `POST /workflow/claims/{claim_id}/run` action in the portal.

---
*Report compiled and certified under Provider Pre-IDR Engineering Governance.*
