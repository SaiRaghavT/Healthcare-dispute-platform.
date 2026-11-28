# A01 and A02: claims before disputes

## Architecture and activation status

The implementation now supports the requested separation. Previously, approval
stored the canonical claim in `dispute_claim` and required an existing dispute.
The new path registers claims independently and runs A02 against that registry.

```mermaid
flowchart TD
    EHR[Hospital billing system or EHR: existing claims]
    Import[Integration: authenticated FHIR Claim API or JSON file import]
    A01[A01: normalize, validate, detect duplicates]
    Receipt[(claim_intake: source payload, validation and duplicate history)]
    Review[Authorized exception review]
    Canonical[(canonical_claim: immutable normalized claim and service lines)]
    A02[A02: analyze stored canonical claim by ID]
    Results[(canonical_claim_analysis: immutable versioned results)]
    Audit[(Tenant-scoped intake, registration and analysis audit)]
    EHR --> Import --> A01 --> Receipt
    Receipt -->|Clean| Canonical --> A02 --> Results
    Receipt -->|Exception| Review --> A01
    A01 --> Audit
    Review --> Audit
    A02 --> Audit
```

Migration `20261117_0012` is prepared for review, **not applied**. It adds two
tables, indexes, constraints, immutable-history triggers and the `claim:import`
permission with grants to existing PROVIDER/ADMIN application roles. It does not
backfill or alter existing dispute records. Its downgrade requires an explicit
archival plan rather than deleting history.

The last verified isolated database was at `20261115_0011`. New routes return
503 when the required tables are absent; they do not create tables or silently
register into legacy dispute storage. Existing-schema PostgreSQL tests retain
their pinned schema checks and reject an unapplied repository head. No database
test or migration was executed for this architecture change.

## A01 intake and registration

External integrations submit a FHIR Claim in the existing typed envelope:

```http
POST /api/v1/provider-preidr/organizations/{provider_id}/claim-imports
Content-Type: application/json

{"source_system":"HOSPITAL_EHR","claim":{"resourceType":"Claim","id":"external-id","...":"FHIR fields"}}
```

The envelope example abbreviates the required FHIR fields; it is not a complete
claim. The portal's **New intake → Import existing hospital claim** panel accepts
a single FHIR Claim JSON file up to 2 MB and uses the same endpoint. A vendor
connector can call this API; no vendor EHR credentials, direct database connector,
FHIR Bundle importer or scheduled synchronization job is configured by this change.

A01 reuses the existing normalizer, business validation, reference resolution and
duplicate detector. Provider identity must resolve to the authorized tenant.
Duplicate candidates are scoped to that provider and include approved receipts.
Failed or duplicate receipts remain reviewable when the provider resolves; they
cannot be registered as canonical claims. Receipt persistence and import audit
share one transaction.

Both provider import routes run A01 and create the canonical claim in the same
transaction when validation, reference resolution, and duplicate checks pass.
The receipt uses the existing `APPROVED` status to represent completed A01
processing. Exceptions retain their source and findings for review.

Requests for an existing receipt are scoped to the provider:

- `POST /organizations/{provider_id}/claim-intakes/{intake_id}/validation`
  reruns A01 and completes processing when the receipt clears its exceptions.
- `POST /organizations/{provider_id}/claim-intakes/{intake_id}/exception-review`
  records rejection, a return for correction, or acceptance of a verified source
  revision. Corrected source submissions create new receipts.

An advisory transaction lock and database uniqueness protect replay and
concurrent processing. A01 records the original source, normalized data, and
audit history, and creates no dispute.

Original FHIR data remains in `claim_intake`; normalized header and lines are in
`canonical_claim.normalized_claim`. Service lines in this new registry are JSON
snapshots, not new dispute line items. The registry has no dispute foreign key.

## A02 analysis

The **A02 analysis → Registered canonical claims** panel lists registered claims
for a provider and submits only the selected canonical ID:

```http
POST /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis
```

The endpoint rejects replacement source/financial fields in the body. It reads
the persisted claim and reuses the financial, consistency, segmentation, anomaly
and remittance calculators. Missing paid/allowed values remain missing; external
claim amounts are identified as source-reported rather than verified remittance
or contractual evidence. It does not infer legal IDR eligibility from registration.

A transaction-scoped advisory lock serializes versions for each canonical claim.
Materially unchanged results reuse the existing analysis version; execution-only
timestamps do not create versions. Changed results append a new immutable version
with the canonical snapshot hash. Result persistence and success audit commit
together. Database triggers reject updates, deletes and truncation of the two new
history tables when the migration is deployed.

Read endpoints provide tenant-scoped canonical lists, intake/registration history
and analysis history. Lists currently return the most recent 100 entries.

## Authorization and compatibility

| Operation | Application permission | Provider scope |
| --- | --- | --- |
| Import | `claim:import` | Active membership in the exact source provider |
| Register | `claim:approve` | Active membership in the exact source provider |
| Read registry/intake history | `claim:view` | Existing A02 view membership policy |
| Execute A02 | `analysis:execute` | Existing A02 execution membership policy |
| Read analysis history | `analysis:view` | Existing A02 view membership policy |

An import-only principal cannot approve or execute analysis. Integration accounts
must receive the new import permission and provider membership explicitly; import
does not grant those permissions. Existing legacy intake endpoints now require
authentication, approval permission and exact provider membership.

Legacy dispute-linked approval/analysis routes remain available. The portal marks
approval into an existing dispute as a separate optional action. Existing A03
continues to use the legacy dispute-linked A02 snapshot format. **The new independent
canonical analysis format is not yet an A03 handoff**; connecting it requires an
explicit mapping and evidence review. Existing claim/dispute history is preserved.

## Verification and limits

- Database-free backend regression: 972 passed, 35 database-backed cases excluded;
  one existing Starlette deprecation warning. The subsequent focused architecture
  suite passed all 17 tests, including rendering the new migration into PostgreSQL
  SQL entirely in memory without a connection.
- Frontend unit tests: 32 passed; TypeScript checks and production build passed.
- Two browser scenarios passed using mocked APIs: JSON import, human registration
  without a dispute and ID-only A02 execution; and staged-preview safeguards.
- These checks do not prove deployed PostgreSQL trigger behavior, privileges,
  concurrent execution, migration deployment or a real hospital-system connection.
  Those require a separately approved isolated-database verification after migration
  review. Earlier PostgreSQL evidence in `a01-a02-a03-verification.md` describes the
  legacy dispute-linked path before this migration.

No `.env`, credentials, database schema, container configuration or existing claim
data was changed by this implementation. The migration must be reviewed and applied
through an authorized deployment before the new path can operate on PostgreSQL.
