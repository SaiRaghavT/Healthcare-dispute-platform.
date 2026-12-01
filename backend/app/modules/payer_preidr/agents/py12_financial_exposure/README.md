# PY-12 Financial Exposure

PY-12 provides deterministic, `Decimal`-based financial reconciliation and scenario comparisons (`run_py12`), plus an opt-in Stage 3 canonical and typed upstream integration wrapper (`run_scoped_py12`). It does not determine legal eligibility, deadlines, batching approval, or payment/settlement authorization.

## Quick start

```python
from backend.app.modules.payer_preidr.agents.py12_financial_exposure import run_py12

result = run_py12({
    "dispute_id": "D-123",
    "financials": {
        "currency": "USD",
        "initial_payment": {"entry_id": "P-1", "amount": "120.00", "currency": "USD", "kind": "payment"},
        "disputed_amount": "300.00"
    },
    "scenarios": [{
        "scenario_id": "settlement-1", "scenario_type": "settlement",
        "proposed_settlement_amount": "150.00", "currency": "USD",
        "administrative_fee": "0", "idre_fee": "0", "operating_cost": "0",
        "legal_cost": "0", "timing_cost": "0"
    }]
})
```

Money values should be JSON decimal strings (binary floats and booleans are rejected). Omitting a cost assumption does not imply zero; use `not_applicable_costs` when a cost category does not apply.

## Implemented

- **Stage 2 (Calculation & Safety)**: Role-checked payment/adjustment reconciliation, negative-net & financial consistency conflict detection (`conflict_codes`), exact `Decimal` arithmetic with `localcontext` precision, historical vs. incremental vs. lifetime exposure tracking, explicit `not_applicable_costs`, bounded requests, governed rule-matched simple interest, and PY-16 conflict-heuristic alignment.
- **Stage 3 (Opt-in Canonical & Typed Upstream)**:
  - `run_scoped_py12`: consumes a read-only canonical session (or validated `CanonicalFinancialRecords`) and server-pinned `PY05FinancialContext`, `PY07FinancialContext`, `PY08FinancialContext`, and `PY11FinancialContext`.
  - SELECT-only adapter over `dispute_case`, `dispute_claim`, `dispute_line_item`, `claim_adjustment`, `financial_component`, `qpa_calculation`, `qpa_benchmark_match`, `offer`, `open_negotiation`, `idr_submission`, `idr_outcome`, and `document`, enforcing payer ownership, org/visibility redaction, currency match, and suppression awareness.
  - Produces `ScopedFinancialSummary` (claim/line metrics, verified QPA variance & percentage, cost-sharing when reported, and proposal-only PY-11 batch exposure totals).
- **Stage 4 (Financial Rule Governance & Scenario Reliability)**:
  - `run_governed_py12`: opt-in governed wrapper adding versioned `FinancialRuleBundle` lifecycle (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`), hash-chained `FinancialRuleRegistry` transitions, `FinancialReleaseRecord` & approver/reviewer identity checks, HTTPS/SHA-256 `ArchivedSourceEvidence` verification, explicit supersession/retirement, fail-closed overlap/currency/scope/completeness gating, and immutable `FinancialEvaluationSnapshot` with deterministic replay (`verify_financial_evaluation_replay`).
  - Supports `administrative_fee_schedule`, `idre_fee_schedule` (with explicit allocation modes), `interest_and_penalty`, and `other_authorized` without hardcoding regulatory fees or rates (`PRODUCTION_FINANCIAL_REGISTRY` remains empty).
  - Classifies evidence into `VERIFIED_HISTORICAL_FACT`, `GOVERNED_FINANCIAL_RULE`, `ILLUSTRATIVE_SCENARIO_ASSUMPTION`, and `UNAVAILABLE_OR_CONFLICTING_EVIDENCE`.

## PRD mapping

- **FR-027:** deterministic scenario arithmetic is implemented; actual fees/rates require approved source evidence (`PRODUCTION_FINANCIAL_REGISTRY` intentionally empty).
- **FR-028:** externally blocked by approved eligible model availability. **FR-029:** partial retention of external prediction/explanation metadata; no inferred scores, similar-case retrieval or calibrated intervals.
- **FR-031:** implemented within PY-12: assessments and review do not authorize denial, settlement, submission or payment.
- **FR-034 / -037 / -043 / -044 / -047:** partially implemented through financial rules, reconciliation, immutable snapshots and governed review. Complete invoice/payment operations, cross-agent configuration governance and platform-wide audit remain outside the delivered agent scope. See the [handoff](../../../../../../docs/PY12_DEVELOPMENT_HANDOFF.md) for exact requirement wording and evidence.

- **Stage 5A (Persistence, API, & Review Contracts)**:
  - Defines 12 SQLAlchemy operational entities (`py12_persistence_models.py` under `pre_idr_payer.py12_*`), protected `/api/v1/py12/...` contracts (`py12_api_schemas.py`), and 5-state human-review lifecycle with maker-checker segregation (`review_schemas.py`, `review_service.py`).
  - See [STAGE5A_PERSISTENCE_DESIGN.md](STAGE5A_PERSISTENCE_DESIGN.md).
- **Stage 5B (Protected operational workflow)**: Six protected APIs, twelve operational tables, scoped JWT/grant authorization, transactional persistence, stable automatic review references, maker-checker review, CAS/idempotency, immutable history and grant-change audit are implemented. SQLite migration/runtime and offline PostgreSQL DDL verification passed; live PostgreSQL remains deferred.
- **Stage 6 (End-to-end verification)**: Synthetic typed upstream provider -> governed assessment -> protected persistence -> independent review -> downstream contract coverage. Canonical payment reconciliation includes signed payment adjustments; aggregate summaries never create payment events. See the [development handoff](../../../../../../docs/PY12_DEVELOPMENT_HANDOFF.md) for exact PRD coverage, test results and production prerequisites. The broad PRD mappings above describe contributions, not complete cross-agent compliance.

## Limits

The production financial rule registry (`PRODUCTION_FINANCIAL_REGISTRY`) is empty. Live PostgreSQL Stage 5C, currency conversion, production data/model providers, invoice/payment operations and automatic governed orchestrator adoption remain deferred. The standard orchestrator runs legacy PY-12 in parallel with upstream agents; protected execution uses explicitly supplied server providers. See [DESIGN.md](DESIGN.md), [STAGE5A_PERSISTENCE_DESIGN.md](STAGE5A_PERSISTENCE_DESIGN.md), and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).
