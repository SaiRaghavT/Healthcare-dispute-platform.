# A01 release remediation

## Changes

- Source concepts cannot assert internal selected/selection_status values. The
  mapper clears those inputs and strict validation flags attempts; raw JSON remains
  preserved as evidence.
- Service/supporting-info periods validate bounds and ordering without creating
  missing service dates. Malformed resource-version metadata is rejected.
- Strict directory resolution uses an explicit source/provider-scoped catalog.
  It does not fall back to global external-ID database queries.
- Identical source replay reuses its original receipt. Provider-scoped advisory
  locking serializes A01 import/registration decisions. Rejected, returned and
  duplicate-review receipts cannot poison an otherwise valid pending original.
- POST organizations/{provider_id}/claim-intakes/{intake_id}/duplicate-review
  requires claim:approve and exact provider membership. Supported decisions are
  REJECT and RETURN_FOR_CORRECTION, with a required reason. It never merges or
  overwrites canonical records. A new canonical registration for an already
  registered resource revision remains a separate schema/design dependency.
- Legacy HTTP intake routes now capture original body/source evidence separately
  from Pydantic serialization. Existing dispute targeting uses workflow metadata
  when captured evidence is present; ordinary intake creates no dispute.
- ORM updates protect captured evidence; private evidence remains excluded from
  public validation diagnostics. Direct SQL protection needs the proposed 0013.

## Deployment configuration

Set process-only PROVIDER_PREIDR_A01_CONFIG to an operator-owned protected JSON
file conforming to docs/a01-deployment.synthetic.example.json. That example is
entirely synthetic and must not be used as real patient/provider configuration.
No configuration is discovered automatically and no .env is read or changed by
this adapter. Loading validates all connectors before replacing active mappings.
Restart after changing the configured file; in-place hot reload is not enabled.

Operators must supply verified existing internal UUIDs, principal/source bindings,
the provider tenant, source base, identifier/coding precedence and policy version,
and Patient/Organization/Coverage/Condition/DocumentReference associations.
Missing/inactive/ambiguous/wrong-scope mappings fail closed. This is a static
trusted-directory adapter, not a fabricated live FHIR/database connector. Updating
directory activity and coverage periods is an operational responsibility.

No live mappings were configured and no database contents were inspected.

## Source preservation limits

Valid HTTP imports retain exact UTF-8 request text and byte hash alongside a
Decimal-aware source representation. Whitespace, unknown fields and decimal tokens
remain recoverable from that original text. JSONB presentation is not byte-exact;
the separate original text is authoritative. Requests rejected by FastAPI schema
validation before the handler still do not get a stored receipt. Persisting such
submissions requires a separately approved protected quarantine/retention design;
do not dump rejected patient data into logs or generic audit metadata.

## PostgreSQL acceptance contract — not executed

Run only on a separately authorized disposable PostgreSQL target after 0012 and
source-evidence hardening are reviewed/deployed. Preserve full identity preflight,
schema parity, serial execution, session connection containment, savepoints,
deferred constraints, outer rollback and keyed before/after fingerprints. The old
A02 harness remains pinned to its reviewed schema; do not weaken it to run these.

Required acceptance cases:

1. Original request/hash survives real JSONB/NUMERIC roundtrip and registration.
2. Cross-source/provider/patient/payer/coverage references are rejected.
3. Ordinary intake/registration adds no dispute, dispute claim or dispute line.
4. Concurrent duplicate imports/approval preserve unique identity and terminate
   under defined lock timeouts; identical replay adds no second receipt.
5. Revision/conflict receipts require explicit review; no existing registration
   can be overwritten by review, import or registration replay.
6. NUMERIC boundaries do not round source values into accepted claims.
7. Captured receipt and canonical/analysis history cannot be mutated through ORM
   or direct SQL; status/reviewer updates still work.
8. Receipt/registration plus audit are atomic on injected failure.
9. Application role grants and claim:import/claim:approve separation hold.
10. Every transaction-contained case ends with successful outer rollback and
    equal keyed fingerprints. Trigger failures use savepoints and do not leave
    an aborted transaction or bypass deferred validation.

These are required scenarios, not invented passing results or runnable pytest
node IDs. A reviewed 0012/0013-aware PostgreSQL harness remains necessary.

## Verification evidence

The database-free provider-preidr suite passed 1,071 tests with 35 database-backed
cases deselected and one existing Starlette deprecation warning. After the final
duplicate-review audit metadata correction, all 125 focused A01/canonical tests
passed. Actual SQLAlchemy/PostgreSQL connections were blocked; only the inspected
in-memory recording DBAPI was allowed for existing isolation-unit tests.

The filesystem inventory in a01-remediation-inventory.json reconciles the earlier
15-file A01 implementation separately from this remediation. It records 278
pre-remediation files, source hashes and the changed/new artifacts. It cannot
classify Git tracked/untracked status under the no-Git restriction. Thirty
protected A02/A03 implementation files and migration 0012 match their original
pre-remediation hashes. No baseline file was deleted.
