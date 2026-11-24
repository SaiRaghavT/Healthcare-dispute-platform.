# D1 PHASE 2: A04 AND A05 PERSISTENCE IMPLEMENTATION REPORT
**Developer 1 (D1) Scope: Agents A01 – A07**  
**Provider Pre-IDR Engine — CMS FY2026 Compliance**  
**Date:** November 22, 2026  
**Status:** **ACCEPTED AND VERIFIED (PHASE 2 COMPLETE)**

---

## 1. Executive Summary

As Senior Healthcare Software Architect, Regulatory Compliance Engineer, and QA Lead representing Developer 1 (D1), this report documents the design, implementation, and empirical verification of **Phase 2 Persistence Alignment for Agent A04 (CARC/RARC Intelligence) and Agent A05 (Federal IDR Eligibility Engine)**.

Following the acceptance of Phase 1 (Architectural Connectivity), Phase 2 resolves the persistence gaps identified in the architectural audit by establishing durable, tenant-isolated, deduplicated, and version-tracked PostgreSQL models and repositories for A04 and A05. All implementations strictly adhere to `PROJECT_RULES.md`, `AGENT_CONTRACTS.md`, and CMS FY2026 No Surprises Act regulations (45 CFR § 149).

### Core Accomplishments
1. **A04 CARC/RARC Persistence**: Implemented `CarcRarcAssessmentRecord` and `CarcRarcAssessmentRepository`, persisting adjustment/denial reason interpretations, downcoding detections, and synthesized clinical rebuttals to table `carc_rarc_assessments` with deterministic SHA256 input hashing and historical version tracking.
2. **A05 Federal IDR Eligibility Persistence**: Implemented `IdrEligibilityDeterminationRecord` and `IdrEligibilityRepository`, persisting statutory eligibility outcomes, statutory dispute resolution regimes (Federal NSA vs. Specified State Law vs. Excluded), evaluated facts, unresolved facts, administrative fees ($15 per party), and legal citations to table `idr_eligibility_determinations`.
3. **Linear, Reversible Alembic Migrations**: Authored separate, reversible migrations `20261122_0022_a04_carc_rarc_assessment.py` and `20261122_0023_a05_idr_eligibility_determination.py` advancing the migration head to `20261122_0023` without branching or collision.
4. **Isolated PostgreSQL Testing**: Migrations and repositories were verified against the isolated, disposable PostgreSQL Docker container (`127.0.0.1:55432/provider_preidr_a02_a03_test`). All 10 live database tests passed. The host application database (`healthcare_dispute_db` on port 5432) was shielded and remained 100% untouched.
5. **Regression Verification**: 42 A04/A05 tests passed (100%), and the full D1 regression suite passed with **229 passed, 1 skipped, 0 failed**.

---

## 2. Contract Requirements Alignment

### 2.1 A04 CARC/RARC Intelligence Contract Alignment
Per `AGENT_CONTRACTS.md` (lines 402–437), A04 requires:
- **Table Name**: `carc_rarc_assessments`
- **Identity & Tenant Scope**: `assessment_id` (UUID), `claim_id` (UUID), `provider_organization_id` (UUID).
- **Core Findings**: `is_downcoded` (boolean), `overall_denial_category` (str), `primary_disallowance_reason` (text).
- **Code Interpretations**: `carc_codes` (list[str]), `rarc_codes` (list[str]), `claim_level_codes` (JSONB list of `A04CodeInterpretation`), `line_level_codes` (JSONB dict of line-level items).
- **Clinical & Rebuttal Data**: `clinical_rebuttal` (text), `recommended_dispute_arguments` (JSONB list of strings).
- **Provenance & Governance**: `input_hash` (SHA256), `rule_or_model_version` (`CMS_X12_835_2026_V1`), `confidence` (Decimal), `llm_enhanced` (bool), `source_artifacts` (JSONB), `created_at` (timestamptz).
- **Invariants**: Deterministic code interpretation is authoritative; LLM explanations enhance narrative but cannot override code meanings; deduplication on identical inputs; complete historical preservation on changed codes or clinical evidence.

