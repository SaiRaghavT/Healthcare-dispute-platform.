# Provider Pre-IDR Engine — Implementation Plan & Roadmap

**Document Version:** 1.0.0  
**Status:** Working Delivery Baseline (D1 & D2 Shared Roadmap)  
**Governing Standards:** `PROJECT_RULES.md`, `AGENT_CONTRACTS.md`, `AGENTS.md`  
**Target Architecture:** 15-Agent Modular Monolith (FastAPI + PostgreSQL + LangGraph + React)  
**Ownership:** Developer 1 (D1: A01–A07), Developer 2 (D2: A08–A15), Shared Infrastructure (Coordinated)

---

## 1. Executive Summary & Delivery Objectives

The Provider Pre-IDR Engine is a provider-side analytical intelligence and dispute preparation platform designed to process out-of-network claims, evaluate remittance reductions, identify contractual and statutory underpayments, determine Federal IDR eligibility, calculate statutory deadlines, and prepare reviewable dispute packages under 45 CFR § 149 (No Surprises Act) and CMS 2024–2026 Operations Rules.

This document establishes a **dependency-driven, contract-first implementation roadmap** for Developer 1 (D1) and Developer 2 (D2). It bridges standalone agent development, database persistence, and LangGraph workflow orchestration into an auditable Minimum Viable Product (MVP).

---

## 2. Fixed Ownership & Team Boundaries

Per `PROJECT_RULES.md`, ownership is strictly partitioned to prevent logic duplication, architectural drift, and merge collisions:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       PROVIDER PRE-IDR ENGINE OWNERSHIP                     │
├──────────────────────────────────────┬──────────────────────────────────────┤
│ Developer 1 (D1)                     │ Developer 2 (D2)                     │
│ Core Claim & Regulatory Intelligence │ Document, Evidence & Strategy        │
├──────────────────────────────────────┼──────────────────────────────────────┤
│ • A01: Claim Intake & Validation     │ • A08: Document Intake               │
│ • A02: Claim Analysis                │ • A09: Document Intelligence         │
│ • A03: Underpayment Detection        │ • A10: Evidence Readiness            │
│ • A04: CARC/RARC Intelligence        │ • A11: Contract & Pricing Engine     │
│ • A05: Federal IDR Eligibility       │ • A12: Financial Analysis            │
│ • A06: Deadline Intelligence         │ • A13: BATNA & Negotiation Strategy  │
│ • A07: Batching Intelligence         │ • A14: Root Cause & Payer Intel      │
│                                      │ • A15: IDR Preparation Package       │
├──────────────────────────────────────┴──────────────────────────────────────┤
│ SHARED COORDINATION (Joint Sign-Off Required):                               │
│ • Common Execution Envelope (`AGENT_CONTRACTS.md`)                          │
│ • Shared PostgreSQL Schemas & Alembic Migration Sequencing                   │
│ • LangGraph State (`ProviderPreIdrState`) & Graph Edge Orchestration         │
│ • Authentication, Multi-Tenant Isolation & Application Assembly              │
│ • Provider CRM Handoff Contract (Pre-IDR ➔ CRM Boundary)                   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Critical Product Boundary Rule
**Provider Pre-IDR prepares intelligence and evidence; Provider CRM executes operations.**  
Pre-IDR agents must never send external communications to payers, issue formal Open Negotiation Notices, or submit dispute filings directly to CMS Federal IDR portals. All external actions belong exclusively to Provider CRM upon authorized human approval of Agent A15's certified package.

---

## 3. Verified Implementation Status Assessment (A01–A15)

*Assessment grounded strictly in verified repository artifacts, test executions, and current codebase structure (November 2026).*

