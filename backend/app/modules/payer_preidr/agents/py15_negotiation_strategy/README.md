# PY-15 Negotiation Strategy Agent

PY-15 is standalone deterministic decision support for payer negotiation operations. It selects a strategy only from an active, approved configured rule and calculates an offer range only from a separate active offer rule, approved financial authority, eligible PY-07 status, deadline statuses explicitly permitted by policy, and consistent PY-12 exposure.

## Public interface

```python
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15

# Each variable below is an existing output model from its named agent.
result = run_py15({
    "dispute_id": "D-100",
    "py05_qpa_context": qpa_output,
    "py07_eligibility_context": eligibility_output,
    "py08_deadline_context": deadline_output,
    "py11_batching_context": batching_output,
    "py12_financial_context": financial_output,
    "py13_triage_context": triage_output,
})
```

`run_py15(payload, config=None)` returns `NegotiationAssessmentResponse`. Upstream fields are validated against actual PY-05/07/08/11/12/13 contracts. With the default empty production policy, the result is `NO_RECOMMENDATION` and negotiation configuration is reported missing.

## Strategy classes

`NEGOTIATE`, `EARLY_SETTLEMENT`, `HOLD_FOR_REVIEW`, `GATHER_EVIDENCE`, `CORRECT_AND_REASSESS`, `PROCEED_TO_NEXT_STAGE`, and `NO_RECOMMENDATION` are recommendation classes only. Approved rules declare their required contexts, exact upstream status conditions, and optional currency-specific financial amount bands. Ties at the highest precedence produce no recommendation and require review.

## Offer range

An offer range is unavailable unless the selected strategy is `NEGOTIATE` or `EARLY_SETTLEMENT` and a separate active approved range rule, approved active financial authority, configured eligibility/deadline statuses, and reliable PY-12 exposure are present. The range uses configured fixed minimum/maximum amounts, capped by the rule maximum, authority maximum, and selected PY-12 exposure basis. Decimal rounding is explicit. It never derives an offer from a PY-12 settlement scenario or uses a percentage default.

Even an available range has `approval_status="NOT_APPROVED"`; it is not a final offer and does not authorize negotiation, submission, payment, or settlement.

## Negotiation lifecycle support

- **Initial offer:** an explicit `recommended_initial_offer` in the approved range rule can be returned separately from the permitted range and authority ceiling. It is always marked not approved.
- **Counteroffers:** caller-supplied previous payer offer and provider counteroffer are compared using Decimal subtraction (`provider − payer`). The result is checked against the active permitted range and its authority. An explicit counteroffer policy determines whether another counteroffer may be considered and whether an out-of-range counteroffer escalates. PY-15 never accepts, rejects, or submits it.
- **Concessions:** active concession rules and approved authority provide a configured cap. The response separates proposed amount, recommended amount, permitted limit, authority limit, and approved amount. PY-15 never populates an approved amount.
- **Negotiation history:** supplied events are validated for unique identifiers, chronological timestamps, and approval metadata, then returned in caller order without mutation.
- **Scenario comparison:** PY-12 outputs are mapped to settlement, IDR, correction/reprocessing, and withdrawal/closure options. Continued negotiation is reported unavailable because PY-12 does not calculate its financial effect. Values are preserved without recalculation.
- **Communication:** factual statements attributed to upstream outputs are separated from suggested talking points. Draft language is not approved or sent.
- **Escalation:** counteroffer and concession policies may escalate out-of-limit amounts. Strategy rules can also recommend holding, gathering evidence, correcting/reassessing, or proceeding to a later stage. No withdrawal right or legal outcome is determined.

The response keeps the recommended initial offer, permitted range, authority ceiling, and caller-supplied human-approved offer as separate fields. A supplied approval record is not independently verified by PY-15.

## Prediction and human review

Prediction is passed through only when PY-12 supplies an externally approved/model-eligible prediction result. Otherwise it is `UNAVAILABLE`; no prediction or confidence is fabricated. Available prediction metadata includes model version, confidence interval, factors, similar-case references, provenance, and limitations from PY-12.

PY-15 preserves upstream human-review and escalation findings and adds reasons for unknown/conflicting eligibility, invalid review states, missing policy/authority, and offers requiring authorization. Recommendation, review, approval, and execution authorization are separate response fields.

## PRD mapping and limitations

- **PIDR-P-FR-027:** PY-12 financial scenario results are preserved and surfaced; PY-15 does not recalculate exposure.
- **PIDR-P-FR-028/029:** prediction is unavailable unless supplied by approved PY-12 integration; metadata is passed through without invention.
- **PIDR-P-FR-030:** configurable strategy rules and guarded offer-range rule support are implemented; production registry is empty.
- **PIDR-P-FR-031:** response fields explicitly deny automatic approval, offer submission, IDR submission, and payment authorization.

No PRD document was found separately in the checkout; the mapping follows requirements stated in the implementation task. See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).

## Trusted and operational development paths

`run_scoped_py15` is an opt-in read-only integration path. Server providers authenticate canonical
payer/provider ownership, exact claim/line/cycle scope, evidence visibility and six protected upstream
assessments, including the governed PY-13 handling tier and its matching upstream dependencies.
`run_governed_py15` adds independently approved/released negotiation policy bundles, applicability,
source integrity, supersession and replayable immutable evaluations. Provider labels and client
approval flags never establish trust. The production registry remains empty.

The protected `/api/v1/py15` application records assessments, sessions, rounds, offers, counteroffers,
concession evaluations, independent human decisions, communication references and human-reported
outcomes. Current database grants, trusted providers, CAS tokens, idempotency keys and current evidence
are required. It has no external sending, settlement, payment or IDR submission integration.
Money is retained as exact Decimal values in immutable tagged snapshots and emitted as JSON strings.

See [STAGE5A_PERSISTENCE_DESIGN.md](STAGE5A_PERSISTENCE_DESIGN.md) and
[the development handoff](../../../../../../docs/PY15_DEVELOPMENT_HANDOFF.md) for API contracts,
verification results and production prerequisites. Migrations support disposable SQLite and
offline PostgreSQL DDL only; live PostgreSQL Stage 5C remains deferred.