### 2.2 A05 Federal IDR Eligibility Contract Alignment
Per `AGENT_CONTRACTS.md` (lines 454–496), A05 requires:
- **Table Name**: `idr_eligibility_determinations`
- **Identity & Tenant Scope**: `determination_id` / `eligibility_id` (UUID), `claim_id` (UUID), `provider_organization_id` (UUID).
- **Outcome & Classification**: `is_eligible` (boolean), `status` (`ELIGIBLE`, `INELIGIBLE`, `UNRESOLVED`, `INSUFFICIENT_DATA`), `statutory_regime` (`FEDERAL_NSA`, `STATE_SPECIFIED_PROCESS`, `INELIGIBLE_EXCLUDED`), `service_type` (`EMERGENCY`, `NON_EMERGENCY_IN_FACILITY`, `AIR_AMBULANCE`, `OTHER`), `coverage_type` (`COMMERCIAL_SELF_INSURED`, `COMMERCIAL_FULLY_INSURED`, etc.).
- **Evidentiary Checklists**: `eligibility_rationale` (JSONB list of citations), `exclusion_reasons` (JSONB list of grounds), `missing_evidence_required` (JSONB list of missing items).
- **Fact Preservation**: `evaluated_facts` (JSONB snapshot of evaluated claim facts), `unresolved_facts` (JSONB list of unresolved items).
- **Fee Rules**: `federal_admin_fee` (Decimal: `$15.00` per party effective June 11, 2026 per CMS fee rules), `estimated_entity_fee_range` (JSONB).
- **Invariants**: Deterministic legal evaluation is authoritative (LLM never decides eligibility); missing mandatory facts fail closed into `INSUFFICIENT_DATA` / `UNRESOLVED`; historical determinations preserved when facts evolve.

---

## 3. Existing Persistence Assessment Prior to Phase 2

Prior to Phase 2, an inspection of the codebase revealed:
1. **A04 State**: The agent produced `A04Output` and evaluated codes via `code_catalog.py` and `llm_rebuttal.py`. However, no database model, migration, or repository existed. Results existed only transiently in memory or in the LangGraph state dict.
2. **A05 State**: The agent produced `A05Output` and evaluated 4 regulatory pillars via `statutory_rules.py`. However, determinations were not persisted to PostgreSQL, preventing audit replay and historical retrieval.
3. **Database Schema State**: Alembic migrations terminated at `20261121_0021_a07_batch_assessment.py`. No tables named `carc_rarc_assessments` or `idr_eligibility_determinations` existed.

---

## 4. Files Created and Modified

### 4.1 Created Files
| File Path | Description |
| :--- | :--- |
| `backend/app/modules/provider_preidr/models/carc_rarc_assessment.py` | SQLAlchemy model `CarcRarcAssessmentRecord` mapping to `carc_rarc_assessments`. |
| `backend/app/modules/provider_preidr/models/idr_eligibility_determination.py` | SQLAlchemy model `IdrEligibilityDeterminationRecord` mapping to `idr_eligibility_determinations`. |
| `backend/migrations/versions/20261122_0022_a04_carc_rarc_assessment.py` | Alembic migration for `carc_rarc_assessments`. |
| `backend/migrations/versions/20261122_0023_a05_idr_eligibility_determination.py` | Alembic migration for `idr_eligibility_determinations`. |
| `backend/app/modules/provider_preidr/agents/a04_carc_rarc_intelligence/assessment_repository.py` | Tenant-isolated repository for A04 assessments with input hashing, deduplication, and historical queries. |
| `backend/app/modules/provider_preidr/agents/a05_federal_idr_eligibility/eligibility_repository.py` | Tenant-isolated repository for A05 determinations with input hashing, deduplication, and historical queries. |
| `tests/unit/provider_preidr/test_a04_repository.py` | 5 unit tests verifying A04 repository hashing, deduplication, historical versioning, and tenant isolation. |
| `tests/unit/provider_preidr/test_a05_repository.py` | 5 unit tests verifying A05 repository hashing, deduplication, historical versioning, and tenant isolation. |
| `tests/integration/provider_preidr/test_a04_postgres_integration.py` | 5 live PostgreSQL integration tests for A04 against the disposable container. |
| `tests/integration/provider_preidr/test_a05_postgres_integration.py` | 5 live PostgreSQL integration tests for A05 against the disposable container. |