| Agent ID | Agent Name | Owner | Current Status | Existing Codebase Evidence | Missing Functionality / Gaps | Next Action |
|:---|:---|:---:|:---:|:---|:---|:---|
| **A01** | Claim Intake & Validation | D1 | **IMPLEMENTED** | `a01_claim_intake/`, FHIR R4 validator, idempotency, revision tracking, 11 synthetic fixtures passing | LangGraph node (`node_a01_intake`) does not verify/reload persisted DB record; durable claim-to-document key needed for A08 | Wire DB verification in graph node; stabilize A08 correlation key |
| **A02** | Claim Analysis | D1 | **IMPLEMENTED** | `a02_claim_analysis/`, `ClaimAnalysisOrchestrator`, Decimal arithmetic, 3VL logic, immutable PostgreSQL snapshots | LangGraph node (`node_a02_claim_analysis`) returns dictionary stub rather than calling orchestrator service | Wire graph node to execute `ClaimAnalysisOrchestrator.analyze_claim` |
| **A03** | Underpayment Detection | D1 | **IMPLEMENTED** | `a03_underpayment_detection/`, `UnderpaymentService`, hash check, reference signal isolation | Graph node uses inline math instead of `UnderpaymentService`; verified benchmark handoff from A11 unlinked | Connect graph node to `UnderpaymentService`; enforce A11 verified contract check |
| **A04** | CARC/RARC Intelligence | D1 | **IN_PROGRESS** | `a04_carc_rarc_intelligence/`, catalog, downcoding logic, FastAPI router, Ollama rebuttal prompt | Code `N56` misclassified as downcoding (is invalid code); missing page-level citation links from A09 | Correct `N56` definition to billing mismatch; add CARC 150 as primary downcode; add citation refs |
| **A05** | Federal IDR Eligibility | D1 | **IN_PROGRESS** | `a05_federal_idr_eligibility/`, deterministic decision tree, $15 fee, POS/ER rules | Graph node assumes missing facts (assumes ER POS 23, self-insured); lacks statutory fee effective date gating (June 11, 2026) | Remove silent fact assumptions (`fail-closed`); add fee effective date logic |
| **A06** | Deadline Intelligence | D1 | **IN_PROGRESS** | `a06_deadline_intelligence/`, statutory calendar, 11 holidays, single 90-day vs batched 30-day cooling off, 12/12 unit tests passing | Router and graph default missing remittance date to `date.today()`; batched cooling-off lacks prior dispute open negotiation date check | Require explicit remittance date (error if missing); gate batched cooling-off on negotiation start |
| **A07** | Batching Intelligence | D1 | **NOT_STARTED** | Empty directory `a07_batching_intelligence/__init__.py` | Complete batching engine, 45 CFR § 149.510(c)(3) rules, CPT family grouping, line limits ($\le 25$), router, tests | Implement domain service, Pydantic schemas, router, and batching tests |
| **A08** | Document Intake | D2 | **IMPLEMENTED** | `document_intake/`, magic byte MIME validation, SHA-256 deduplication, disk storage URI | Durable claim-to-document foreign key association needs strict enforcement | Validate canonical claim existence before persisting document association |
| **A09** | Document Intelligence | D2 | **IMPLEMENTED** | `document_intelligence/`, OCR preview, entity extraction, chunking, Qdrant vector mirroring | Confidence routing threshold uncalibrated; extracted citations lack direct linkage to A04 | Establish minimum extraction confidence gates and format citations for A04/A10 |
| **A10** | Evidence Readiness | D2 | **IMPLEMENTED** | `evidence_readiness/`, statutory checklist, stage audits, findings generation | Checklists need synchronization with A15 manifest requirements | Align evidence checklist schemas with A15 package requirements |
| **A11** | Contract & Pricing Engine | D2 | **IN_PROGRESS** | `contract_pricing/`, candidate pricing term extraction (`requires_human_review=True`), router | Human verification workflow missing; verified benchmark database table and A03 handoff unbuilt | Build verified benchmark table, approval API, and verified handoff contract to A03 |
| **A12** | Financial Analysis | D2 | **NOT_STARTED** | No files or schemas exist | Financial consolidation service, multi-claim net exposure math, recovery scenario modeling | Build Pydantic schemas, domain service, and calculation unit tests |
| **A13** | BATNA & Negotiation Strategy | D2 | **NOT_STARTED** | No files or schemas exist | Deterministic reservation price math, BATNA win probabilities, access-controlled floor rates, narrative generator | Implement pricing floor math, RBAC security, and draft negotiation letter generator |
| **A14** | Root Cause & Payer Intel | D2 | **NOT_STARTED** | No files or schemas exist | Payer denial aggregation, longitudinal cohort analysis, statistical correlation vs causation engine | Build historical remittance analytics service, schemas, and pattern tests |
| **A15** | IDR Preparation Package | D2 | **NOT_STARTED** | No files or schemas exist | Package manifest generator, exhibit bundler, human certification workflow, CRM export format | Build package compiler, exhibit bundler, manifest schema, and human sign-off gate |

