# PY-15 design

## Architecture and workflow

`run_py15` invokes a side-effect-free LangGraph: validate request and configuration → select active policy and match strategy conditions → calculate a guarded offer range → assess prediction/review/escalation → build response. Deterministic logic lives in `service.py`; active/effective/approved policy filtering lives in `rules.py`. There are no database writes, network calls, LLM decisions, or autonomous actions.

## Upstream contracts

PY-15 imports the actual Pydantic output models: PY-05 `QPAValidationOutput`; PY-07 `EligibilityAssessmentResponse`; PY-08 `DeadlineAssessmentResponse`; PY-11 `BatchAssessmentResponse`; PY-12 `FinancialAssessmentResponse` and `PredictionInput`; and PY-13 `TriageAssessmentResponse`. Dispute IDs are checked where both contracts carry them. PY-05's `claim_number` remains distinct from `claim_id`. Invalid structures return a safe validation response and do not select a strategy.

## Rule evaluation

`NegotiationRule` is active only when enabled, approved, in effect, and either production or explicitly permitted as a test fixture. Conditions are an AND across configured upstream status fields, with any listed expected value matching a field. Optional financial conditions compare selected PY-12 exposure to explicit currency-matched Decimal bounds. `required_contexts` must all be present. Highest `precedence` wins; a tie yields no recommendation. No matching active rule yields `NO_RECOMMENDATION`. Rule version, reference, rationale, condition values, and provenance appear in the response.

## Offer-range calculation

Offer range policy is separate from strategy selection. A configured `OfferRangeRule` supplies fixed minimum/maximum amounts, currency, rounding precision, required PY-07 eligibility statuses, required PY-08 deadline statuses, exposure basis, and a financial-authority record. PY-12 must provide the selected `remaining_disputed_amount` or `baseline_exposure`; the currency must match; financial status cannot be FAIL, UNKNOWN, or CONFLICT; and PY-12 must not report missing information. Financial authority must be approved and in effect.

The upper bound is `min(configured maximum, authority maximum, selected PY-12 exposure)`. The lower bound is the configured minimum; if it exceeds the effective upper bound, the range is unavailable. Decimal rounding is conservative at configured places: the minimum is rounded upward and the maximum downward so rounding cannot enlarge the allowed interval. The agent does not use PY-12's settlement scenario as an offer, derive percentages, or use unconfigured values. The resulting range remains explicitly unapproved.

An initial offer recommendation is emitted only when the active offer rule supplies a fixed recommended amount and it remains inside the effective range after rounding. Authority ceiling, permitted range, initial recommendation, a caller-supplied human-approved offer, and approval state remain distinct.

## Negotiation lifecycle

Counteroffer difference is calculated as `provider counteroffer − previous payer offer` with Decimal arithmetic; if the previous offer is absent, the difference is unknown. Limit checks use the active permitted range, currency, PY-12 exposure, and authority. `CounterofferPolicy` controls whether another counteroffer may be considered within bounds and whether out-of-bounds values escalate. Every counteroffer evaluation requires human review and cannot accept/reject/submit.

Concessions use an approved active `ConcessionRule`; the effective permitted limit is the minimum of configured concession maximum, approved authority maximum, and the selected PY-12 exposure. The response separately reports proposed, rule-recommended, permitted, authority, and approved amounts. Approved amount remains unset. Missing authority or over-limit values require review; over-limit values escalate.

Negotiation events are validated but never edited or reordered. Duplicate event IDs, backwards timestamps/rounds, future timestamps, or accepted events without human approval metadata fail validation. The original history is echoed in supplied order. Current counteroffers remain a separate evaluation.

Scenario comparisons carry matching PY-12 `ScenarioResult` objects without recomputation. Settlement, IDR, correction/reprocessing, and closure are mapped; continued negotiation remains unavailable unless PY-12 provides an explicit matching scenario (none exists in its current enum). No outcome is ranked or selected. Each option includes an operational caveat without implying legal authority.

Communication drafts quote only supplied upstream status/scenario facts, attributed to their agent and reference. Suggested talking points remain in a separate field, and the draft is never approved or sent.

## Prediction and explainability

PY-15 does not generate prediction outputs. If PY-12 reports `EXTERNALLY_SUPPLIED_REQUIRES_REVIEW` and includes its typed prediction, the same prediction object is passed through. Otherwise prediction is unavailable. Rationale factors include only the conditions and contexts that participated in the selected rule match. The full PY-12 response is retained to preserve scenario values, currency, assumptions, warnings, and limitations.

## Human control and errors

Human-review flags from upstream models are retained. Unknown/conflicting eligibility, non-pass QPA validation, uncertain/conflicting deadlines, incomplete/unknown/conflicting financial context, batching review, triage escalation, missing policy, and missing authority are explicitly flagged. An available range still requires a separate human authorization. Every authorization field is fixed false/not approved. Invalid input/configuration returns `NO_RECOMMENDATION`, a validation error, and human-review instructions.