### 4.2 Modified Files
| File Path | Modifications |
| :--- | :--- |
| `backend/app/modules/provider_preidr/models/__init__.py` | Exported `CarcRarcAssessmentRecord` and `IdrEligibilityDeterminationRecord`. |
| `backend/app/modules/provider_preidr/agents/a04_carc_rarc_intelligence/schemas.py` | Added `assessment_id`, `provider_organization_id`, and `SavedCarcRarcAssessment`. |
| `backend/app/modules/provider_preidr/agents/a04_carc_rarc_intelligence/agent.py` | Injected repository, added `persist` flag, and added `get_assessment`, `get_latest_claim_assessment`, `list_claim_assessments`. |
| `backend/app/modules/provider_preidr/agents/a04_carc_rarc_intelligence/router.py` | Added endpoints: `POST /claims/{claim_id}` (persists), `GET /claims/{claim_id}/assessments` (history), `GET /claims/{claim_id}/latest`, `GET /assessments/{assessment_id}` with strict tenant isolation. |
| `backend/app/modules/provider_preidr/agents/a04_carc_rarc_intelligence/__init__.py` | Exported `CarcRarcAssessmentRepository`, `a04_repository`, and `SavedCarcRarcAssessment`. |
| `backend/app/modules/provider_preidr/agents/a05_federal_idr_eligibility/schemas.py` | Added `determination_id` (aliased to `eligibility_id`), `provider_organization_id`, `status`, `evaluated_facts`, `unresolved_facts`, and `SavedIdrEligibilityDetermination`. |
| `backend/app/modules/provider_preidr/agents/a05_federal_idr_eligibility/agent.py` | Injected repository, added `persist` flag, captured `evaluated_facts` and `unresolved_facts`, added retrieval methods. |
| `backend/app/modules/provider_preidr/agents/a05_federal_idr_eligibility/router.py` | Added endpoints: `POST /claims/{claim_id}` (persists), `GET /claims/{claim_id}/determinations` (history), `GET /claims/{claim_id}/latest`, `GET /determinations/{determination_id}` with strict tenant isolation. |
| `backend/app/modules/provider_preidr/agents/a05_federal_idr_eligibility/__init__.py` | Exported `IdrEligibilityRepository`, `a05_repository`, and `SavedIdrEligibilityDetermination`. |
| `backend/app/modules/provider_preidr/graph/nodes.py` | Populated `carc_rarc_assessment_id` and `idr_determination_id` in node output states while preserving all existing keys. |

---

## 5. SQLAlchemy Model Details

### 5.1 `CarcRarcAssessmentRecord` (`carc_rarc_assessments`)
```python
class CarcRarcAssessmentRecord(Base):
    __tablename__ = "carc_rarc_assessments"
    __table_args__ = (
        UniqueConstraint("provider_organization_id", "claim_id", "input_hash",
                         name="uq_a04_assessment_tenant_claim_input"),
        Index("ix_a04_assessment_tenant_claim", "provider_organization_id", "claim_id"),
        Index("ix_a04_assessment_tenant_created", "provider_organization_id", "created_at"),
        {"schema": "public"},
    )

    assessment_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    provider_organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    claim_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    claim_version: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    
    is_downcoded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    overall_denial_category: Mapped[str] = mapped_column(String(64), nullable=False)
    primary_disallowance_reason: Mapped[str] = mapped_column(Text, nullable=False)
    
    carc_codes: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    rarc_codes: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    claim_level_codes: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    line_level_codes: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    
    clinical_rebuttal: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_dispute_arguments: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    
    rule_or_model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    llm_enhanced: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, server_default=text("0.95"))
    source_artifacts: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    raw_input: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
```

