# PY-07 Stage 3B data preparation

This opt-in layer prepares data for the existing screening engine. It does not
execute legal rules, classify pathways, fetch external APIs, or persist results.
The production rule registry remains empty.

```python
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from app.modules.payer_preidr.agents.py07_eligibility_pathway.adapters import read_dispute_snapshot
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request

scope = PreparationScope(dispute_id=dispute_id, claim_number=claim_number)
source = read_dispute_snapshot(session, scope)  # existing, authorized injected Session
prepared = prepare_eligibility_request(scope, sources=[source])
# Review prepared.report.errors and prepared.report.completeness before proceeding.
# prepared.request is None when a supplied source or observation is invalid.
```

`prepared.request`, when present, is an `EligibilityAssessmentRequest`. Existing
`run_py07()` calls, schemas, graph nodes and shared orchestration order are unchanged.
The caller retains `prepared.report`; it is not injected into strict legacy contracts.
Data retrieval stays outside the rule graph. Calling `run_py07(prepared.request)` with
the default empty production rules returns UNKNOWN even when the data is complete.

## Contracts and normalization

`FactObservation` associates an explicit dispute/claim/optional line scope and a
supported fact path with raw values, availability, source references, evidence and
optional document locations. It accepts missing and conflicting states explicitly.
Path-specific normalization creates typed values while retaining the original
observation and `py07-facts-v1` normalization version. Raw inputs are never mutated.

Identifiers remain strings with leading zeros. Boolean strings and numeric boolean
substitutes are rejected. Dates use ISO calendar dates; timestamps require timezone
offsets. Monetary input accepts finite, nonnegative Decimal, integer or unambiguous
decimal text (including exponent notation), never binary floats or locale guesses.
No currency is inferred. State/currency and NPI checks validate formats, not legal
applicability or external authenticity. Service/product/funding labels are supplied
text, not implemented legal classifications.

Structured observation errors contain safe codes/messages rather than raw invalid
values. Invalid scope or profile schemas raise ordinary Pydantic ValidationError.
Full raw observations/provenance remain in reports; protect them as potentially
sensitive records and do not log whole reports.

Equivalent observations retain every source. Different normalized values or any
explicit conflict remain conflicting, with no selected value. A missing observation
does not erase an available one. Source-specific timestamps remain in the report;
the legacy fact receives a timestamp only when all observations agree. Original
legacy conflict records and custom fact paths remain available in the request.

## Completeness

The default `intake` / `py07-intake-v1` data profile requires dispute ID, claim number
and service date. Scope IDs come from the caller's explicit scope and are identified
as caller assertions, not documentary evidence. Profiles support unconditional
requirements, conditional equality triggers and optional context. An unknown or
conflicting trigger does not silently waive a conditional requirement.

Completeness outcomes are `complete`, `incomplete` and `conflict`, separately from
PASS/FAIL/UNKNOWN/CONFLICT screening outcomes. `ready_for_assessment` only describes
data preparation. The report's human-review flag concerns data issues; the screening
engine can independently require review. Valid but incomplete requests contain
explicit missing facts. Invalid observations or failed supplied sources block request
construction. Omit an optional unavailable source rather than presenting it as valid.

## Source mappings and boundaries

- Dispute database: parameterized SELECT through an injected SQLAlchemy Session with
  autoflush suppressed. No writes, commit, rollback or session ownership. Maps IDs,
  provider/payer display names and claim-level service date. A selected line does not
  inherit a header service date. Paid amount and record creation time do not become
  payment/negotiation events; names do not establish participation or funding.
- Caller observations: validated scope, values and source/evidence references.
- PY-05: supplied QPAValidationOutput only, preserved as optional opaque QPA context.
  Because it lacks dispute identity, an explicit caller dispute association is required.
  Claim-level output is not projected into selected-line scope. Its PASS never becomes
  PY-07 eligibility PASS. Retain detailed PY-05 document results separately; this adapter
  neither re-extracts evidence nor flattens its richer lineage into invented references.
- PY-08: supplied DeadlineAssessmentRequest events with explicit caller claim association.
  Dates and timestamps map to distinct facts. Timestamp-only inputs do not acquire an
  invented calendar date. Custom/invalid or internally inconsistent events are rejected.
  No deadlines or event dates are calculated. Claim-level envelopes are not line-scoped.
- PY-11: supplied BatchAssessmentRequest, matching dispute/claim and one explicitly
  selected unique line. Maps IDs, service code/date and provider ID; retains line
  provenance and references. Other lines are not collapsed into conflicts. No grouping
  or batching calculations are performed.

Source results distinguish unavailable, not-found, access-denied, malformed,
identity-mismatch and scope-mismatch outcomes. Error details do not expose SQL,
credentials or connection strings. The caller remains responsible for authorization
before database access; these adapters do not implement a reviewer/security workflow.

## Unchanged limitations

No new environment variables or credentials. Pure preparation needs no database
configuration; the database adapter reuses the existing injected session/configuration.
Root PUF importer settings and xAI/OpenAI/CMS decision APIs are not used. No new HTTP
endpoints, database migrations, assessment persistence, or checkpoint/resume support.
There are still no verified plan, network, facility, negotiation or document-repository
feeds, nor PY-01/PY-03/PY-04 contracts. Browser storage is not an adapter source.
