# PY-12 Financial Exposure (Phase 1)

PY-12 provides deterministic, Decimal-based financial reconciliation and scenario comparisons. It is an independently callable agent and does not determine eligibility, deadlines, QPA validity, batching, or business authorization.

## Quick start

```python
from backend.app.modules.payer_preidr.agents.py12_financial_exposure import run_py12

result = run_py12({
    "dispute_id": "D-123",
    "financials": {
        "currency": "USD",
        "initial_payment": {"entry_id": "P-1", "amount": "120.00", "currency": "USD"},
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

Money values should be JSON decimal strings. Omitting an assumption does not imply zero; incomplete scenario totals are returned as unknown. `run_py12(payload, config=None)` returns a `FinancialAssessmentResponse`.

## Implemented

- Reconciliation of initial/additional payments and explicitly typed adjustments.
- Baseline, settlement, IDR, correct/reprocess, withdrawal/close, and generic scenarios.
- Explicitly supplied costs, simple interest with an approved/enabled scenario rule assumption, arithmetic traces, uncertainty and review flags.
- Optional upstream result dictionaries are retained as opaque context. No upstream schema is guessed or interpreted.
- Optional external prediction metadata is surfaced only when marked approved and model-eligible; it still requires human review.
- LangGraph validates input and invokes the deterministic calculation service.

## PRD mapping

- **PIDR-P-FR-027:** scenario payment and explicitly provided cost/interest arithmetic, timing cost fields, and traceable totals implemented. Production fee/rate selection is future integration.
- **PIDR-P-FR-028:** prediction boundary only; no probability or award estimate is fabricated. Approved model integration is future work.
- **PIDR-P-FR-029:** provenance, model version, interval/factors/similar-case/limitations fields are available for external prediction; completeness, missing inputs, trace, and warnings are returned. Governed model integration remains future work.
- **PIDR-P-FR-031:** response explicitly disclaims settlement, denial, submission, attestation, and payment authorization.

## Limits

The production rule registry is empty. The caller must provide each scenario amount and cost; PY-12 does not determine whether it is legally owed. Currency conversion, fee schedules, timing-cost derivation, validated upstream adapters, storage, API endpoints, and approved predictive models are not implemented. See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).
