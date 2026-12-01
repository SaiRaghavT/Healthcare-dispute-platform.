# PY-12 Stage 5A — Protected Operational Persistence & Security Design

> **Status**: Stage 5A design retained as the contract for the Stage 5B implementation and security remediation. Operational APIs and storage are implemented; verification uses synthetic SQLite and offline PostgreSQL DDL only. No live PostgreSQL migration or shared `healthcare_dispute_db_1` change is authorized here. `PRODUCTION_FINANCIAL_REGISTRY` remains empty and inactive.

---

## 1. Operational Persistence Entities (`pre_idr_payer.py12_*`)

Defined declaratively in [`py12_persistence_models.py`](../../../py12_persistence_models.py) (`PY12Base`, schema `pre_idr_payer`). Existing `public.*` tables (`organization`, `dispute_case`, `dispute_claim`, `dispute_line_item`) are read-only foreign-key dependencies and are never created or altered by PY-12.

| Table | Category | Purpose & Key Invariants | Mutability |
|---|---|---|---|
| `py12_access_grants` | Access Control | Dispute-, payer-org-, and claim/line-scoped grants (`ASSESSOR`, `REVIEWER`, `SUPERVISOR`, `GRANT_ADMIN`) with `policy_reference`, `valid_until`, `active`. | Lock-guarded under `py12_access_grants_lock` |
| `py12_rule_bundles` | Governance Store | Persisted versioned `FinancialRuleBundle` records (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`), SHA-256 `bundle_digest`, and `source_hashes_snapshot`. | Append-only per transition |
| `py12_release_records` | Governance Release | Authorized `FinancialReleaseRecord` attestations FK-bound to `py12_rule_bundles.id` and `bundle_digest`. | Immutable (`INSERT` only) |
| `py12_assessments` | Assessments | Immutable assessment payload (`response_snapshot`, `summary_snapshot`), `selection_status`, `evaluation_status`, digests, and release link. Unique `(id, dispute_id, scope_key)` and `(dispute_id, scope_key, revision)`. | Immutable (`INSERT` only) |
| `py12_scope_members` | Scope Binding | Normalized claim/line members per assessment (`member_key`), FK-verified against `public.dispute_claim` and `public.dispute_line_item`. | Immutable (`INSERT` only) |
| `py12_assessment_pins` | Upstream Pins | Verified canonical and upstream `PY-05` / `PY-07` / `PY-08` / `PY-11` pins (`payload_digest`, `ruleset_version`, `valid_until`). | Immutable (`INSERT` only) |
| `py12_evaluation_snapshots` | Audit Snapshot | Complete tamper-evident `FinancialEvaluationSnapshot` (`audit_snapshot`, `audit_digest`, all 9 component SHA-256 digests). | Immutable (`INSERT` only) |
| `py12_assessment_heads` | Concurrency Head | Latest revision pointer per `(dispute_id, scope_key)` (`assessment_id`, `assessment_digest`, `revision > 0`) for CAS control. | CAS-updated pointer |
| `py12_reviews` | Human Review | Review state & CAS head (`NOT_REQUIRED`, `PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`), `assessment_actor_reference`, `package_digest`. One review per `assessment_id`. | CAS-updated pointer |
| `py12_review_revisions` | Review History | Append-only `PY12ReviewPackage` snapshots (`(review_id, revision)`), capturing disposition, rationale, and verified evidence refs. | Immutable (`INSERT` only) |
| `py12_audit_events` | Audit Ledger | Append-only audit events across assessment creation, review lifecycle, and grant changes (`payload_snapshot`, `payload_digest`). | Immutable (`INSERT` only) |
| `py12_idempotency` | Retry Guard | Per `(actor_reference, operation, request_key)` digest & cached response snapshot within `dispute_id`. | Insert-once / immutable after completion |

---

## 2. Strict Payer, Organization, and Dispute Access Isolation

1. **Authenticated Identity (`require_py12_subject`)**: Reuses fail-closed JWT validation (`RS256` >= 2048-bit or `HS256` >= 32-byte, HTTPS `iss` without credentials, strict `aud`/`exp`/`iat`/`sub`, header rejection of `jku`/`jwk`/`x5u`/`crit`, strict `kid` check). Missing/invalid tokens return `401`; unconfigured JWT returns `503`.
2. **Payer Organization & Canonical Ownership**:
   - Canonical `public.dispute_case` must satisfy `workflow_side == 'PAYER'`, `organization_type == 'PAYER'`, and `organization_id == grant.payer_organization_id` (enforced both in service validation and PostgreSQL trigger).
   - Grants in `py12_access_grants` must match the active JWT subject, `dispute_id`, `payer_organization_id`, every requested claim/line `member_key`, nonblank `policy_reference`, `active == True`, `valid_until > now`, and `permission` within `ROLE_PERMISSIONS[role]`.
   - Unauthorized `GET` operations return `404` concealment to avoid leaking cross-tenant dispute/claim existence.
3. **Evidence Visibility Gate**: All referenced UUID `document_id`s in canonical/upstream/review payloads must belong to `dispute_id` and satisfy `visibility == 'SHARED'` (or trusted payer evidence provider return `True`); `ORGANIZATION_PRIVATE` opposing-party documents fail closed (`403`).
4. **Dispute Concurrency Locking**: Mutating transactions acquire `BEGIN IMMEDIATE` (SQLite) or `pg_advisory_xact_lock(hashtextextended('py12/dispute/' || dispute_id, 0))` under `READ COMMITTED` with `SET LOCAL lock_timeout = '5s'`, verifying `py12_access_grants_lock` trigger integrity before proceeding.

---

## 3. Human-Review Lifecycle, Maker-Checker Segregation, & Non-Overwrite

Defined in [`review_schemas.py`](review_schemas.py) and [`review_service.py`](review_service.py):

- **States**: `NOT_REQUIRED`, `PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`.
  - When `assessment.human_review_required is True` (always true in Stage 2–4), review creation **must** initialize in `PENDING` (`NOT_REQUIRED` is forbidden).
- **Allowed Transitions**:
  - `START`: `PENDING -> IN_REVIEW`
  - `OBSERVE`: `IN_REVIEW -> IN_REVIEW`
  - `REQUEST_INFORMATION`: `IN_REVIEW -> PENDING` (blocks completion while awaiting new facts/reassessment)
  - `COMPLETE`: `IN_REVIEW -> COMPLETED` (requires final disposition in `{REVIEW_RECORDED, ACKNOWLEDGED, ESCALATED, REASSESSMENT_REQUIRED}`)
  - `REJECT`: `PENDING | IN_REVIEW -> REJECTED` (requires `REJECTED` disposition + rationale + evidence)
  - Terminal states (`NOT_REQUIRED`, `COMPLETED`, `REJECTED`) admit no further transitions (`409 invalid_transition`).
- **Maker-Checker Segregation**:
  - Creating an assessment requires `ASSESSOR` (`assessment.execute`). Starting, observing, requesting information, completing, or rejecting a review requires `REVIEWER` or `SUPERVISOR` **AND** `actor_reference != assessment_actor_reference` (`403` / `maker_checker_violation`).
- **Calculation Non-Overwrite & Non-Authorization**:
  - `PY12Assessment`, `PY12EvaluationSnapshotRecord`, and `PY12ReviewRevision` are append-only. Review actions **never** edit historical payment totals, QPA comparisons, scenario exposures, or issue payment/settlement/filing authorizations (`is_legal_determination`, `is_settlement_authorization`, `is_payment_authorization`, `is_filing_authorization` are hardcoded `False`).

---

## 4. Idempotency, Optimistic CAS, & Audit Control

- **Idempotency**: Mutating routes require nonblank `Idempotency-Key` (`<= 128` chars), reserving `(actor_reference, operation, request_key)` with `request_digest`. Same key + different `request_digest` returns `409 idempotency_conflict`; replay validates stored snapshot SHA-256 digests and re-checks current permissions + evidence visibility.
- **Optimistic CAS**:
  - `AssessFinancialBody` requires paired `(expected_head_revision, expected_head_digest)` (`0`/`None` for initial assessment, or exact current `py12_assessment_heads` values for subsequent revisions).
  - `FinancialReviewTransitionBody` requires exact `(expected_revision, expected_package_digest, assessment_digest)`. Mismatches return `409 stale_assessment` / `409 stale_review`.
- **Append-Only History**: Every assessment creation and review transition writes one `PY12AuditEvent` row (`payload_snapshot`, `payload_digest`) and one immutable `PY12ReviewRevision` row, bounded (`<= 1000` revisions, `<= 1 MB`).

---

## 5. Protected API Contracts (`/api/v1/py12/...`)

Defined in [`py12_api_schemas.py`](../../../py12_api_schemas.py):

| Method & Path | Permission(s) | Request Envelope | Response Envelope | Notes |
|---|---|---|---|---|
| `POST /api/v1/py12/disputes/{dispute_id}/assessments` | `assessment.execute`, `assessment.read` (+ `review.create`, `review.read` if `prepare_review`) | `AssessFinancialBody` + `Idempotency-Key` | `201 FinancialAssessmentView` | Server loads canonical data, upstream pins, governed registry (`PRODUCTION_FINANCIAL_REGISTRY` empty by default), & release records; HTTP never injects rule authority. |
| `GET /api/v1/py12/disputes/{dispute_id}/assessments` | `assessment.read` | `offset >= 0`, `limit in [1, 100]` | `200 list[FinancialAssessmentView]` | Grant- and payer-org-scoped history; conceals unauthorized disputes (`404`). |
| `GET /api/v1/py12/assessments/{assessment_id}` | `assessment.read` | Path `UUID` | `200 FinancialAssessmentView` | Verifies stored digests & evidence visibility before returning. |
| `POST /api/v1/py12/assessments/{assessment_id}/reviews` | `review.create`, `review.read`, `assessment.read` | `CreateFinancialReviewBody` + `Idempotency-Key` | `201 FinancialReviewView` | Requires current assessment head (`409` if superseded) & verified `expected_assessment_digest`. |
| `GET /api/v1/py12/reviews/{review_id}` | `review.read`, `assessment.read` | Path `UUID` | `200 FinancialReviewView` | Verifies full `PY12ReviewRevision` chain & audit bindings before returning. |
| `POST /api/v1/py12/reviews/{review_id}/transitions` | `review.{start,observe,request_information,complete,reject}`, `assessment.read` | `FinancialReviewTransitionBody` + `Idempotency-Key` | `200 FinancialReviewView` | Enforces maker-checker (`actor != assessment_actor_reference`), CAS revision/digest check, and state machine. |

---

## 6. Additive PostgreSQL Migration & Trigger Blueprint (Deferred to Stage 5B/5C)

- **Dedicated Alembic Namespace**: `backend/alembic_py12.ini`, `backend/migrations_py12/`, version table `py12_alembic_version`, target schema `pre_idr_payer` (never touches `public.*` or `py07_*` / `py08_*` / `py11_*`).
- **Pre-Upgrade Safety Gate**: Verify `public.dispute_case`, `public.dispute_claim`, `public.dispute_line_item`, and `public.organization` already exist and none of the 12 `py12_*` tables exist yet.
- **Database Triggers**:
  - `py12_validate_payer_ownership()`: `BEFORE INSERT OR UPDATE` on `py12_access_grants` and `py12_assessments` verifying `public.dispute_case` has `workflow_side = 'PAYER'`, `organization_type = 'PAYER'`, and `organization_id = NEW.payer_organization_id`.
  - `py12_validate_member()`: `BEFORE INSERT OR UPDATE` on `py12_access_grants` and `py12_scope_members` verifying claim ownership and optional line-item ownership in `public.dispute_claim` / `public.dispute_line_item`.
  - `py12_immutable_row()`: `BEFORE UPDATE OR DELETE` + `BEFORE TRUNCATE` on all immutable tables (`py12_release_records`, `py12_assessments`, `py12_scope_members`, `py12_assessment_pins`, `py12_evaluation_snapshots`, `py12_review_revisions`, `py12_audit_events`, and append-only `py12_idempotency` once `response_snapshot IS NOT NULL`; updates prohibited on finalized `py12_rule_bundles`).
  - `py12_lock_grant_change()` & `py12_no_grant_truncate`: serialize grant writes on `py12_access_grants` under `py12/dispute/<uuid>` advisory lock and forbid `TRUNCATE`.

---

## 7. Required Database Privileges & Stage 5B/5C Isolation Verification

### Least-Privilege Role Separation (Stage 5C Target)
- **`py12_migrator`** (schema migration only, never application runtime): owns `pre_idr_payer.py12_*` objects, triggers, functions, and `py12_alembic_version`; `REFERENCES` + `SELECT` only on `public.organization`, `public.dispute_case`, `public.dispute_claim`, `public.dispute_line_item`.
- **`py12_runtime`** (FastAPI service role, `NOCREATEDB`, `NOSUPERUSER`):
  - `public.*` (`organization`, `dispute_case`, `dispute_claim`, `dispute_line_item`, `claim_adjustment`, `financial_component`, `qpa_calculation`, `qpa_benchmark_match`, `offer`, `open_negotiation`, `idr_submission`, `idr_outcome`, `document`): **`SELECT` ONLY** (`0` write privileges).
  - Immutable `pre_idr_payer.py12_*` tables: **`SELECT, INSERT` ONLY** (plus `UPDATE` restricted to filling NULL `py12_idempotency.response_snapshot` once if two-phase reservation is used).
  - Mutable CAS tables (`py12_assessment_heads`, `py12_reviews`): **`SELECT, INSERT, UPDATE`** (no `DELETE`, no `TRUNCATE`).
  - `py12_access_grants`: **`SELECT` ONLY** for `py12_runtime` (all grant inserts/revocations restricted to **`py12_grant_admin`**).
- **`py12_grant_admin`**: `SELECT, INSERT, UPDATE, DELETE` solely on `pre_idr_payer.py12_access_grants` (protected by `py12_access_grants_lock` trigger) + append `py12_audit_events`.

### Isolated Verification Requirements for Stage 5C
1. Dedicated disposable PostgreSQL 18 cluster (distinct port/data dir/`system_identifier` from shared `healthcare_dispute_db_1`), with explicit fail-closed path, symlink, and approval guards (mirroring `scripts/py11_stage5c_*`).
2. Role separation tests proving `py12_runtime` cannot write `public.*`, cannot `UPDATE`/`DELETE`/`TRUNCATE` immutable `py12_*` rows, and cannot modify `py12_access_grants`.
3. Concurrent CAS conflict (`409`) and maker-checker (`403`) tests against real PostgreSQL `READ COMMITTED` advisory locking, plus offline SQLite migration upgrade/downgrade/drift checks.

---

## 8. Stage 5B Implemented Operational Layer

1. `backend/app/modules/payer_preidr/py12_db.py` — dedicated `settings.py12_database_url` session factory validating `healthcare_dispute_db_1` + fail-closed `503`.
2. `backend/app/modules/payer_preidr/py12_security.py` — `require_py12_subject`, `authorize`, `lock_dispute`, `member_key`, `scope_key`, and grant/payer-org enforcement.
3. `backend/app/modules/payer_preidr/py12_providers.py` — typed `FinancialRuntime`, `FinancialRuntimeProvider`, `FinancialEvidenceProvider`, and `FinancialGrantProvider` protocols.
4. `backend/app/modules/payer_preidr/py12_persistence_service.py` — transactional assessment creation, history/detail reads, review creation, CAS transition execution, idempotency replay, and evidence visibility enforcement.
5. `backend/app/modules/payer_preidr/py12_api.py` + [`main.py`](../../../main.py) mount at `/api/v1/py12`.
6. `backend/alembic_py12.ini` + `backend/migrations_py12/versions/2026xxxx_01_py12_storage.py` + Stage 5B unit/API/offline-migration test suites.

## 9. Stage 5B Security Remediation

- Aggregate canonical `paid_amount` remains a scoped summary, never an invented
  initial-payment event. Missing event evidence keeps event-dependent results
  UNKNOWN/review. Verified event records are supplied only through trusted
  providers and pass the current evidence-visibility gate.
- Every permission in section 5 is required independently, including replay and
  final mutation checks. Unauthorized history requests return concealed 404;
  authorized empty histories return 200 with an empty list.
- `FinancialAssessmentView.review_id` is additive. With `prepare_review=True`,
  its stable UUID is part of the immutable response/digest and retry record.
  Duplicate review creation returns 409 with the authorized existing review ID.
- Stored evaluation snapshots are decoded, replay-validated, checked against
  retained component/assessment digests, and their references reauthorized at
  final review mutation time. Review cannot overwrite financial calculations.
- `PY12AuditEvent.assessment_id` is nullable only for `grant.*` operations with
  no review/revision binding. Financial/review events still require assessments.
  The same twelve-table initial migration is updated because it has never been
  applied to live PostgreSQL. Existing persistent databases must not be silently
  rewritten; migration state reconciliation remains mandatory.
- `py12_grant_service.change_access_grant` is an internal trusted-actor service,
  not a seventh HTTP endpoint. Exact member authorization, GRANT_ADMIN capability,
  maker-checker self-administration denial, CAS and idempotency protect create,
  modify, revoke and explicit expiry reconciliation. The authenticated subject
  must come from the trusted JWT/caller boundary, never a request field.
- Database triggers independently audit every raw grant INSERT/UPDATE/DELETE,
  including administrative changes outside the service. Native PostgreSQL records
  use the database `session_user`, clock timestamp, before/after target state,
  and SHA-256 of a versioned JSON payload. SQLite tests register hashing/UUID
  functions and explicitly identify their unauthenticated database connection.
  Service intent events additionally bind the authenticated application actor,
  canonical scope, before/after digests and operation. These are complementary
  audit sources, not duplicate assessment/review revisions.
- Passive clock expiry remains fail-closed in authorization without a write on
  GET. An authorized `expire` operation records the explicit reconciliation;
  scheduling it is an operational integration, not an inferred financial event.
- All audit rows remain immutable. Future isolated PostgreSQL role provisioning
  must permit the minimal canonical reads needed by invoker ownership checks,
  and audit INSERT for grant administrators. Actual role privileges, trigger
  execution, lock serialization and migration cycling remain Stage 5C checks.

See `docs/PY12_STAGE5B_REMEDIATION.md` for test evidence and remaining boundaries.
