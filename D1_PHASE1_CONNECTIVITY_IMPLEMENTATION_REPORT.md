# Developer 1 — Phase 1 Architectural Connectivity Implementation Report

**Author**: Developer 1 (D1) — Pre-IDR Claim Lifecycle & Eligibility Architecture  
**Scope**: A01–A07 Agents (LangGraph Topology, Service Orchestration, Explicit Invocations, and Compliance Bindings)  
**Date**: November 21, 2026  
**Status**: COMPLETE & VERIFIED  

---

## 1. Executive Summary

In accordance with `PROJECT_RULES.md` and the findings of the **D1 Architectural Connectivity Audit**, Developer 1 has executed **Phase 1: Backend and LangGraph Connectivity Corrections**.

This phase specifically remedies the architectural disconnections in the upstream agent flow (A01–A07) without modifying downstream D2 modules (A08–A15), without altering shared database migrations prematurely, and without disturbing existing uncommitted work.

### Resolved Issues
1. **ISSUE-01 (A02 Orchestration)**: Connected `node_a02_claim_analysis` in `nodes.py` to the real `canonical_analysis_service.analyze_registered_claim` orchestrator, wiring database session handling, snapshot hash preservation, and remittance error isolation.
2. **ISSUE-02 (A03 Explicit Invocation)**: Made Agent A03 explicitly invoked via `run_underpayment_detection: bool` in `ProviderPreIdrState` and `route_after_a02` in `workflow.py`. A03 is never executed automatically merely because contractual benchmarks exist.
3. **ISSUE-03 (A03 Real Service & Persistence Integration)**: Connected `node_a03_underpayment_detection` to `UnderpaymentService`, `DatabaseContractualBenchmarkRepository`, and `persist_underpayment_assessment`, while preserving deterministic Decimal calculation and treating non-contractual signals (CMS PUF / peer averages) strictly as reference signals.
4. **ISSUE-07 (Claim-Level A05 Eligibility Pre-filtering)**: Integrated A05 Federal IDR Eligibility into A07 candidate evaluation. Ineligible (`is_idr_eligible is False`) and unassessed claims are partitioned individually into `incompatible_claims` with explicit statutory citations (`45 CFR § 149.510(c)(3)`) without rejecting valid claims in the batch. Missing eligibility is never treated as confirmed eligibility.
5. **ISSUE-10 (A06/A07 Timing & Milestone Integration)**: Rewired `node_a07_batching_intelligence` to consume A06's timing assessment (`a06_assessment_id`, `cooling_off_assessment`, and open negotiation milestone trigger/due dates). Eliminated synthetic date fabrication (payment receipt date is no longer aliased as open negotiation start date) and removed improper gating on `is_deadline_expired == False`.

---

## 2. Issue-by-Issue Implementation Details

### ISSUE-01: Connect A02 to `canonical_analysis_service`
- **Location**: `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a02_claim_analysis`), `state.py`, `api/workflow.py`
- **Changes**:
  - Replaced the stub in `node_a02_claim_analysis` with `canonical_analysis_service.analyze_registered_claim(db, canonical_claim_id, provider_id)`.
  - Added optional `db_session` to `ProviderPreIdrState` and passed `db` from FastAPI dependency injection in `api/workflow.py`.
  - Implemented idempotent snapshot preservation: if `analysis_id` and `snapshot_hash` already exist in state, the node preserves them without re-executing analysis.
  - Handled `RemittanceRequired` exceptions cleanly, returning `halt_reason="REMITTANCE_REQUIRED_FOR_A02"`.

### ISSUE-02: Make A03 Explicitly Invoked
- **Location**: `backend/app/modules/provider_preidr/graph/workflow.py` (`route_after_a02`), `graph/state.py`, `nodes.py` (`node_a03_underpayment_detection`)
- **Changes**:
  - Updated `route_after_a02(state: ProviderPreIdrState)`:
    ```python
    def route_after_a02(state: ProviderPreIdrState) -> str:
        """A03 is an explicitly invoked specialist agent. Only route to A03 when run_underpayment_detection is True."""
        if state.get("run_underpayment_detection", False):
            return "a03_underpayment_detection"
        return "a04_carc_rarc"
    ```
  - Added `run_underpayment_detection: Optional[bool] = False` to `ProviderPreIdrState` and query parameter in `POST /workflow/claims/{claim_id}/run`.
  - In `node_a03_underpayment_detection`, if `run_underpayment_detection` is False, the node returns `underpayment_status="SKIPPED"` immediately.

### ISSUE-03: Connect A03 to `UnderpaymentService` & Persistence
- **Location**: `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a03_underpayment_detection`)
- **Changes**:
  - Connected `node_a03_underpayment_detection` to `UnderpaymentService`, `DatabaseContractualBenchmarkRepository`, and `persist_underpayment_assessment`.
  - When `db` is available, evaluates assessment against `CanonicalClaimAnalysis` or `ClaimAnalysis` and commits `UnderpaymentAssessment` and line-item records atomically with advisory locking.
  - Maintains strict fallback to in-memory deterministic Decimal calculation for headless unit tests.
  - Enforced that CMS PUF and peer averages are strictly reference signals and never promoted to proof of underpayment.

