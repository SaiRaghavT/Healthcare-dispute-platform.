# PY-07 canonical database alignment (Stage 8C)

Protected PY-07 persistence now references `public.dispute_case(dispute_id)`.
Canonical mappings are a read subset of the existing public schema, in separate
metadata. Runtime and migrations never create or write public dispute records.
The legacy payer model, CRUD routes, standalone `run_py07` and legacy adapter
remain unchanged; protected PY-07 execution has no legacy database fallback.

`ExecuteAssessmentBody` adds optional `dispute_claim_id` and `line_item_id` UUIDs.
A unique claim may be resolved for compatibility. Zero claims fail explicitly;
multiple claims require an ID even when their claim numbers coincide. A selected
line must match both the claim and dispute. Assessment rows and additive response
fields retain the selected IDs. Source lineage contains canonical table, row,
column and claim IDs; no date ranges, participation, funding, initial-payment or
jurisdiction facts are guessed. For claim scope, service facts are read only when
there is exactly one line; multiple lines do not supply a preferred service date.
Party names represent declared dispute parties, not verified rendering-provider
or network classifications. More extensive plan/negotiation mappings remain
blocked on unambiguous associations and approved metadata semantics.

Latest heads are keyed independently by dispute + claim + optional line. A new
assessment stales reviews only in that same scope. The existing dispute row lock
serializes PY-07 writers; selected source rows are locked before assessment.
All assessment/candidate/head/review/revision/audit/idempotency writes retain
the existing transaction, rollback and CAS behavior. Scope selectors participate
in the retry fingerprint. No approved production rules or permissions are added.

JWT validation and explicit database-managed dispute grants remain mandatory.
Canonical foreign keys prevent grants from pointing at legacy or missing cases.
Known document UUID references must exist, belong to this dispute and be SHARED.
ORGANIZATION_PRIVATE references are denied until a trusted organization identity
and authorization integration is supplied. Current visibility is rechecked on
snapshot reads, review operations and replay; revocation does not rewrite immutable
history. Opaque external reference assertions remain unverified and are not fetched.
Document contents/URIs and patient records are never read by this adapter.

## Migration history and rollout

The approved development target was inspected read-only and contained no PY-07
objects or migration ledger. The original revision has no committed history in
this checkout, but application elsewhere cannot be established. Therefore
`20261118_01_py07` is unchanged. Its Alembic environment now uses a frozen legacy
metadata module to preserve historical upgrade/downgrade/drift verification.

The new independent configuration is `backend/alembic_py07_canonical.ini`, with
root revision `20261120_01_py07_canonical` and ledger
`py07_canonical_alembic_version`. It creates only eight owned tables, indexes and
immutability triggers in `pre_idr_payer`, plus its ledger. FKs point to the existing
canonical UUID keys, including existing composite claim/dispute and line/dispute
keys. The service also checks line-to-claim ownership. Public parent tables are
excluded from Alembic autogeneration. Downgrade drops only owned PY-07 objects.

Preflight rejects missing canonical parents, existing PY-07 application tables or
applied legacy history. Existing legacy installations require an explicitly
reviewed transition; no stamps, identity copying or audit rewrites are automated.
Normal CLI execution refuses a configured database name other than the approved
target; isolated tests inject their connection explicitly. The backend .env was
not changed during that stage; its historical value is not a current configuration
assertion. No migration was
run against healthcare_dispute_db_1.

Before rollout: approve backup/restore testing and the separate ledger, correct
deployment configuration explicitly, test a populated clone and plan legacy CRUD
alignment separately. Changing DATABASE_URL alone does not align those old routes.
Grant administration, private-source authorization and evidence verification
remain trusted integration requirements. This stage does not claim production
readiness or introduce checkpoint/resume infrastructure.
