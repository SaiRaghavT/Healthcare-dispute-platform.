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

## Requirement scope

This implementation reflects the requirements present in the supplied task text. The separate PRD referenced by the project was not present in the inspected repository. No additional PRD clauses or approved business thresholds are claimed. See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).
