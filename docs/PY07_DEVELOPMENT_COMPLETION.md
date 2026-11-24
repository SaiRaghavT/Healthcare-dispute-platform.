# PY-07 development milestone closure

Date: 2026-11-24. Recommendation: **GO for development closure and commit review;
NO-GO for deployment or security acceptance.** No files are staged, committed or
pushed by this milestone. Infrastructure provisioning and rollout are stopped.

## Completed development

The reviewed changes implement fact preparation/reconciliation and read-only
source adapters; conservative eligibility evaluation and candidate pathways;
versioned regulatory-governance contracts; human review; canonical persistence;
protected assessment/review/grant APIs; dedicated database routing; and optional
governed orchestrator execution. Atomic workflow persistence, idempotent replay,
CAS revisions, rollback, scope checks and synthetic authorization cases have
automated coverage. Production rule registries remain empty; default governed
assessment is UNKNOWN and review remains PENDING. No legal determination or
submission authorization is introduced.

The existing eligibility response is still the contract supplied to PY-13,
PY-15 and PY-16. Governance, candidate pathways and persisted review artifacts
use the additive execution sidecar. Legacy execution remains the default;
independent PY-08/PY-11 execution and their ownership are retained. Legacy API,
orchestrator, downstream and PY-05 regressions passed in the same run.

Review covered all nine tracked edits and 73 new backend files: agent/service
logic and schemas, source mappings, storage/security/routing, orchestration,
migration chains, operator tooling, documentation, tests and helper imports.
All candidate Python files parsed. Existing pinned dependencies provide the
imports (including cryptography through python-jose[cryptography]); `pip check`
reported no broken requirements. No dependency-file changes are needed.
Both migration chains are retained because compatibility tests import the
frozen legacy metadata. The canonical chain is the current rollout candidate,
ending at `20261124_01_py07_authz`; the legacy chain is not an alternate rollout.

## Validation

From the repository root, using Python 3.11 in `.venv311`:

```powershell
$env:PYTHONPATH = 'backend;backend/tests'
& .venv311/Scripts/python.exe -m pytest backend/tests -q -p no:cacheprovider --ignore=backend/tests/test_py07_restored_clone.py --ignore=backend/tests/test_py07_postgres_authorization.py -k 'not test_live_isolated_postgres_migrations_runtime_and_immutability'
& .venv311/Scripts/python.exe -m pip check
git diff --check
```

Result: **1,274 passed, 24 skipped, 1 deselected**, no failures or collection
errors. One Starlette/AnyIO deprecation warning remains. The 24 skips are the
opt-in PostgreSQL cases in `test_py07_safe_locking.py` without a selected clone.
The one deselection prevents temporary PostgreSQL provisioning. The two named
live-clone modules are excluded entirely. No infrastructure or live PostgreSQL
tests were run for closure. SQLite/mocked tests establish application behavior,
not PostgreSQL role ACLs, advisory-lock concurrency or production acceptance.

`git diff --check` passed. Each new proposed commit file was also checked
explicitly because normal Git diff omits untracked files. Git's LF-to-CRLF
conversion notices are warnings, not whitespace failures. A targeted candidate
scan found no embedded private-key blocks or common cloud/GitHub token signatures;
this is a limited check, not a credential-audit certification. Synthetic test
keys and identity fixtures are test-only dependencies.

## Pending deployment/security checklist

- [ ] Obtain the shared cluster's system identifier from an authorized operator
  inventory/read-only administration process, and complete independent isolation
  verification before live database or role provisioning.
- [ ] Complete Stage 8E-5 with actual restricted logins and all four roles:
  allowed/denied operations, canonical read-only access, DDL/grant escalation
  rejection, audit immutability, locking, concurrent transitions/CAS, revocation,
  idempotency, rollback, data preservation and identified-resource cleanup.
- [ ] Validate live isolated routing through the explicit test factory. Production
  routing still permits only the existing named local target on port 5432; a
  production routing change needs separate review and authorization.
- [ ] Supply trusted IdP issuer/audience/key lifecycle and subject mappings;
  trusted grant-recipient verification; approved administrative bootstrap and
  runtime/admin logins, memberships and least-privilege grants.
- [ ] Supply trusted evidence verification/resolution and current regulatory
  source/release/approval policy before enabling relevant completion paths or
  production rules. No criteria or approvals are fabricated by this milestone.
- [ ] Separately approve target-specific backup/restore, canonical and authorization
  migrations, grant-lock installation, rollback/recovery, retention and rollout.
  Broader legacy CRUD/auth alignment remains separate work.

Operator approval for the isolated setup, temporary credentials, security tests
and cleanup was confirmed during Stage 8E-5B. Startup succeeded with PostgreSQL
18.6 on 127.0.0.1:5433. The attempt stopped before synthetic database creation,
migrations and role provisioning because the required shared-identifier comparison
could not be made. That temporary cluster was shut down and removed; the shared
service remained running with the same configuration and port-5432 PID. The
bootstrap secret was discarded before SQL verification; a future approved run
must retain its ephemeral credential through identity checks, then remove it.
No new approval is being requested for infrastructure during development closure.
Historical exploratory role results in `DATABASE_PRIVILEGES.md` do not supersede
this incomplete security acceptance status.

## Exact commit scope and exclusions

`docs/PY07_COMMIT_FILES.txt` is the exact proposed **84-file** allowlist, one
repository-relative path per line: nine tracked edits, 73 new backend files,
this report and the allowlist itself. Review whole-file contents of new files;
ordinary `git diff` displays only tracked edits. No broad `git add` is authorized.

| Included group | Files |
|---|---:|
| PY-07 agent source and feature documentation | 25 |
| Integration, canonical storage, security and routing | 19 |
| Migration configurations and revision chains | 9 |
| Operator scripts and setup guide (source only) | 7 |
| New tests and test helpers | 22 |
| Closure report and exact allowlist | 2 |
| Total | 84 |

Exclude `healthcare_dispute_db.dump`, `payer_source.zip`, `dump_verify.log`,
all `.env`/credential files, generated caches, virtual environments, temporary
clusters/clones, database files, and all `data/py07_stage8e5b_20261124_144546/`
diagnostics (including RESULT.txt, identity and server/initdb/startup logs).
Do not attach dumps, local manifests or runtime evidence to the commit. Existing
unchanged dependencies/tests are already in Git and need no new staging.
No unrelated tracked edits were identified in this snapshot; anything appearing
outside the allowlist later must receive a separate scope review. Excluded local
artifacts are preserved, not deleted by this milestone.

## Recommended next-agent starting point

Start with this report and the exact allowlist. Review the proposed 84-file patch
and the documented contract/security boundaries, then obtain explicit approval
before staging or committing only those paths. Do not resume infrastructure work
or production rollout from this closure request. If separately instructed to
resume security acceptance later, start with the missing operator-held cluster
identity and `backend/scripts/py07_admin/ISOLATED_POSTGRES_SETUP.md`; do not repeat
Stage 8E-4 as proof of restricted-role acceptance.