---

## 4. Engineering & Development Principles

To ensure delivery integrity across two autonomous developers, all work must adhere to five non-negotiable principles:

* **Principle A: Build and Verify Agents Independently First:** Every agent must achieve 100% test passing in isolation (schemas, business logic, persistence, API, and unit tests) before being hooked into the LangGraph workflow.
* **Principle B: Contract-Driven Integration:** Field names, data types, provenance hashes, and error behaviors must strictly adhere to `AGENT_CONTRACTS.md`. Unilateral contract modifications are forbidden.
* **Principle C: No Premature Orchestration:** LangGraph nodes must wrap verified agent services. Never build workflow orchestration around mock stubs or incomplete domain services.
* **Principle D: Worktree and Git Preservation:** 
  - Never push directly to `main`.
  - Work on designated feature branches (`feature/d1-...`, `feature/d2-...`).
  - Never use destructive Git commands (`git reset --hard`, `git clean -fd`, `git checkout .`). Always preserve existing uncommitted and unrelated changes.
* **Principle E: Database Configuration & Migration Safety:**
  - Verify the active connection string and database target before running migrations.
  - Never run migrations against production or local development databases without backup and schema inspection.
  - Maintain strictly sequential Alembic migration revisions (`YYYYMMDD_XXXX`).

---

## 5. Cross-Agent Dependency Matrix

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       DATA DEPENDENCY & INVOCATION FLOW                     │
└─────────────────────────────────────────────────────────────────────────────┘

 Phase 1: Intake       A01 (Claim) ─────────────────────────┐
                       A08 (Docs) ────► A09 (OCR/Extract)   │
                                                            │
 Phase 2: Financial    Remittance ────► A02 (Analysis) ◄────┘
                                              │
                       A11 (Contracts) ───────┼─────────────► A04 (CARC/RARC)
                             │ Verified Rate  ▼
                             └────────► A03 (Underpayment)
                                              │
 Phase 3: Regulatory   A01 Facts ─────► A05 (Eligibility)
                       Trigger Dates ─► A06 (Deadlines)
                       A08/A09 Docs ──► A10 (Readiness)
                                              │
 Phase 4: Strategy     A05 + A06 ─────► A07 (Batching)
                       A02 + A03+A11 ─► A12 (Consolidated Financials)
                       A04 + Adjud ───► A14 (Payer Intelligence)
                       A10+A12+A14 ───► A13 (BATNA / Strategy)
                                              │
 Phase 5: IDR Prep     Approved Outputs A01–A14 ───────────► A15 (IDR Package)
                                                                   │
                                                            [Human Sign-Off]
                                                                   │
 CRM Boundary                                              Provider CRM Gateway
