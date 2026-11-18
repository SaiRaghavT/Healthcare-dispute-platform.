# A01, A02 and A03 verification — 2026-11-17

This evidence describes the legacy dispute-linked path at revision
`20261115_0011`. The subsequent, unapplied claim/dispute separation is documented
in [A01 and A02: claims before disputes](a01-a02-independent-canonical-claims.md).
These PostgreSQL results do not verify that new schema or execution path.

The canonical workflow was exercised through real FastAPI handlers and PostgreSQL:
A01 intake → human approval → canonical claim → A02 persisted analysis → explicit
A03 assessment → retrieval, history and replay. All test-created data was rolled
back. This is functional verification on synthetic evidence, not production or
regulatory acceptance.

## Corrections

- A01 now assigns the intended dispute after initializing the intake's source JSON.
  Its compatibility property copies JSON when updating it, so SQLAlchemy tracks
  the change and the next request can recover the association. A transient Python
  attribute no longer substitutes for persisted state. No schema change is needed.
- Missing authentication credentials are rejected before the database dependency
  is resolved, preventing an unauthenticated request from initializing application
  database configuration.
- A02 replay comparisons ignore execution-only cohort-selection and inference
  timestamps, including nested per-line values. They retain source hashes, cohort
  fingerprints, policies, financial amounts and results. Unchanged analyses reuse
  the original version; changed evidence still creates a new version.
- A03 success audits share the assessment transaction. Read audits use the request
  transaction. Audit failures are propagated, rather than silently discarded.
  Events use the audit service's valid resource types, UUID inputs and safe metadata
  fields; raw exception messages and financial amounts are not audit metadata.
- A03 finding identities are deterministic for the same analysis provenance and
  material detection evidence. Repeating an assessment no longer creates a new
  version solely because the finding builder generated random UUIDs. Historical
  fingerprint verification remains unchanged. An assessment produced by the older
  random-ID builder may receive one new version on its first reevaluation.
- The rollback fixture verifies the connection's public schema before selecting a
  temporary catalog-first search path. Fingerprints still use their pinned catalog
  representation. Existing unrelated 99213 lines are preserved; the gate test's
  isolated 70551 input remains checked. A03 failure-audit sessions join the same
  connection as test, authentication and request sessions.
- Snapshot and remittance lifecycle unit fixtures now contain the protected-artifact
  identifiers and complete provenance required by the existing production checks.
  Those checks were not relaxed.

## Verified isolated database

| Property | Verified value |
| --- | --- |
| Client endpoint | `127.0.0.1:55432` |
| PostgreSQL server address | `172.19.0.2/32` |
| PostgreSQL server port | `55432` |
| Database and user | `provider_preidr_a02_a03_test` |
| Configuration-backed disposable identity | `provider-preidr-a02-a03-20261116172244-6ebe3716` |
| Database revision and repository head | `20261115_0011` |
| Public tables fingerprinted | 34 |

Disposable authorization, explicit endpoint and server-address allowlists, database
and user allowlists, ownership, public-schema privileges and the configuration-backed
server identity passed before each test. No application database was used.

## PostgreSQL results

Both node IDs were executed separately and serially:

1. `tests/unit/provider_preidr/test_a02_api.py::test_a01_approval_to_a02_postgres_snapshot_and_a03_exact_handoff` — passed.
2. `tests/unit/provider_preidr/test_a02_api.py::test_staged_claim_a02_eligibility_gate` — passed.

| Execution evidence | Three-agent handoff | Staged eligibility |
| --- | --- | --- |
| Shared session connections | 1 | 1 |
| Shared outer transactions | 1 | 1 |
| All session begins inside savepoints | Yes | Yes |
| Session join mode | `create_savepoint` | `create_savepoint` |
| Savepoints / releases / savepoint rollbacks | 34 / 19 / 15 | 19 / 8 / 11 |
| Successful immediate/deferred constraint pairs | 19 | 8 |
| Outer commit attempts | 0 | 0 |
| Outer rollback | Passed | Passed |
| Before/after schema and row fingerprints | Equal | Equal |
| Authentication, request, test and failure-audit sessions observed | Yes | Yes |

The handoff test verifies:

- Intake retains the intended dispute across requests; approval is idempotent and
  creates exactly one canonical claim and approval decision.
- A02 preserves the exact analysis ID, version and source snapshot hash for A03.
- With valid accepted remittance but no applicable contract, A03 reports insufficient
  evidence instead of inventing an underpayment.
- An unchanged explicit A03 replay returns the same assessment and history version.
- A synthetic verified `PER_SERVICE_LINE` contract with expected allowed amount
  200.00 USD, reported line allowed amount 150.00 USD and paid amount 100.00 USD
  produces a 50.00 USD potential contractual underpayment in assessment version 2,
  preserving the original A02 hash. This is not a claim that a real contract exists.
- Execution, view and history audit writes succeed. A synthetic failed A02 analysis
  is refused by A03 with HTTP 400 and a sanitized `SNAPSHOT_INVALID` failure audit.
- PostgreSQL's real deferred `trg_enforce_completed_analysis_line_count` rejects a
  completed analysis with no child lines at the logical commit boundary. Rolling
  back that savepoint preserves the original valid analysis and outer transaction.
- Federal IDR eligibility remains unassessed by A03.

The eligibility test verifies rejection of reference/business-validation failures,
successful diagnostic previews for eligible staged claims, status preservation,
unchanged-request idempotency and contained failure audits.

## Other checks

- Database-free backend regressions: **956 passed**; **35 cases deselected** because
  their fixtures require live PostgreSQL/bootstrap/migration execution, or explicit
  live identity configuration. The two node IDs above were verified independently.
- Frontend TypeScript check: passed.
- Frontend unit tests: **30 passed**.
- Frontend production build: passed.
- Chromium diagnostic-preview test: **1 passed**, including mobile layout,
  confirmation, request dispatch and error handling. Its HTTP responses are mocked.

Temporary unit-test paths were kept short and inside the workspace to avoid Windows
path-length and shared pytest temporary-directory permission errors.

## Reproduction and limits

Keep the seven dedicated `PROVIDER_PREIDR_TEST_*` A02 settings supplied securely by
the authorized test environment. Do not fall back to application credentials.
Additionally set these process-only variables:

```powershell
$env:PROVIDER_PREIDR_TEST_SCHEMA_MODE = 'existing-rollback'
$env:PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES = '172.19.0.2/32'
python -B -m pytest -q -p no:cacheprovider tests/unit/provider_preidr/test_a02_api.py::test_a01_approval_to_a02_postgres_snapshot_and_a03_exact_handoff
if ($LASTEXITCODE -eq 0) {
    python -B -m pytest -q -p no:cacheprovider tests/unit/provider_preidr/test_a02_api.py::test_staged_claim_a02_eligibility_gate
}
```

The fixture performs its own preflight, rollback verification and fingerprint
comparison. Test report properties expose only equality/verification outcomes.
An address change requires explicit review and reauthorization; it is not discovered
or allowlisted automatically.

No migrations, schema changes, destructive cleanup, persistent test data, credential
files or `.env` changes were required. Rollback does not eliminate WAL, transaction-ID,
server-log or statistics effects. This mode does not verify independent audit
durability, real commit durability or concurrent transactions. Broader migration and
concurrency suites remain outside this verification. Known legacy-base schema
differences are preserved by the pinned schema manifest, not certified as production
schema parity. Production rollout, licensed X12 semantic validation, real payer and
contract review, and a browser connected to a live API remain separate validation.
