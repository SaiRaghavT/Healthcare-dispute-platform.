# PY-07 Eligibility & Pathway Agent

## Purpose and scope

PY-07 is a deterministic candidate-screening service. It evaluates only explicitly configured, enabled, approved rules and returns `PASS`, `FAIL`, `UNKNOWN`, or `CONFLICT` with rule references, evidence references, explanations, missing facts, conflicts, and human-review codes. The response always states `is_legal_determination: false`.

**The production rule registry is empty. No Federal IDR eligibility rules are activated.** With the default configuration, a valid request returns `UNKNOWN` and requires human review. This implementation does not define legal criteria.

PY-07 does not decide legal eligibility, infer unavailable facts, treat missing evidence as proof an event did not occur, interpret PY-05 QPA status as eligibility, calculate deadlines, batch/bundle disputes, select IDR entities, calculate payment, or submit to a portal. There are no database writes or external side effects. No LLM participates in decisions.

## Architecture

- `schemas.py`: strict Pydantic v2 request, fact/provenance, evidence, rule, finding, and response contracts.
- `rules.py`: empty production registry and approved-rule selection; conditions use a fixed operator enum, never Python `eval` or user-supplied code.
- `service.py`: deterministic rule evaluation, provenance collection, conflict/missing-data handling, and conservative aggregation.
- `graph.py`: LangGraph pipeline: validate request → normalize facts → select approved rules → evaluate → detect conflicts → aggregate → determine human review.
- `agent.py`: public `run_py07(payload, config=None)` entry point; returns a typed response and suppresses internal exception details.
- `__init__.py`: supported public exports.

## Input contract

`EligibilityAssessmentRequest` requires a `dispute_id`; assessment and correlation IDs are generated when omitted. `context` contains grouped fact maps for `service`, `negotiation`, `provider`, `payer`, `plan`, `jurisdiction`, and `other`. A fact is a `FactValue` with explicit `availability` (`available`, `missing`, or `conflict`), optional value, source, observed/effective dates, evidence references, and reason. The request can also include evidence references and optional opaque `qpa_validation_context`.

Unavailable facts must use `availability="missing"`; no material legal fact is defaulted. Contradictions can be represented with `FactConflict`. QPA context is retained as context only and never changes evaluation.

## Output contract

`EligibilityAssessmentResponse` includes assessment and correlation identifiers, one primary `assessment_status`, nullable `potential_federal_idr_eligibility`, human-review flag, rule-level evaluations, findings, rule/evidence references, missing/conflicting information, review reason codes, ruleset version, assessment timestamp, validation errors, and the constant `is_legal_determination=false`.

Status meaning:

- `PASS`: all applicable approved configured conditions passed; no unknown or conflict remains. It is only a configured screening result.
- `FAIL`: at least one applicable approved configured criterion explicitly failed, with no unresolved unknown or conflict taking precedence.
- `UNKNOWN`: no applicable approved rule exists, rule applicability is unresolved, or required facts are missing.
- `CONFLICT`: a material unresolved contradiction affects the assessment.

Overall precedence is `CONFLICT`, then `UNKNOWN`, then `FAIL`, then `PASS`. Findings from each evaluated rule are retained. A disabled/unapproved rule is never evaluated and cannot cause PASS/FAIL. If ignored rules exist, the response contains a review reason code.

## Rule governance and configuration

`PY07Config` accepts a ruleset version and rule definitions for an explicit caller. The default configuration is `py07-empty-production-v1` with zero rules. A rule must be enabled and have `approval_status="approved"` to execute. Each rule carries version, source reference, jurisdiction, applicability date basis/range, required facts, declarative conditions, and owner/approver metadata. No current legal rule is included here.

Artificial `fixture_only` rules are accepted only when the caller explicitly sets `allow_test_fixtures=true`. This flag is for test fixtures; production callers must use the default false value and the empty registry. Do not use fixture rules for real cases.

See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md) for requirements, source inventory, review gates, and deferred decisions. Legal/compliance and business owners must approve source interpretations and rule behavior before any production legal criterion is configured.

## Usage

```python
from app.modules.payer_preidr.agents.py07_eligibility_pathway import (
    EligibilityAssessmentRequest,
    FactAvailability,
    FactValue,
    run_py07,
)

request = EligibilityAssessmentRequest(
    dispute_id="DISP-123",
    context={
        "service": {
            "service_date": {
                "value": "2026-03-01",
                "availability": FactAvailability.AVAILABLE,
                "source": "claims-system",
                "evidence_refs": ["claim-record-123"],
            }
        }
    },
)
result = run_py07(request)
assert result.assessment_status == "UNKNOWN"  # Empty default production rules.
```

## Tests

From `backend/`, run:

```powershell
python -m pytest tests/test_py07_eligibility_pathway.py -q
```

Test-only artificial rules must be marked `fixture_only=True` and enabled only in an explicit test configuration. They are not legal criteria and must not enter `PRODUCTION_RULES`.

## Integration boundaries and limitations

- PY-05 may supply QPA data-quality context; it is not eligibility evidence or a decision input.
- No PY-01/PY-03/PY-04 contracts or PY-08/PY-11 contracts were found in the repository. This module accepts a canonical fact envelope and does not invent those interfaces.
- PY-08 remains responsible for deadline calculations; PY-11 remains responsible for batching/bundling decisions once an approved contract exists.
- Existing payer API, shared database schemas, migrations, and provider/portal modules are unchanged.
- The source inventory is not a legal opinion and must be refreshed against current official sources before configuring any rule.
