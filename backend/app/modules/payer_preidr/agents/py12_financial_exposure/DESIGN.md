# PY-12 design

## Architecture and workflow

`run_py12` invokes a side-effect-free LangGraph: validate request/configuration → calculate and construct response. The service is independently callable and contains no LLM arithmetic, database writes, or external calls. A compact graph is used because request validation and deterministic calculations form the complete Phase 1 workflow; the reconciliation and scenario calculations each emit focused traces.

## Contracts and data handling

Strict Pydantic v2 contracts reject extra fields and invalid/non-finite/negative money. Financial amounts use `Decimal`; currency must agree across claim, entries, scenarios, and explicit costs. Entry IDs and scenario IDs must be unique. Upstream PY-05/07/08/11 results are optional opaque dictionaries: there are no assumptions about their actual schemas and no legal or operational conclusions are consumed. Raw upstream payloads are not copied into the response.

## Formulas

- Reconciled current payment = initial payment + additional payments + signed adjustment entries. Adjustment kinds `increase`, `credit`, and `add` are positive; other kinds are reductions. Duplicate IDs are rejected.
- Remaining disputed amount uses the explicitly supplied value. When omitted but disputed amount is supplied, Phase 1 derives `max(0, disputed amount − reconciled net payment)` and emits a review warning because these semantics require confirmation.
- Baseline exposure is reconciled current payment, when payment records exist.
- Settlement/IDR/other scenario gross payment is the caller supplied amount. Correction uses corrected payment amount as gross and separately traces corrected minus current net payment. Closure requires an explicitly supplied amount, including zero when no obligation is assumed; it never defaults a missing value to zero.
- Total scenario exposure = scenario gross payment + all explicitly supplied fees/costs + supported simple interest. Missing fee/cost assumptions remain missing and prevent a total.
- Interest = principal × annual rate × days / 365, only when an explicit rate assumption is enabled, approved, finite, nonnegative, and currency matched. Source/rule version appear in the trace. No production rule rates are bundled.
- Outputs are rounded with `ROUND_HALF_UP` to configured decimal places (default 2).

## Review, uncertainty, and boundaries

Incomplete inputs yield UNKNOWN; ignored rules and inferred remainder produce review reasons. The response always requires human review and denies action authorization. Prediction is independent of deterministic scenarios. No model means `UNAVAILABLE`; externally supplied prediction is exposed only with explicit approved and eligible flags and provenance/model version, and remains review-required. No confidence is invented.

No legal eligibility, QPA methodology, deadline, batching eligibility, conversion rate, settlement recommendation, or payment decision is computed. The baseline is a lifetime amount comparison, while scenario gross amounts are treated as future/incremental except for correction; callers must supply amounts on that basis.

## Rule governance

`PY12Config.rules` defaults empty. A rule is selected only when enabled and approval status is `approved`; fixture rules additionally require explicit `allow_test_fixtures`. Phase 1 does not apply registry fee amounts; only the scenario-level interest assumption is currently calculated. Amount-based fee rule resolution and effective-date/applicability selection are future integration work. No regulatory approval is claimed.