### ISSUE-07: Verify A05 Eligibility Before A07 Batching
- **Location**: `backend/app/modules/provider_preidr/agents/a07_batching_intelligence/schemas.py`, `service.py`, `nodes.py`
- **Changes**:
  - Added `is_idr_eligible: Optional[bool] = None`, `statutory_regime: Optional[str] = None`, and `ineligibility_reason: Optional[str] = None` to `BatchCandidateClaim`.
  - In `BatchingIntelligenceService.generate_and_validate_batches`:
    - Claims with `is_idr_eligible is False` are partitioned into `incompatible_claims` with explicit statutory citations (`45 CFR § 149.510` / `CAA § 102`) and reason annotations (e.g. state law bifurcation).
    - Claims with `is_idr_eligible is None` are excluded with citation `45 CFR § 149.510(a)` as unassessed.
    - Eligible claims in the same batch continue to be grouped and validated without rejecting the entire submission.

### ISSUE-10: Correct A06/A07 Timing Integration
- **Location**: `backend/app/modules/provider_preidr/graph/nodes.py` (`node_a07_batching_intelligence`)
- **Changes**:
  - Removed incorrect aliasing of `verified_payment_receipt_date` as `open_negotiation_start_date`.
  - Extracted open negotiation milestone trigger date (`trigger_date`) and deadline (`due_date`) directly from A06's `deadline_analysis.milestones`.
  - Extracted cooling-off assessment directly from A06's `cooling_off_assessment` (`is_cooling_off_active`, `cooling_start`, `cooling_end`, `cooling_basis`, `cooling_rule`).
  - Removed gating on `is_deadline_expired == False` (expiration of the 30-business-day negotiation period is the prerequisite for Federal IDR initiation).
  - Unassessed timing is marked `UNRESOLVED` without fabricating dates.

---

## 3. Test Verification Results

All tests were executed against clean Python 3.13 environments with zero cache pollution (`-p no:cacheprovider`).

### Orchestration & Connectivity Test Suite
`tests/unit/provider_preidr/test_claim_flow_orchestration.py`
```text
tests\unit\provider_preidr\test_claim_flow_orchestration.py ...........  [100%]
11 passed in 97.54s
```
- `test_workflow_compilation_and_structure`: PASSED
- `test_workflow_halts_when_claim_unregistered`: PASSED
- `test_workflow_executes_full_spine_to_underpayment`: PASSED (A01 -> A08 -> A09 -> Bridge -> A02 -> A03 -> A04 -> A05 -> A06 -> A10)
- `test_workflow_route_claim_execution`: PASSED
- `test_a01_promotes_statutory_routing_fields`: PASSED
- `test_a03_treats_cms_puf_strictly_as_reference_signal`: PASSED
- `test_a04_receives_clinical_narrative_from_a09`: PASSED
- `test_deadline_workflow_requires_opt_in`: PASSED
- `test_a03_workflow_requires_explicit_opt_in`: PASSED (ISSUE-02 verified)
- `test_a07_partitions_ineligible_claims_with_statutory_citation`: PASSED (ISSUE-07 verified)
- `test_a07_node_consumes_a06_timing_and_cooling_off`: PASSED (ISSUE-10 verified)

### A07 Batching Intelligence Test Suite
`tests/unit/provider_preidr/test_a07_batching_intelligence.py`
```text
tests\unit\provider_preidr\test_a07_batching_intelligence.py ..................................................... [100%]
53 passed in 65.95s
```
- All 53 unit, framework, CMS FY2026 rule, Ollama fallback, and API lifecycle tests: PASSED.

### Regression Suite (A04, A05, A06)
`test_a04_carc_rarc_intelligence.py`, `test_a05_federal_idr_eligibility.py`, `test_a06_deadline_intelligence.py`
```text
tests\unit\provider_preidr\test_a04_carc_rarc_intelligence.py .........  [ 13%]
tests\unit\provider_preidr\test_a05_federal_idr_eligibility.py ......... [ 26%]
....                                                                     [ 32%]
tests\unit\provider_preidr\test_a06_deadline_intelligence.py ........... [ 49%]
..................................                                       [100%]
67 passed in 192.52s
```
- All 67 regression tests: PASSED.

**Total Verified Tests in Phase 1**: **131 tests passing, 0 failures, 0 regressions**.

---

## 4. Protected Database & Environment Safety

- **Protected Database**: `localhost:5432/healthcare_dispute_db` was strictly guarded. No migrations, flushes, or schema drops were executed against the live database.
- **Git Working Tree**: Preserved on branch `feature/a06-deadline-intelligence`. No unauthorized `git commit`, `reset`, or checkout operations were performed.

---

## 5. Next Steps — Phase 2 Persistence

With Phase 1 connectivity complete and verified across the LangGraph topology and domain services, the engine is ready for **Phase 2 — Persistence Alignment**:
- **ISSUE-04**: Verify A04 CARC/RARC persistent storage schema and audit table.
- **ISSUE-06**: Verify A05 Federal IDR Eligibility persistence schema and dispute linking.
