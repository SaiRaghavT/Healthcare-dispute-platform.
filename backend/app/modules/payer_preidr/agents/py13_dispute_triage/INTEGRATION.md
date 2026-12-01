# PY-13 Stage 3 scoped integration

`run_scoped_py13` is an opt-in, read-only server integration boundary. It calls
the existing deterministic `assess_triage` engine after verifying canonical scope
and upstream authority. `run_py13`, its graph, its response contract, the nine
dimensions, four priority labels and standard orchestrator wiring are unchanged.
No API, persistence table, migration, production policy or autonomous action is
introduced.

## Server contract

The caller supplies a `TrustedTriageContext` with an authenticated subject,
explicit payer organization/dispute/claim/line/cycle scope, trusted evaluation
clock, canonical provider reference and current upstream pins. Exactly one of an
already authorized SQLAlchemy read session or attested `CanonicalTriageRecords`
is required. These are server arguments, never authority parsed from legacy
request fields. Payer/tenant/provider labels in a request do not authorize access.

Both callbacks are mandatory:

- `ProviderVerifier(subject, source, provider_reference, scope, assessment_id,
  payload_digest, retained_digest, evaluation_at)` must independently resolve
  current source authority and scope access. It must compare the supplied IDs and
  digests with current protected assessment/canonical records and apply current
  grants, release/pin freshness and revocation policy. A supplied approval label,
  provider name, digest or self-issued pin alone is insufficient.
- `EvidenceVerifier(subject, scope, references, evaluation_at)` must independently
  authorize every reference, including non-document source attestations, using
  current visibility/revocation state. Only the literal result `True` succeeds.
  Provider failures and exceptions fail closed without exposing internal details.

Freshness is checked against the trusted evaluation instant and explicit source/
pin expiry; no regulatory TTL is invented. Operational providers must also use
their own trusted current clock when resolving live authority. Both callbacks
are checked again before returning evaluated results. Supplying callbacks that
blindly return True is not a production integration.

## Canonical ownership

The adapter reuses existing `public` ORM mappings and explicit column reads for
`organization`, `dispute_case`, `dispute_claim`, `dispute_line_item` and `document`.
It verifies the actual active payer owner, payer workflow, selected claim number/
ID, dispute/claim/line composite ownership and record uniqueness/completeness.
It also checks available request identity bindings against this scope.

Caller claim labels never establish ownership. Reads fetch selected identities
without hiding mismatched owners behind dispute filters. Claim-wide scope reads
all claim lines; an explicit subset cannot consume a broader claim assessment
unless the subset is proven to be the entire canonical claim. Reader queries are
bounded. Pending ORM changes are rejected before reading; the adapter never
flushes, commits, rolls back, closes a caller session, or runs DDL.

Canonical snapshots preserve source-system and `public.<table>/<id>` provenance.
Failed ownership/authorization returns digests and caller scope, not unauthorized
canonical facts. Retained document metadata excludes opposing private documents.
Bare UUID evidence references must resolve to visible same-dispute canonical
documents; other authoritative record references should be explicitly namespaced
and resolved by the evidence provider. Shared or payer-owned private documents
still require the independent evidence check.

## Typed upstream contracts

| Source | Reused contract | Additional binding |
|---|---|---|
| PY-05 | `PY05FinancialContext` / `QPAValidationOutput` | Server assessment ID, canonical claim/line and claim number, ruleset, currency and evidence |
| PY-07 | `AssessmentResponse` with eligibility, preparation and candidate pathways | Outer/inner IDs, claim/line, pathway scope/version, eligibility summary consistency, current protected assessment digest |
| PY-08 | `DeadlineAssessmentView` with lifecycle | Self-validated view digest, scope/cycle/lifecycle identities, preparation/governance/calendar versions and current pin |
| PY-11 | `BatchAssessmentView` | View digest/scope key, exact canonical member/cycle bindings, proposed and unassigned member ownership, governance/runtime digests |
| PY-12 | `FinancialAssessmentView` plus `FinancialEvaluationSnapshot` | Payer/scope key, view digest, immutable audit/component/result bindings, summary ownership, registry/bundle/runtime versions and scenario results |

The first four contexts reuse PY-12's typed upstream envelopes. PY-12 does not
have a `ruleset_version` field in its financial calculation response: its pin
retains actual registry, bundle and governance/runtime lineage instead.

Pins bind the complete envelope, retained snapshot digest, global canonical scope,
source contract version, assessment ID, explicit component versions, expiry,
verified evidence set and independently authorized provider. An envelope location
is provenance, not evidence of its asserted facts. Missing pins, duplicate pins,
future/expired timestamps, changed versions, tampered snapshots, wrong owners,
unverified evidence or denied providers prevent configured scoring.

PY-07's digest and PY-11's governance/runtime digests require a provider backed
by their existing validated protected reads; the reduced public envelopes do not
contain every underlying governance record. PY-08 likewise delegates source and
calendar approval checks to its protected provider. This module does not invent
signatures or claim a full independent replay of those unavailable archives.
PY-12 supplies its real replay-validating evaluation snapshot explicitly.

## Conservative projection and result semantics

One protected assessment per source is projected into the existing singular
legacy input slot. Claim/line-level upstream results cannot silently represent
other selected claims or lines. Wider selections whose singular sources cannot
cover the complete scope return UNKNOWN/review; no aggregation policy or synthetic
assessment is invented. Applications can assess independent canonical scopes;
approved aggregate triage semantics remain future work.

`ScopedTriageResult.status` describes verification, not legal or financial
approval. READY can contain a verified negative finding, mandatory human review
or an UNCONFIGURED triage assessment. UNKNOWN and explicit CONFLICT prevent a
score/priority. Independently verified overdue routing can remain visible when
another source blocks scoring. Unverified or revoked deadline facts cannot cause
that routing. Ambiguous triage policy remains CONFLICT through the wrapper.

- PY-07 candidate pathways are deliberately UNKNOWN/CONFLICT screening results,
  not affirmative authorization. A verified UNKNOWN screening result remains an
  explicit review obligation; missing/unknown eligibility evidence blocks scoring.
- PY-08 deadline and lifecycle statuses are retained without recomputing dates.
  Preparation/lifecycle UNKNOWN or CONFLICT blocks scoring.
- PY-11 groups remain proposals requiring review, never approved submissions.
- PY-12 estimates, scenarios and human review cannot authorize settlement/payment.
  UNKNOWN/CONFLICT selection, evaluation or reconciliation blocks scoring.
- Conflicting QPA and financial QPA/currency findings remain conflicts.

Serialized assessment/canonical/upstream snapshots are immutable and hash-checked;
the assessment property returns a fresh `TriageAssessmentResponse`, compatible
with PY-15 and PY-16. These in-memory records are not durable audit storage or
cryptographically signed evidence. Revoked source facts are removed from retained
upstream data; unknown canonical authority also removes retained canonical facts.

## Remaining prerequisites

Production authenticated canonical/upstream providers, IdP/grant bindings,
current protected-read attestations, evidence resolution/revocation services and
verified regulatory/calendar sources remain external dependencies. Trusted rule
bundle governance, approved multi-scope projection/three-tier policies, protected
operational APIs, durable audit and persistence remain later stages. Production
triage policies stay empty. PY-11/PY-12 live PostgreSQL verification stays deferred.

Verification uses synthetic canonical records and existing disposable SQLite
fixtures, including a real PY-12 assessment/snapshot. No shared PostgreSQL target,
production credentials, patient data or new migration is used.