### 5.2 `IdrEligibilityDeterminationRecord` (`idr_eligibility_determinations`)
```python
class IdrEligibilityDeterminationRecord(Base):
    __tablename__ = "idr_eligibility_determinations"
    __table_args__ = (
        UniqueConstraint("provider_organization_id", "claim_id", "input_hash",
                         name="uq_a05_determination_tenant_claim_input"),
        Index("ix_a05_determination_tenant_claim", "provider_organization_id", "claim_id"),
        Index("ix_a05_determination_tenant_created", "provider_organization_id", "created_at"),
        {"schema": "public"},
    )

    determination_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    provider_organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    claim_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    claim_version: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    
    is_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    statutory_regime: Mapped[str] = mapped_column(String(64), nullable=False)
    service_type: Mapped[str] = mapped_column(String(64), nullable=False)
    coverage_type: Mapped[str] = mapped_column(String(64), nullable=False)
    federal_admin_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=text("15.00"))
    state_specified_process_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    
    eligibility_rationale: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    exclusion_reasons: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    missing_evidence_required: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    
    evaluated_facts: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    unresolved_facts: Mapped[List[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    estimated_entity_fee_range: Mapped[Dict[str, str]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, server_default=text("1.00"))
    raw_input: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
```

---

## 6. Alembic Migration Details

The migration sequence was extended in a strictly linear, reversible progression:

```
20261121_0021 (A07 Batch Assessment)
       │
       ▼
20261122_0022 (A04 CARC/RARC Assessment)
  - Creates table: carc_rarc_assessments
  - Creates unique constraint: uq_a04_assessment_tenant_claim_input
  - Creates indexes: ix_a04_assessment_tenant_claim, ix_a04_assessment_tenant_created
  - Fully reversible in downgrade()
       │
       ▼
20261122_0023 (A05 IDR Eligibility Determination) [HEAD]
  - Creates table: idr_eligibility_determinations
  - Creates unique constraint: uq_a05_determination_tenant_claim_input
  - Creates indexes: ix_a05_determination_tenant_claim, ix_a05_determination_tenant_created
  - Fully reversible in downgrade()
```

---

## 7. PostgreSQL Database Verification

### 7.1 Environment Guard Verification
- **Application Database Protection**: `healthcare_dispute_db` on `localhost:5432` remained completely untouched. No DDL, no migrations, and no test sessions executed against it.
- **Disposable Container Identity**:
  - Container ID: `9d152741eb20` (`provider-preidr-a02-a03-test-pg-20261116172244-6ebe3716`)
  - Target URL: `postgresql+psycopg2://provider_preidr_a02_a03_test:***@127.0.0.1:55432/provider_preidr_a02_a03_test`
  - Current Head: `20261122_0023` (upgraded cleanly).

### 7.2 Live Database Integration Results
Executed via `pytest -v tests/integration/provider_preidr/test_a04_postgres_integration.py tests/integration/provider_preidr/test_a05_postgres_integration.py`:

| Test Name | Module | Purpose | Result |
| :--- | :--- | :--- | :---: |
| `test_01_a04_migration_schema_conformance` | A04 Postgres | Verifies table creation and column schemas for `carc_rarc_assessments` | **PASSED** |
| `test_02_live_save_and_retrieve_assessment` | A04 Postgres | Tests live insert and retrieval of downcoded CARC/RARC assessment | **PASSED** |
| `test_03_live_deduplication_on_identical_input` | A04 Postgres | Tests idempotency and duplicate prevention via `uq_a04_assessment_tenant_claim_input` | **PASSED** |
| `test_04_live_historical_versions_on_claim_evolution` | A04 Postgres | Verifies multiple distinct assessments persist across remittance updates | **PASSED** |
| `test_05_live_tenant_isolation_in_database` | A04 Postgres | Confirms Tenant B cannot view or access Tenant A's assessment rows | **PASSED** |
| `test_01_a05_migration_schema_conformance` | A05 Postgres | Verifies table creation and column schemas for `idr_eligibility_determinations` | **PASSED** |
| `test_02_live_save_and_retrieve_determination` | A05 Postgres | Tests live insert and retrieval of Federal NSA emergency determination | **PASSED** |
| `test_03_live_deduplication_on_identical_eligibility_facts` | A05 Postgres | Tests idempotency and duplicate prevention via `uq_a05_determination_tenant_claim_input` | **PASSED** |
| `test_04_live_historical_versions_on_claim_fact_updates` | A05 Postgres | Verifies historical determinations persist when facts change (waiver signed) | **PASSED** |
| `test_05_live_tenant_isolation_in_database` | A05 Postgres | Confirms Tenant B cannot view or access Tenant A's determination rows | **PASSED** |

*Total Live PostgreSQL Integration Tests:* **10 passed, 0 failed**.

