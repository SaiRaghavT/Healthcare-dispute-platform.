# PY-13 Stage 5A — Protected Triage Persistence, Review, Queue & Security Design

> **Status**: Stage 5A architectural design and typed offline contracts only. No HTTP endpoints, operational persistence services, database routing, Alembic migrations, live PostgreSQL operations, or shared `healthcare_dispute_db_1` changes are implemented or executed in Stage 5A. `PRODUCTION_TRIAGE_REGISTRY` and default `PY13Config()` remain empty and inactive.

---

## 1. Operational Persistence Entities (`pre_idr_payer.py13_*`)

Defined declaratively in [`py13_persistence_models.py`](../../../py13_persistence_models.py) (`PY13Base`, schema `pre_idr_payer`). Existing `public.*` tables (`organization`, `dispute_case`, `dispute_claim`, `dispute_line_item`) are read-only foreign-key parents and are never altered, duplicated, or written by PY-13.

| # | Table | Category | Purpose & Key Constraints | Mutability |
|---|---|---|---|---|
| 1 | `py13_access_grants` | Access Control | Dispute-, payer-org-, and claim/line/cycle-scoped grants (`ASSESSOR`, `REVIEWER`, `SUPERVISOR`, `GRANT_ADMIN`) with `member_key`, `policy_reference`, `valid_until`, `active`. Composite PK `(subject_reference, dispute_id, member_key, permission)`. | Trigger-locked under `py13_access_grants_lock` |
| 2 | `py13_rule_bundles` | Governance Store | Persisted versioned `TriageRuleBundle` (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`), unique `bundle_digest`, unique `(bundle_id, version, state, registry_digest)`, jurisdiction/payer scope, and `source_hashes_snapshot`. | Append-only per transition |
| 3 | `py13_release_records` | Governance Release | Authorized `TriageReleaseRecord` attestations FK-bound to `py13_rule_bundles.id` and `bundle_digest`, unique `release_digest`. | Immutable (`INSERT` only) |
| 4 | `py13_assessments` | Triage Assessments | Immutable assessment payload (`response_snapshot`, `explanation_snapshot`), `selection_status`, `tier_status`, `priority_status`, separate `priority` & `handling_tier`, `assessment_digest`, release FK, unique `(id, dispute_id, scope_key)` & `(dispute_id, scope_key, revision)` (`revision > 0`). | Immutable (`INSERT` only) |
| 5 | `py13_scope_members` | Scope Binding | Normalized claim/line/cycle members per assessment (`member_key`), FK-verified against `py13_assessments` and `public.dispute_claim` / `public.dispute_line_item`. | Immutable (`INSERT` only) |
| 6 | `py13_assessment_pins` | Upstream Pins | Verified canonical and upstream `PY-05` / `PY-07` / `PY-08` / `PY-11` / `PY-12` pins (`payload_digest`, `snapshot_digest`, `versions_snapshot`, `valid_until`). | Immutable (`INSERT` only) |
| 7 | `py13_handling_signals` | FR-026 Signals | Verified non-upstream handling-tier signals (`outcome`, `provider`, `service`, `precedent`, `effort`), availability, `source_reference`, `evidence_references_snapshot`, `observed_at`, `valid_until`, `signal_digest`, FK-bound to `py13_assessments`. | Immutable (`INSERT` only) |
| 8 | `py13_evaluation_snapshots` | Audit Snapshot | Complete replayable `TriageEvaluationSnapshot` (`audit_snapshot`, `audit_digest`, all 10 component SHA-256 digests). Unique `audit_digest`. | Immutable (`INSERT` only) |
| 9 | `py13_assessment_heads` | Concurrency Head | Latest revision pointer per `(dispute_id, scope_key)` (`assessment_id`, `assessment_digest`, `revision > 0`) for CAS assessment replacement. | CAS-updated pointer |
| 10 | `py13_reviews` | Human Review | Review state & CAS head (`NOT_REQUIRED`, `PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`), `assessment_actor_reference`, `package_digest`, unique `assessment_id`. | CAS-updated pointer |
| 11 | `py13_review_revisions` | Review History | Append-only `PY13ReviewPackage` snapshots (`(review_id, revision)`), attribution, disposition, rationale, and verified evidence refs. | Immutable (`INSERT` only) |
| 12 | `py13_queue_entries` | Queue & Assignment | Active queue placement and single-owner assignment head (`queue_type` in `STANDARD`, `ESCALATION`, `HUMAN_REVIEW`; `queue_state` in `UNASSIGNED`, `ASSIGNED`, `ESCALATED`, `IN_REVIEW`, `COMPLETED`, `CLOSED`), storing `priority` & `handling_tier` strictly separately, unique `assessment_id`, `revision >= 0`, `assigned_to_reference`, `package_digest`. | CAS-updated pointer |
| 13 | `py13_queue_revisions` | Queue History | Append-only `PY13QueuePackage` transitions (`(queue_entry_id, revision)`), recording `ENQUEUE`/`ASSIGN`/`REASSIGN`/`ESCALATE`/`START_REVIEW`/`COMPLETE`/`CLOSE`, assignee, actor, rationale, and verified evidence refs. | Immutable (`INSERT` only) |
| 14 | `py13_audit_events` | Audit Ledger | Append-only audit events across assessment, review, queue/assignment, and `grant.*` events (`payload_snapshot`, `payload_digest`). `assessment_id` nullable strictly for `grant.*` events. | Immutable (`INSERT` only) |
| 15 | `py13_idempotency` | Retry Guard | Per `(actor_reference, operation, request_key)` `request_digest` & cached response snapshot within `dispute_id`. | Insert-once / immutable after completion |

Canonical claims, lines, QPA findings, eligibility assessments, deadline milestones, batch proposals, and financial calculations remain in their authoritative tables/views (`public.*`, `py05_*`, `py07_*`, `py08_*`, `py11_*`, `py12_*`) and are referenced solely via canonical IDs and verified `py13_assessment_pins`.

---

## 2. Protected API Contracts (`/api/v1/py13/...`)

Typed request/response models are defined in [`py13_api_schemas.py`](../../../py13_api_schemas.py). Routers are deferred to Stage 5B.

| Method & Path | Required Permission(s) | Request Envelope | Response Envelope | Key Invariants |
|---|---|---|---|---|
| `POST /api/v1/py13/disputes/{dispute_id}/assessments` | `assessment.execute`, `assessment.read` (+ `review.create`, `review.read` if `prepare_review`; + `queue.enqueue`, `queue.read` if `enqueue`) | `AssessTriageBody` + `Idempotency-Key` | `201 TriageAssessmentView` | Server loads canonical records, upstream pins, `PRODUCTION_TRIAGE_REGISTRY` (empty by default), release records, and `TriageHandlingInputs`. HTTP never supplies rule bundles, priorities, or tiers. |
| `GET /api/v1/py13/disputes/{dispute_id}/assessments` | `assessment.read` | `offset >= 0`, `limit in [1, 100]` | `200 list[TriageAssessmentView]` | Grant- and payer-org-scoped; unauthorized disputes return concealed `404`. |
| `GET /api/v1/py13/assessments/{assessment_id}` | `assessment.read` | Path `UUID` | `200 TriageAssessmentView` | Verifies stored evaluation snapshot digest & current evidence visibility before returning (`404` if unauthorized). |
| `POST /api/v1/py13/assessments/{assessment_id}/reviews` | `review.create`, `review.read`, `assessment.read` | `CreateTriageReviewBody` + `Idempotency-Key` | `201 TriageReviewView` | Requires current assessment head (`409` if superseded) and verified `expected_assessment_digest`. |
| `GET /api/v1/py13/reviews/{review_id}` | `review.read`, `assessment.read` | Path `UUID` | `200 TriageReviewView` | Revalidates full `PY13ReviewRevision` chain before returning (`404` if unauthorized). |
| `POST /api/v1/py13/reviews/{review_id}/transitions` | `review.{start,observe,request_information,complete,reject}`, `assessment.read` | `TriageReviewTransitionBody` + `Idempotency-Key` | `200 TriageReviewView` | Enforces maker-checker (`actor != assessment_actor_reference`), CAS revision/digest, and evidence revalidation. |
| `GET /api/v1/py13/disputes/{dispute_id}/queues` | `queue.read` | `TriageQueueQueryParams` (`queue_type`, `queue_state`, `assigned_to_reference`, `priority`, `handling_tier`, `offset`, `limit`) | `200 list[TriageQueueView]` | Returns dispute- & grant-scoped queue entries (`404` if dispute unauthorized). Filterable separately by urgency `priority` or operational `handling_tier`. |
| `POST /api/v1/py13/queues/{queue_entry_id}/transitions` | `queue.assign` \| `queue.reassign` \| `queue.escalate` \| `queue.start_review` \| `queue.complete` \| `queue.close`, `queue.read`, `assessment.read` | `TriageQueueTransitionBody` + `Idempotency-Key` | `200 TriageQueueView` | Enforces CAS `(expected_revision, expected_package_digest, assessment_digest)`, single active assignee, target grant validation, and governed routing checks. |
| `GET /api/v1/py13/disputes/{dispute_id}/audit-events` | `audit.read` | `offset >= 0`, `limit in [1, 100]`, optional `assessment_id` filter | `200 list[TriageAuditEventView]` | Append-only audit projection (`404` if unauthorized). Verifies `payload_digest` integrity. |

All response envelopes assert `is_financial_decision=False`, `is_settlement_authorization=False`, `is_legal_determination=False`, `is_filing_authorization=False`, and `is_payment_authorization=False`.

---

## 3. Authorization & Role/Permission Matrix

1. **Verified JWT Identity (`require_py13_subject`)**: Reuses `require_py07_subject` fail-closed JWT checks (`RS256` >= 2048-bit or `HS256` >= 32-byte, HTTPS `iss`, strict `aud`/`exp`/`iat`/`sub`/`kid`, rejection of `jku`/`jwk`/`x5u`/`crit`). Client request bodies never supply actor identity, grant policy, priority, or handling tier.
2. **Payer Organization & Dispute Isolation**:
   - Canonical `public.dispute_case` must satisfy `workflow_side == 'PAYER'`, `organization_type == 'PAYER'`, and `organization_id == grant.payer_organization_id`.
   - Every requested claim/line/cycle `member_key` must hold an active (`active == True`, `valid_until > now`, nonblank `policy_reference`) grant matching `subject_reference`, `dispute_id`, `payer_organization_id`, and `permission in PY13_ROLE_PERMISSIONS[role]`.
   - Unauthorized `GET` operations return concealed `404` so cross-tenant dispute, assessment, queue, review, or audit IDs cannot be enumerated.
   - Evidence references (canonical UUID `document_id`s and `evidence_verifier` checks) are revalidated at assessment creation, review transitions, queue assignment/escalation transitions, and idempotent replay; `ORGANIZATION_PRIVATE` opposing-party documents fail closed (`403`).

| Role | Assessment Permissions | Review Permissions | Queue & Assignment Permissions | Audit & Grant Permissions |
|---|---|---|---|---|
| `ASSESSOR` | `assessment.execute`, `assessment.read` | `review.create`, `review.read` | `queue.read`, `queue.enqueue` | — |
| `REVIEWER` | `assessment.read` | `review.create`, `review.read`, `review.start`, `review.observe`, `review.request_information`, `review.complete` | `queue.read`, `queue.start_review`, `queue.complete` | — |
| `SUPERVISOR` | `assessment.execute`, `assessment.read` | `review.create`, `review.read`, `review.start`, `review.observe`, `review.request_information`, `review.complete`, `review.reject` | `queue.read`, `queue.enqueue`, `queue.assign`, `queue.reassign`, `queue.escalate`, `queue.start_review`, `queue.complete`, `queue.close` | `audit.read` |
| `GRANT_ADMIN` | — | — | — | `grant.provision`, `grant.revoke`, `grant.list`, `audit.read` |

### Maker-Checker Segregation
- **Human Review**: Any transition in `review_service.py` requires `actor_reference != assessment_actor_reference` (`maker_checker_violation`). `REJECT` and audit inspection require `SUPERVISOR` (never the assessment author).
- **Queue Self-Assignment / Reassignment**: Assigning/reassigning operational work requires `SUPERVISOR` (`queue.assign` / `queue.reassign`), and the target `assignee_reference` must independently hold an active `PY13AccessGrant` (`queue.read`) on the exact dispute/claim/line scope before assignment succeeds (prevents cross-payer or ungranted assignment).
- **Grant Administration**: `GRANT_ADMIN` cannot execute assessments, approve/reject human reviews, assign triage work, or self-administer grants for disputes without dual/internal maker-checker enforcement (`py12_grant_service` pattern).

---

## 4. Human-Review Lifecycle (`review_schemas.py`, `review_service.py`)

- **States**: `NOT_REQUIRED`, `PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`.
  - When `assessment.human_review_required is True` (always true when blocked, unconfigured, missing facts, upstream flags present, or conflict detected), review creation initializes in `PENDING` (`NOT_REQUIRED` is rejected).
- **Legal State Transitions**:
  - `START`: `PENDING -> IN_REVIEW`
  - `OBSERVE`: `IN_REVIEW -> IN_REVIEW`
  - `REQUEST_INFORMATION`: `IN_REVIEW -> PENDING` (blocks completion pending updated facts / reassessment)
  - `COMPLETE`: `IN_REVIEW -> COMPLETED` (requires final disposition in `{REVIEW_RECORDED, ACKNOWLEDGED, ESCALATED, REASSESSMENT_REQUIRED}`)
  - `REJECT`: `PENDING | IN_REVIEW -> REJECTED` (requires `REJECTED` disposition, nonblank rationale, and verified evidence refs)
  - Terminal states (`COMPLETED`, `REJECTED`, `NOT_REQUIRED`) reject further transitions (`invalid_transition`).
- **Invariants**: Append-only `PY13ReviewEvent` revisions with monotonic UTC timestamps, CAS `(expected_revision, expected_package_digest, assessment_digest)`, tamper-evident SHA-256 `package_digest`, non-duplicate verified `evidence_references`, and **non-overwrite** (review never changes historical `priority`, `overall_score`, `handling_tier`, or `TriageEvaluationSnapshot`).

---

## 5. Queue & Assignment Workflow (`queue_schemas.py`, `queue_service.py`)

- **Priority vs Handling-Tier Separation**: `PY13QueuePackage` and `py13_queue_entries` keep (`priority`, `priority_status`) and (`handling_tier`, `tier_status`) as independent fields. A case may be `LOW` priority with `TIER_1` handling or `HIGH` priority with `TIER_3` handling, or hold `priority=None, handling_tier=None` when blocked/unconfigured.
- **No Invented Queue Ownership, Staffing, or Thresholds**: Queue types (`STANDARD`, `ESCALATION`, `HUMAN_REVIEW`) depend strictly on explicit governed result flags (`assessment.escalation_required`, `assessment.human_review_required`, and approved `TriageRuleBundle` policy lineage when configured). Stage 5A/5B **never** hardcodes payer team names, SLA timers, auto-assignment load balancers, or staffing rosters; assignments and reassignments require explicit authorized caller actions bound to verified assignee grants.
- **Confirmed Overdue / Blocked Routing**: When bundle selection or tier assignment fails closed (`UNKNOWN`/`CONFLICT`) while verified PY-08 reports `OVERDUE`, `assessment.escalation_required` remains `True`, routing the item into `ESCALATION` (without priority score or handling tier). Otherwise unconfigured/incomplete assessments requiring review route to `HUMAN_REVIEW`.
- **Single-Queue / Single-Assignee Uniqueness**: `py13_queue_entries` enforces `UNIQUE(assessment_id)`, preventing duplicate active queue entries or duplicate active assignees for one assessment.
- **Queue State Transitions**:
  - Initial `revision=0`: `ESCALATED` (if `escalation_required` -> `ESCALATION` queue) or `UNASSIGNED` (`HUMAN_REVIEW` if `human_review_required`, else `STANDARD`), `assigned_to_reference=None`.
  - `ASSIGN`: `UNASSIGNED | ESCALATED -> ASSIGNED` (requires `assigned_to_reference is None`, valid `target_assignee_reference` with verified dispute grant, CAS check; rejects duplicate active assignment with `already_assigned`).
  - `REASSIGN`: `ASSIGNED | IN_REVIEW | ESCALATED -> ASSIGNED` (requires `assigned_to_reference is not None`, `target_assignee_reference != assigned_to_reference`, nonblank rationale, verified target grant).
  - `ESCALATE`: `UNASSIGNED | ASSIGNED | IN_REVIEW -> ESCALATED` (sets `queue_type=ESCALATION`, optional target supervisor/assignee, preserves assignment uniqueness, requires rationale + verified evidence).
  - `START_REVIEW`: `UNASSIGNED | ASSIGNED | ESCALATED -> IN_REVIEW` (requires assignee match if already assigned, or authenticated reviewer taking ownership when unassigned/escalated).
  - `COMPLETE`: `ASSIGNED | IN_REVIEW -> COMPLETED` (terminal for active assignment; clears active work status with verified rationale/evidence).
  - `CLOSE`: `UNASSIGNED | ASSIGNED | ESCALATED | COMPLETED -> CLOSED` (terminal, clears `assigned_to_reference=None`).

---

## 6. Transactional Guarantees & Concurrency

1. **Dispute Advisory Locks**: Every mutating operation runs in one ACID transaction acquiring `pg_advisory_xact_lock(hashtextextended('py13/dispute/' || dispute_id, 0))` under `READ COMMITTED` with `SET LOCAL lock_timeout = '5s'` (after verifying `py13_access_grants_lock` trigger integrity) in PostgreSQL, or `BEGIN IMMEDIATE` in SQLite.
2. **Idempotency**: Mutating operations require `Idempotency-Key` (`<= 128` chars), persisted in `py13_idempotency` keyed by `(actor_reference, operation, request_key)` with canonical SHA-256 `request_digest`. Divergent bodies fail (`409 idempotency_conflict`); valid replays verify stored snapshot digests and re-check current grants and evidence visibility.
3. **Optimistic CAS**:
   - Assessment replacement checks `(expected_head_revision, expected_head_digest)` against `py13_assessment_heads`.
   - Review transitions check `(expected_revision, expected_package_digest, assessment_digest)`.
   - Queue/assignment transitions check `(expected_revision, expected_package_digest, assessment_digest)`.
4. **Immutable Ledgers & Rollback**: Failed governance checks, digest verification errors, maker-checker denials, evidence revocations, or CAS mismatches roll back the entire transaction cleanly with zero partial rows.

---

## 7. Migration & Least-Privilege Strategy (Deferred to Stage 5B/5C)

- **Dedicated Alembic Namespace**: `backend/alembic_py13.ini`, `backend/migrations_py13/`, version table `py13_alembic_version`, target schema `pre_idr_payer` (`0` alterations to `public.*` or `py07`/`py08`/`py11`/`py12`).
- **Pre-Upgrade Guard**: Confirm `public.organization`, `public.dispute_case`, `public.dispute_claim`, `public.dispute_line_item` exist and no `pre_idr_payer.py13_*` objects exist.
- **Database Triggers**:
  - `py13_validate_payer_ownership()`: enforces `workflow_side='PAYER'`, `organization_type='PAYER'`, `organization_id=NEW.payer_organization_id` on `py13_access_grants`, `py13_assessments`, `py13_reviews`, `py13_queue_entries`.
  - `py13_validate_member()`: validates `(claim_id, dispute_id)` and optional `(line_id, dispute_id)` against canonical parents on `py13_access_grants` and `py13_scope_members`.
  - `py13_immutable_row()`: rejects `UPDATE`/`DELETE`/`TRUNCATE` on `py13_release_records`, `py13_assessments`, `py13_scope_members`, `py13_assessment_pins`, `py13_handling_signals`, `py13_evaluation_snapshots`, `py13_review_revisions`, `py13_queue_revisions`, `py13_audit_events`, finalized `py13_rule_bundles`, and completed `py13_idempotency`.
  - `py13_lock_grant_change()`: serializes `py13_access_grants` writes under `py13/dispute/<uuid>` advisory lock and rejects `TRUNCATE`.
- **Least-Privilege Roles**:
  - `py13_migrator`: DDL/trigger ownership on `pre_idr_payer.py13_*`, `SELECT` + `REFERENCES` on canonical parents only.
  - `py13_runtime`: `SELECT` only on `public.*` and `py13_access_grants`; `SELECT, INSERT` on immutable `py13_*` tables; `SELECT, INSERT, UPDATE` only on CAS head tables (`py13_assessment_heads`, `py13_reviews`, `py13_queue_entries`, plus response fill on `py13_idempotency`); zero `DELETE`/`TRUNCATE`/DDL.
  - `py13_grant_admin`: `SELECT, INSERT, UPDATE, DELETE` solely on `py13_access_grants` + `INSERT` on `py13_audit_events`.

---

## 8. Preservation Guarantees, Stage 5B Backlog & Stage 5C Plan

### Preserved Contracts
`run_py13`, `run_scoped_py13`, `run_governed_py13`, `verify_triage_evaluation_replay`, downstream `py15_negotiation_strategy` / `py16_idr_readiness`, and `graph/orchestrator.py` remain unchanged in Stage 5A.

### Stage 5B Backlog (Next Stage)
1. Implement `py13_db.py` (`settings.py13_database_url`, fail-closed session factory refusing implicit shared DB mutations).
2. Implement `py13_security.py` (`require_py13_subject`, `authorize`, `lock_dispute`, `member_key`, `scope_key`).
3. Implement `py13_providers.py` (`TriageRuntimeProvider`, `TriageEvidenceProvider`, `TriageGrantProvider`, `TriageAssigneeProvider`).
4. Implement `py13_grant_service.py` & `py13_persistence_service.py` (transactional assessment, review, queue/assignment, audit, and idempotency operations).
5. Implement `py13_api.py` routes and mount `/api/v1/py13` in `main.py` behind verified JWT auth.
6. Create `backend/alembic_py13.ini` and `backend/migrations_py13/versions/...` (offline DDL + SQLite upgrade/downgrade verification only).
7. Add Stage 5B unit, protected API `TestClient`, end-to-end (with downstream PY-15/PY-16), and offline migration test suites.

### Stage 5C Isolated PostgreSQL Verification Plan (Future Approved Execution Only)
1. Disposable PostgreSQL 18 cluster isolated by port, data directory, and `system_identifier` from `healthcare_dispute_db_1`, gated by operator approval & live cluster identity checks (`py11_stage5c_*` pattern).
2. Alembic upgrade/downgrade/re-upgrade validation under `py13_migrator`.
3. Privilege boundary verification (`py13_runtime` denied `UPDATE`/`DELETE`/`TRUNCATE` on immutable tables and denied writes on `public.*` / `py13_access_grants`).
4. Real `READ COMMITTED` advisory-lock concurrency tests for assessment head CAS (`409`), duplicate active assignment rejection (`409`), review CAS/maker-checker (`403`/`409`), and trigger enforcement.
