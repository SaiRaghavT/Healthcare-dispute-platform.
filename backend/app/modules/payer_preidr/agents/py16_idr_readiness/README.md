# PY-16 IDR Readiness Agent

PY-16 is standalone, deterministic decision support that consolidates the supplied PY-05, PY-07, PY-08, PY-11, PY-12, PY-13, and PY-15 outputs. It describes what is present, missing, conflicting, or requires review, and produces findings and corrective actions. It does not decide legal eligibility, recalculate deadlines or triage, verify evidence, authorize a batch, approve a settlement, or submit a dispute.

## Invocation

```python
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16

result = run_py16(
    {"dispute_id": "case-123", "py05_qpa_result": qpa_result},
    config=None,
)
```

Pass actual upstream response objects or dictionaries matching those response models. Omitted results remain explicitly `UNKNOWN`; malformed nested results produce a safe validation response. The standalone `run_py16(payload, config=None)` entry point executes the LangGraph without the payer orchestrator.

## Inputs and outputs

The request accepts a dispute identifier, optional assessment/correlation metadata, typed upstream outputs, evidence records, required approval records, and case metadata. `case_metadata.dimension_applicability` may explicitly set a dimension to `NOT_APPLICABLE`; omission never means not applicable. Evidence records distinguish available, unavailable, and conflicting items. A reference is not evidence verification.

The response includes an overall status, each dimension’s status and source status, upstream assessment IDs, findings, blockers, missing requirements, conflicts, human-review and pending-approval lists, ordered corrective actions, evidence summary, applicable rule/version, and an audit input snapshot. It always states that it is not legal determination or IDR submission authorization.

Overall statuses:

- `BLOCKED`: an active policy marks an unmet or conflicting dimension as a critical blocker.
- `CONFLICT`: an unresolved conflict exists in a required dimension.
- `NOT_READY`: known required information or conditions fail.
- `UNKNOWN`: required inputs or a single active approved policy are unavailable.
- `READY_FOR_HUMAN_REVIEW`: configured dimensions are known with no failure/conflict, but human review or required approval remains.
- `READY_FOR_NEXT_STAGE`: every configured required dimension passes and there are no unresolved review or mandatory approval requirements. This does not authorize an IDR filing.

Dimension statuses are `PASS`, `FAIL`, `UNKNOWN`, `CONFLICT`, `NOT_APPLICABLE`, and `REQUIRES_REVIEW`. A not-applicable result requires an explicit case applicability value.

## Configuration and governance

Production rules are inactive by default. A rule participates only when enabled and approved; fixture-only rules also require `allow_test_fixtures=true`. Exactly one active approved rule is required to reach either ready status. Configure required dimensions, critical blocker dimensions, required evidence types, and required approval IDs. No regulatory requirement is embedded as an active rule.

## Limitations

PY-16 consumes snapshots supplied by callers. It does not query upstream agents, reconcile event histories, retrieve documents, verify approval signatures, detect every cross-agent contradiction automatically, determine legal applicability, or perform workflow actions. The caller remains responsible for supplying current and correctly correlated results. Human owners must approve policy, resolve findings, and authorize any next-stage action.