```

### Detailed Dependency Table

| Consumer Agent | Producer Agent(s) | Required Input Payload | Dependency Type | Concurrency Mode | Invocation Policy | Responsible Owner |
|:---|:---|:---|:---:|:---:|:---:|:---:|
| **A08** (Doc Intake) | External / A01 | `organization_id`, `claim_id` | Conditional | Concurrent with A01 | Automatic on upload | D2 |
| **A09** (Doc Intel) | A08 | `document_id`, `storage_uri` | Mandatory | Sequential post-A08 | Automatic post-intake | D2 |
| **A02** (Claim Analysis) | A01 + Remittance | `claim_id`, `remittance_id` | Mandatory | Sequential post-remittance | **Explicit Invocation Only** | D1 |
| **A11** (Contract Pricing) | A08 + A09 | `contract_document_id`, CPT codes | Conditional | Concurrent with Phase 2 | Manual / Candidate Extract | D2 |
| **A03** (Underpayment) | A02 + A11 | Frozen A02 snapshot hash + Verified A11 rate | Mandatory | Sequential post-A02/A11 | **Explicit Invocation Only** | D1 |
| **A04** (CARC/RARC) | A02 + A09 | Adjudication codes + Extracted clinical summary | Mandatory | Autonomous post-A02 | Autonomous in workflow | D1 |
| **A05** (Eligibility) | A01 + Policy Facts | Plan coverage type, network status, POS | Mandatory | Autonomous | Autonomous in workflow | D1 |
| **A06** (Deadlines) | Remittance + A05 | Verified remittance date, jurisdiction | Mandatory | Autonomous | Autonomous in workflow | D1 |
| **A10** (Readiness) | A08 + A09 | Persisted document records & extracted entities | Mandatory | Autonomous | Autonomous in workflow | D2 |
| **A07** (Batching) | A01 + A05 + A06 | Eligible claims, same NPI/payer/CPT, active deadlines | Mandatory | Batch Orchestrated | Explicit Batch Trigger | D1 |
| **A12** (Financial Consolidation) | A02 + A03 + A11 | Frozen claim analyses, underpayment findings | Mandatory | Sequential post-A03 | Autonomous in workflow | D2 |
| **A14** (Payer Intel) | A02 + A04 + Remittance DB | Historical remittance cohorts, CARC distributions | Conditional | Asynchronous Analytics | Batch / Analytics Trigger | D2 |
| **A13** (BATNA / Strategy) | A03 + A10 + A12 + A14 | Net underpayment, readiness score, payer profile | Mandatory | Sequential post-A12 | Explicit Strategy Trigger | D2 |
| **A15** (IDR Prep Package) | Approved A01–A14 | Verified snapshot hashes of all upstream outputs | Mandatory | Final Pipeline Gate | **Explicit Human Gate** | D2 |

---

## 6. Implementation Phases & Roadmap

```
Week:   1   2   3   4   5   6   7   8   9  10  11  12  13  14  15  16
       ├───────┼───────┼───────┼───────┼───────┼───────┼───────┼───────┤