---

## 8. Comprehensive Regression Results

All unit and integration suites covering Developer 1 (A01–A07) were executed:

| Test Suite | Scope | Count | Result |
| :--- | :--- | :---: | :---: |
| `test_claim_flow_orchestration.py` | End-to-end LangGraph Workflow (A01–A07) | 11 | **11 PASSED** |
| `test_a07_batching_intelligence.py` | A07 Batching, AI, & CMS FY2026 Deterministic Rules | 53 | **53 PASSED** |
| `test_a06_deadline_intelligence.py` | A06 Deadlines & Cooling-Off Periods | 45 | **45 PASSED** |
| `test_a03_underpayment_service.py` | A03 Underpayment Service & Benchmarks | 20 | **20 PASSED** |
| `test_a03_underpayment_orchestrator.py` | A03 Calculation Orchestrator | 16 | **16 PASSED** |
| `test_a03_persistence.py` | A03 Persistence & Advisory Locks | 20 | **20 PASSED** |
| `test_a04_carc_rarc_intelligence.py` | A04 Catalog, Rebuttal & FastAPI Endpoints | 9 | **9 PASSED** |
| `test_a05_federal_idr_eligibility.py` | A05 Statutory Scenarios & FastAPI Endpoints | 13 | **13 PASSED** |
| `test_a04_repository.py` | A04 Repository Unit Tests (Deduplication, History, Tenants) | 5 | **5 PASSED** |
| `test_a05_repository.py` | A05 Repository Unit Tests (Deduplication, History, Tenants) | 5 | **5 PASSED** |
| `test_a04_postgres_integration.py` | A04 Live Disposable PostgreSQL Integration | 5 | **5 PASSED** |
| `test_a05_postgres_integration.py` | A05 Live Disposable PostgreSQL Integration | 5 | **5 PASSED** |
| `test_a02_orchestrator.py` | A02 Analysis Orchestrator & Live DB Engine | 11 | **11 PASSED** |
| `test_a02_persistence.py` | A02 Persistence, Snapshots & Locking | 12 | **11 PASSED, 1 SKIPPED** |
| **TOTAL** | **Entire D1 Scope (A01–A07)** | **230** | **229 PASSED, 1 SKIPPED, 0 FAILED** |

---

## 9. Remaining Limitations and Phase 3 Handoff

1. **Frontend Display Alignment (Phase 3)**:
   - While backend persistence is now complete and active, the frontend UI (`apps/provider-portal`) needs to be wired to consume real persisted A04 assessments (`/carc-rarc/claims/{id}/latest`) and real A05 determinations (`/federal-idr/claims/{id}/latest`) in the Claim Workspace. This is the scheduled objective of **Phase 3**.
2. **Production Migration Deployment**:
   - In accordance with safety rules, migrations `0022` and `0023` have been verified in the disposable PostgreSQL cluster but have not been executed on production `healthcare_dispute_db` on `localhost:5432`. They are ready for deployment upon formal change approval.

---

## 10. Developer 2 (D2) Coordination Notes

1. **A10 Evidence Readiness & A13 BATNA / Strategy Integration**:
   - D2 agents A10, A13, and A15 can now query persisted A04 CARC/RARC analyses and A05 Federal IDR determinations by `claim_id` using the standard repository or REST endpoints.
   - For A04: `CarcRarcAssessmentRecord` provides structured `claim_level_codes`, `is_downcoded`, and `clinical_rebuttal`.
   - For A05: `IdrEligibilityDeterminationRecord` provides `is_eligible`, `statutory_regime`, `federal_admin_fee` (`15.00`), `missing_evidence_required`, and `evaluated_facts`.
2. **Contract Boundaries**:
   - D2 consumers should treat A04 and A05 persisted rows as immutable records of claim intelligence. D1 maintains sole ownership of A01–A07.

---

## 11. Final Phase 2 Acceptance Decision

**DECISION: APPROVED AND ACCEPTED FOR PHASE 2.**

The persistence implementations for A04 and A05 are complete, robust, verified against live PostgreSQL, and fully compliant with the documented agent contracts and CMS FY2026 regulations. D1 is ready to proceed to Phase 3 (Frontend Integration).
