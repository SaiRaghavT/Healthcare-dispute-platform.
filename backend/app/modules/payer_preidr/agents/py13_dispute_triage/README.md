# PY-13 Dispute Triage & Prioritization (Phase 1)

PY-13 ranks payer disputes for operational attention using supplied upstream assessment outputs and evidence/workflow context. It does not determine legal eligibility, recalculate deadlines or financial exposure, validate QPA, decide batching, or authorize an action.

## Interface

```python
from backend.app.modules.payer_preidr.agents.py13_dispute_triage import run_py13

# deadline_result and exposure_result are existing PY-08/PY-12 response objects.
result = run_py13({
    "dispute_id": "D-100",
    "py08_deadline_context": deadline_result,
    "py12_financial_context": exposure_result,
    "evidence": {"required_count": 4, "available_count": 2,
                 "missing_references": ["remittance", "notice"]}
})
```

The upstream values are validated against the actual PY-05, PY-07, PY-08, PY-11 and PY-12 response contracts. `run_py13(payload, config=None)` returns `TriageAssessmentResponse`.

## Priority policy

The production rule registry is empty. Without an approved active configuration, the response has `priority_status="UNCONFIGURED"`, no score, and requires human review. It does not fall back to fixture weights. Test fixtures require both `fixture_only=true` and `allow_test_fixtures=true`.

An approved `TriageRule` supplies dimension weights, category score tables, priority thresholds, currency-specific financial bands and amount basis, age bands, escalation categories, effective dates, approval metadata, and source reference. Overall score is the weighted average of scored dimensions. Missing/unmapped values are surfaced and require review; unknown results are never converted to failure. A PY-08 confirmed overdue result and explicit cross-source conflicts require escalation independently of score policy. Escalation and human review are separate from priority classification.

## Dimensions and next actions

The nine dimensions are deadline urgency, financial exposure, eligibility/pathway, QPA validation, evidence completeness, batching issues, operational risk, dispute age, and explicit cross-source data conflicts. Each result provides category, configured score/weight/contribution, explanation, provenance references, and missing information. Generic uncertainty counts only explicitly supplied cross-source conflicts, preventing it from duplicating each upstream dimension's unknown/conflict state.

Recommendations are deterministic operational review steps tied to findings. They do not file, settle, deny, or pay a dispute.

## Stage 2 safety boundaries

Overlapping applicable rules return `priority_status="CONFLICT"`, no selected rule,
score or priority, and mandatory human review. There is no implicit precedence.
Request/configuration models are recursively reconstructed at execution boundaries;
post-construction mutations cannot bypass nested validation. Processing bounds
(1 MB, 100,000 nodes, depth 50, 100 rules) are technical safeguards, not business
thresholds or regulatory limits.

Explicit evidence conflicts retain missing-count/reference findings and configured
escalation. PY-08 UNKNOWN/CONFLICT, event defects and review/source references are
retained; ON_TRACK requires supporting overall and milestone statuses. PY-08's
current overall enum has no FAIL value, so that malformed input is rejected for
review rather than added to the upstream contract. Confirmed overdue routing is
preserved.

Dispute age compares UTC-normalized calendar dates, preserving existing UTC
calendar-day behavior without adopting a business calendar or legal timezone rule.
Future creation instants and naive timestamps are rejected. Failure responses
preserve individually valid caller metadata. Missing/invalid identity fields use
explicit unknown/zero sentinels; an unavailable timestamp uses the UTC Unix epoch,
identified as a non-authoritative sentinel in warnings and missing information.
Production policies remain empty; canonical integration, trusted policy releases,
three-tier handling and operational persistence are outside Stage 2.

Stage 2 verification: 47 new regression cases (62 PY-13 tests total), 317 passing
focused upstream/downstream/orchestrator tests, and 2,074 passing available backend
tests with 133 skips and zero failures. Counts overlap. Live PostgreSQL opt-in
tests were disabled for this run; skips do not establish PostgreSQL readiness.

## Requirement scope

Stage 3 adds opt-in `run_scoped_py13` with canonical payer/dispute/claim/line
ownership, actual protected upstream envelopes, current provider/payload/version/
scope pins and independent evidence visibility checks. Invalid or unverifiable
context prevents configured scoring. The legacy entry point and parallel upstream
orchestrator behavior are preserved. See [INTEGRATION.md](INTEGRATION.md) for the
server trust boundary, result semantics, singular projection limits and remaining
production dependencies. No production provider, rule, API or persistence is
enabled by this wrapper.

Stage 4 adds opt-in `run_governed_py13` (`governance_schemas.py`, `governance_service.py`)
with versioned `TriageRuleBundle` approval/release/SHA-256 governance, immutable replayable
`TriageEvaluationSnapshot` audits, structured `TriageExplanationPackage` rationales, and a
separate approved-configuration-only three-tier operational handling model (`TIER_1`, `TIER_2`,
`TIER_3`) over verified FR-026 factors without equating tiers to priority labels. Production
triage registries (`PRODUCTION_TRIAGE_REGISTRY` and default `PY13Config()`) stay empty.

This implementation reflects the requirements present in the supplied task text. The separate PRD referenced by the project was not present in the inspected repository. No additional PRD clauses or approved business thresholds are claimed. See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).