D1:    [ Phase 1: A04-A07 Fix/Build ]   [ Phase 5: Graph Engine ] [P7]
D2:    [ Phase 1: A08-A10 ] [ P2: A11 ] [ P3: A12/A14 ] [ P4: A13/A15 ]   [P7]
Shared:[ P0: Contracts ]                [ P5: Graph Edge Hooks ] [P6: API/UI]
```

### Phase 0: Architecture & Contract Formalization (Week 1)
* **Goal:** Establish immutable interface definitions and shared infrastructure governance.
* **D1 Deliverable:** Sign off on `AGENT_CONTRACTS.md` envelopes for A01–A07.
* **D2 Deliverable:** Sign off on `AGENT_CONTRACTS.md` envelopes for A08–A15.
* **Shared Milestones:**
  - Approve `CommonExecutionEnvelope` schema and snapshot hashing algorithm.
  - Lock Alembic migration revision protocol to prevent schema collisions.
  - Establish multi-tenant test database harness.

### Phase 1: Core Agent Stabilization & Completion (Weeks 2–4)
* **Goal:** Bring all foundational agents (A01–A10) to 100% verified status.
* **D1 Tasks:**
  - **A04 Remediation:** Update `code_catalog.py`: reclassify RARC `N56` as billing code mismatch; implement CARC 150 as primary downcode indicator; format clinical citation inputs.
  - **A05 Remediation:** Remove fact assumption fallbacks in `node_a05_federal_idr_eligibility` (`fail-closed` on missing facts); gate $15 admin fee on dispute filing date $\ge$ June 11, 2026.
  - **A06 Remediation:** Remove `date.today()` fallback for missing remittance dates; enforce strict error halting; implement prior dispute negotiation start date gating for batched cooling-off rules.
  - **A07 Implementation:** Implement Agent A07 (Batching Intelligence) from scratch: schemas, batching rules (45 CFR § 149.510(c)(3)), CPT family grouping, line limits ($\le 25$), router, unit tests.
* **D2 Tasks:**
  - **A08 Stabilization:** Enforce strict canonical claim verification before document persistence; stabilize SHA-256 deduplication.
  - **A09 Enhancement:** Add extraction confidence thresholds; format citation output objects (`page_number`, `bounding_box`) for downstream A04/A10 use.
  - **A10 Alignment:** Synchronize checklist categories with A15 manifest standards.
* **Exit Criteria:** A01–A10 unit and integration test suites passing at 100%.

### Phase 2: Contract & Pricing Intelligence (Weeks 5–6)
* **Goal:** Operationalize contractual benchmark verification for underpayment proof.
* **D2 Tasks (A11):**
  - Implement `verified_pricing_benchmarks` PostgreSQL table.
  - Build Human-in-the-Loop review API allowing contract analysts to promote `PricingTermCandidate` $\rightarrow$ `VerifiedBenchmark`.
  - Implement benchmark provenance schema (contract ID, section, page, effective dates, reviewer UUID).
* **D1 Coordination (A03):**
  - Wire A03 to require a verified benchmark reference from A11; reject unverified candidates with `INSUFFICIENT_DATA`.
* **Exit Criteria:** A03 successfully verifies and processes verified A11 benchmarks while rejecting unapproved candidates.

### Phase 3: Financial Consolidation & Payer Intelligence (Weeks 7–9)
* **Goal:** Implement multi-claim exposure modeling and longitudinal payer behavior tracking.
* **D2 Tasks:**
  - **A12 Implementation:** Build Financial Analysis service: aggregate claim-level and service-line balances from A02 snapshots; calculate net exposure after fees; model recovery scenarios; zero-float Decimal enforcement.
  - **A14 Implementation:** Build Root Cause & Payer Intelligence: aggregate remittance cohorts by payer; calculate denial frequency by CARC/RARC; output structured statistical profiles.
* **Exit Criteria:** A12 exposure tests passing without double-counting; A14 successfully isolates systemic denial patterns.

### Phase 4: Strategy Synthesis & Package Certification (Weeks 10–12)
* **Goal:** Synthesize negotiation limits and build certified IDR filing packages.
* **D2 Tasks:**
  - **A13 Implementation:** Build BATNA service: calculate deterministic reservation floor; apply RBAC masking to sensitive minimum limits; generate Ollama negotiation letters.
  - **A15 Implementation:** Build IDR Preparation Engine: compile dispute manifest; bundle exhibits into indexed PDF/ZIP artifacts; enforce mandatory human certification sign-off.
* **Shared Tasks:**
  - Validate Provider CRM export boundary: ensure A15 emits clean handoff packages and strictly isolates external execution.
* **Exit Criteria:** A15 produces audit-ready certified package with verified cryptographic checksums.

### Phase 5: LangGraph Workflow Orchestration (Weeks 13–14)
* **Goal:** Assemble the complete 15-agent dependency graph with robust state validation.
* **Shared Work (D1 Lead / D2 Support):**
  - Refactor `backend/app/modules/provider_preidr/graph/`:
    * Replace stubbed nodes (`node_a02_claim_analysis`, `node_a03_underpayment_detection`) with real service invocations.
    * Implement conditional routing edges based on A05 eligibility and remittance availability.
    * Enforce explicit invocation gates for A02, A03, and A15.
    * Implement state checkpointing and partial-failure resumption.
* **Exit Criteria:** End-to-end LangGraph execution tests pass for single, batched, and state-law routed claims.

### Phase 6: API Gateway & UI Integration (Week 15)
* **Goal:** Connect FastAPI endpoints to the React portal and verify human review flows.
* **Shared Work:**
  - Verify OpenAPI schemas for all 15 agents.
  - Mount human review interfaces for A11 (Benchmark Verification) and A15 (Package Certification).
  - Verify tenant isolation and RBAC across all portal endpoints.
  - Remove demo/mock data from frontend tables.
* **Exit Criteria:** Provider portal seamlessly executes analysis, displays verified findings, and supports package sign-off.

### Phase 7: End-to-End Validation & MVP Release (Week 16)
* **Goal:** Production readiness verification and release candidate sign-off.
* **Shared Work:**
  - Run comprehensive synthetic test matrix (50+ multi-specialty claim scenarios: emergency, non-emergency, downcoded, batched).
  - Perform security audit: multi-tenant leakage testing, SQL injection checks, role permission tests.
  - Freeze release version `v1.0.0-MVP`.

---

## 7. D1 and D2 Work Breakdown Structure (WBS)

### Developer 1 Detailed Task Breakdown (Core Claim & Regulatory)

| Task ID | Task Description | Dependencies | Deliverable Artifacts | Acceptance Criteria | Test Requirements | Status |
|:---|:---|:---:|:---|:---|:---|:---:|
| **D1-01** | Update A04 Code Catalog & Downcoding Rules | None | `a04_carc_rarc_intelligence/code_catalog.py` | `N56` defined as billing mismatch; CARC 150 added as downcode; citations structured | Unit tests verifying `N56` is NOT downcode, CARC 150 IS downcode | **READY** |
| **D1-02** | Remediate A05 Eligibility Fact Fallbacks | None | `a05_federal_idr_eligibility/agent.py`, `nodes.py` | Missing facts return `INSUFFICIENT_DATA`; $15 fee gated $\ge$ June 11, 2026 | Unit tests for missing POS/coverage; fee date verification tests | **READY** |
| **D1-03** | Remediate A06 Remittance Default & Batch Dates | None | `a06_deadline_intelligence/agent.py`, `router.py` | Missing remittance halts with error; batched cooling-off checks prior negotiation start | Unit tests verifying error on missing remittance date; batched cooling-off tests | **READY** |
| **D1-04** | Implement Agent A07: Batching Schemas & Rules | A05, A06 | `a07_batching_intelligence/schemas.py`, `rules.py` | Models 45 CFR § 149.510(c)(3) criteria: same NPI, same payer, same CPT family, $\le 25$ lines | Schema validation tests; batch grouping logic tests | **READY** |
| **D1-05** | Implement Agent A07: Domain Service & API Router | D1-04 | `a07_batching_intelligence/agent.py`, `router.py` | Standalone batching engine; FastAPI endpoint `POST /batching/evaluate` | Router integration tests; multi-claim batching scenario tests | **BLOCKED** by D1-04 |
| **D1-06** | Wire A02 & A03 Real Services into LangGraph Nodes | A02, A03 | `backend/app/modules/provider_preidr/graph/nodes.py` | Nodes execute `ClaimAnalysisOrchestrator` and `UnderpaymentService` with DB persistence | Integration tests verifying DB record creation from workflow | **READY** |
| **D1-07** | Implement Common Envelope in D1 Services | DR-01 | A01–A07 Service classes | All D1 outputs wrap in `CommonExecutionEnvelope` with SHA-256 snapshot hashes | Provenance verification tests across A01 $\rightarrow$ A02 $\rightarrow$ A03 | **BLOCKED** by DR-01 |

---

### Developer 2 Detailed Task Breakdown (Document, Financial & Strategy)

| Task ID | Task Description | Dependencies | Deliverable Artifacts | Acceptance Criteria | Test Requirements | Status |
|:---|:---|:---:|:---|:---|:---|:---:|
| **D2-01** | Stabilize A08 & A09 Entity Citation Formats | None | `document_intake/agent.py`, `document_intelligence/agent.py` | Bounding box, page number, and document ID emitted on all extracted entities | Extraction unit tests asserting page number and confidence bounds | **READY** |
| **D2-02** | Align A10 Checklists with IDR Submission Rules | A08, A09 | `evidence_readiness/checklist.py` | Checklists cover Initiation, Entity Selection, and Offer stages completely | Checklist evaluation unit tests across all stages | **READY** |
| **D2-03** | Implement A11 Verified Benchmark DB & Approval API | None | `contract_pricing/models.py`, `router.py` | PostgreSQL table `verified_pricing_benchmarks`; API `POST /benchmarks/verify` | Persistence tests; authorization check for verifier role | **READY** |
| **D2-04** | Implement Agent A12: Financial Consolidation | A02, A03 | `agents/a12_financial_analysis/` | Net exposure calculation; recovery scenario modeling; zero-float Decimal math | Math precision tests; multi-line aggregation tests | **READY** |
| **D2-05** | Implement Agent A14: Root Cause & Payer Intelligence | A04, Remittance | `agents/a14_payer_intelligence/` | Cohort denial frequency; systemic downcoding detection; correlation/causation separation | Payer pattern statistical tests | **READY** |
| **D2-06** | Implement Agent A13: BATNA & Negotiation Strategy | A12, A14 | `agents/a13_negotiation_strategy/` | Deterministic reservation price floor; RBAC protection on walk-away amounts; Ollama letter drafting | Floor calculation tests; access control security tests | **BLOCKED** by D2-04 |
| **D2-07** | Implement Agent A15: IDR Preparation Package Engine | A01–A14 | `agents/a15_idr_preparation/` | Complete manifest compiler; exhibit bundler; mandatory human certification workflow | Manifest integrity tests; checksum verification tests | **BLOCKED** by D2-06 |
| **D2-08** | Implement Common Envelope in D2 Services | DR-01 | A08–A15 Service classes | All D2 outputs wrap in `CommonExecutionEnvelope` with SHA-256 snapshot hashes | Lineage tests linking A08 $\rightarrow$ A09 $\rightarrow$ A10 $\rightarrow$ A15 | **BLOCKED** by DR-01 |

---

## 8. Testing Standards & Definition of Done (DoD)

### 8.1 Common Definition of Done
An agent is officially **VERIFIED** only when:
1. **Contract Compliance:** Strict adherence to `AGENT_CONTRACTS.md` schemas with zero forbidden field defaults.
2. **Deterministic Arithmetic:** All monetary fields use `Decimal` with verified precision; IEEE float is absent.
3. **Fail-Closed Validation:** Missing legal facts yield `INSUFFICIENT_DATA` or validation errors; silent defaults are eliminated.
4. **Data Persistence:** Outputs are persisted to PostgreSQL with unique versioning and cryptographic snapshot hashes.
5. **Unit Test Coverage:** Minimum 90% branch coverage on domain rules and edge cases.
6. **Integration Verification:** FastAPI endpoints pass HTTP status and payload schema tests with live test database.
7. **Multi-Tenant Security:** Organization ID scoping verified; unauthorized cross-tenant access rejected.
8. **Documentation:** Limitations, citations, and statutory rules documented in module README.

### 8.2 Tiered Completion Gates
* **Gate 1 (Agent Complete):** Business logic, schemas, and standalone unit tests pass.
* **Gate 2 (API Complete):** FastAPI route mounted, OpenAPI compliant, authenticated integration tests pass.
* **Gate 3 (Graph Complete):** LangGraph node invokes real service, validates state transitions, handles errors gracefully.
* **Gate 4 (MVP Complete):** End-to-end execution of synthetic 50-claim test suite without human intervention except at approved gates (A11 benchmark review, A15 package certification).

---

## 9. Risk Register & Mitigation Strategy

| Risk ID | Risk Description | Impact | Likelihood | Mitigation Strategy | Owner | Status |
|:---:|:---|:---:|:---:|:---|:---:|:---:|
| **R-01** | **A11 Unverified Text Misused as Proof** | HIGH | MEDIUM | Strictly require `is_verified=True` and `verified_by` UUID on benchmark records before A03 consumes rate. | D2 / D1 | **CONTROLLED** (Schema Rule) |
| **R-02** | **Alembic Migration Collision** | HIGH | MEDIUM | Enforce timestamp-based version prefixes (`YYYYMMDD_XXXX`) and require mutual Git pull/rebase before migration merge. | Shared | **ACTIVE** |
| **R-03** | **Silent Fact Invalidation in Graph** | HIGH | HIGH | Eliminate all `or DefaultValue` fallbacks in `nodes.py`; validate state keys against strict Pydantic models. | D1 | **IN MITIGATION** |
| **R-04** | **LLM Hallucination in Statutory Matters** | CRITICAL | LOW | Restrict local Ollama (`llama3.2:latest`) exclusively to narrative drafting; statutory dates and financials generated strictly by deterministic Python code. | D1 / D2 | **CONTROLLED** (Architecture Rule) |
| **R-05** | **PostgreSQL Connection Exhaustion** | MEDIUM | LOW | Utilize SQLAlchemy async engine with explicit connection pooling and context-managed sessions. | Shared | **MONITORED** |
| **R-06** | **Boundary Breach into Provider CRM** | CRITICAL | LOW | Hard-code A15 as a preparation engine with zero HTTP client access to external CMS or portal endpoints. | D2 | **CONTROLLED** (Boundary Rule) |

---

## 10. Decision Register (Architectural Governance)

| Decision ID | Architectural Topic | Status | Decision Required | Approvers | Impact If Unresolved |
|:---:|:---|:---:|:---|:---:|:---|
| **DR-01** | Common Execution Envelope Adoption | **PROPOSED** | Standardize all 15 agents on `CommonExecutionEnvelope` with SHA-256 snapshot hashing. | Joint D1 & D2 | Inconsistent provenance tracking across D1/D2 boundaries |
| **DR-02** | A11 $\rightarrow$ A03 Benchmark Handoff Format | **PROPOSED** | Require explicit DB table `verified_pricing_benchmarks` with human verifier UUID before A03 processes rate. | Joint D1 & D2 | Risk of unverified OCR text creating false underpayment claims |
| **DR-03** | Shared Migration Numbering Protocol | **PROPOSED** | Mandate serial numbering format `YYYYMMDD_XXXX` for all new Alembic revisions. | Joint D1 & D2 | Schema drift and merge conflicts in shared database |
| **DR-04** | A07 Batching Service Family Definition | **PROPOSED** | Scope initial batching families strictly to 3-digit CPT code categories under AMA guidelines. | D1 Lead | Ambiguity in grouping non-identical CPT codes |
| **DR-05** | Provider CRM Handoff Bundle Format | **PROPOSED** | Define certified A15 package as a structured JSON manifest plus encrypted ZIP of indexed PDF exhibits. | Joint D1 & D2 / CRM Lead | Incompatibility between Pre-IDR output and CRM ingestion |
| **DR-06** | Workflow Resumption & Staleness Policy | **PROPOSED** | Mark downstream results with `STALE_UPSTREAM_MODIFIED` when claims are updated, requiring human confirmation to re-run. | Joint D1 & D2 | Accidental overwrite of manual human review notes |

---
*End of Plan. Authorized for Provider Pre-IDR Engineering Delivery.*
