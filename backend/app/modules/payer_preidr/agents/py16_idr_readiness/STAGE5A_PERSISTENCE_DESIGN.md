# PY-16 Stage 5A — Operational Persistence, Review, Queue & Handoff Design

The protected PY-16 service records governed IDR readiness evaluations, verified evidence bindings, independent human reviews, corrective actions, reassessments, escalation routing, and non-authorizing downstream handoff preparation. It never submits IDR filings, authorizes payments or settlements, or bypasses maker-checker controls. `PRODUCTION_READINESS_REGISTRY` remains empty (`py16-empty-production-v1`), and legacy `run_py16` and `orchestrator.py` remain unchanged in Stage 5A.

## Ownership and `pre_idr_payer.py16_*` Persistence Tables ([py16_persistence_models.py](../../../py16_persistence_models.py))

Existing `public.*` canonical tables and PY-05..PY-15 operational tables remain isolated; canonical parents are read-only (`SELECT` only).

| Table | Mutability | Responsibility |
| --- | --- | --- |
| `pre_idr_payer.py16_access_grants` | Scoped mutable grant state (advisory lock) | Subject, payer, dispute, exact claim/line/cycle member key, role, permission, expiry, active flag |
| `pre_idr_payer.py16_grant_audit_events` | Immutable | Append-only grant issuance/revocation/expiry audit log |
| `pre_idr_payer.py16_policy_bundles` | Immutable | Reviewed and versioned `ReadinessPolicyBundle` snapshots and source hashes |
| `pre_idr_payer.py16_release_records` | Immutable | Independent release records bound to `py16_policy_bundles.digest` |
| `pre_idr_payer.py16_assessments` | Immutable | Governed readiness evaluation, provenance, handling tier, `is_submission_authorization IS FALSE`, digests |
| `pre_idr_payer.py16_scope_members` | Immutable | Composite canonical FKs to claim, line, dispute, and negotiation cycle |
| `pre_idr_payer.py16_source_pins` | Immutable | Bound pin snapshots for `PY-05`, `PY-07`, `PY-08`, `PY-11`, `PY-12`, `PY-13`, `PY-15`, `PY-15-HISTORY` |
| `pre_idr_payer.py16_evaluation_snapshots` | Immutable | Replayable `ReadinessEvaluationSnapshot` records bound to each assessment |
| `pre_idr_payer.py16_assessment_heads` | CAS head only | Current `assessment_id`, `revision`, `digest`, and `reassessment_pending` per `(dispute_id, scope_key)` |
| `pre_idr_payer.py16_evidence_records` | Immutable | Required/attached canonical evidence bindings, verification metadata, digests |
| `pre_idr_payer.py16_review_packages` | CAS head only | Active review package state (`PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`, `REASSESSMENT_REQUIRED`), revision, digest |
| `pre_idr_payer.py16_review_events` | Immutable hash chain | Ordered review transitions (`START`, `OBSERVE`, `REQUEST_INFORMATION`, `REQUEST_REASSESSMENT`, `COMPLETE`, `REJECT`) |
| `pre_idr_payer.py16_readiness_blockers` | Immutable | Finding/blocker snapshots per dimension (`FAIL`, `CONFLICT`, `UNKNOWN`, `REQUIRES_REVIEW`) |
| `pre_idr_payer.py16_corrective_actions` | Immutable | Authenticated corrective action records bound to blocker, assessment, and verified evidence |
| `pre_idr_payer.py16_reassessment_events` | Immutable | Reassessment requests & completed chains linking prior assessment/review -> new revision |
| `pre_idr_payer.py16_escalation_queues` | CAS head only | Queue routing (`STANDARD`, `HUMAN_REVIEW`, `ESCALATION`, `REASSESSMENT`), state, single assignee |
| `pre_idr_payer.py16_escalation_queue_events` | Immutable hash chain | Ordered queue assignment/escalation/completion events |
| `pre_idr_payer.py16_handoff_records` | Immutable | Downstream handoff package with `is_submission_authorization IS FALSE` and all upstream/policy/review bindings |
| `pre_idr_payer.py16_idempotency` | Immutable | Actor + scope + `Idempotency-Key` + operation + request/response digests |
| `pre_idr_payer.py16_audit_events` | Immutable | Actor/operation/resource audit snapshots readable only by authorized `audit.read` principals |

## Authentication, Authorization & Maker-Checker Controls

- Dedicated PY-16 database configuration in Stage 5B (fail-closed if unset; zero fallback to shared PY-07..PY-15 DB sessions).
- Verified JWT principal only (`iss`, `aud`, pinned algorithm/key); JWT claims confer no direct permissions.
- All operations require active `pre_idr_payer.py16_access_grants` covering canonical `payer_organization_id`, `dispute_id`, every exact member (`claim_id`, `line_id`, `cycle_id`), required permission, and `valid_until > now`. Cross-payer/unauthorized access returns concealed `404`.
- **Roles (`PY16_ROLE_PERMISSIONS` in [py16_api_schemas.py](../../../py16_api_schemas.py)):**
  - `GRANT_ADMIN`: `grant.manage`, `audit.read` only (cannot execute readiness assessments, review decisions, queue mutations, or handoffs).
  - `ASSESSOR`: execute assessments, read assessments/findings/queues/histories, record corrective actions, request reassessment, prepare handoffs; cannot review or approve assessments.
  - `REVIEWER`: read assessments/findings/histories, create/transition/complete human reviews, record corrective actions, request reassessment, manage queues; cannot execute assessments or grant access.
  - `SUPERVISOR`: combined oversight and audit read, subject to strict per-assessment maker-checker separation.
- **Maker-Checker:** Assessment creator (`assessment_actor_reference`) is blocked from starting, observing, requesting info on, completing, or rejecting any human review or review queue on that assessment revision.
- **No Stale Approvals & Evidence Revalidation:** Approvals bind exact `(assessment_id, assessment_revision, assessment_digest)` matching `py16_assessment_heads`. Re-running reassessment moves prior review packages to `REASSESSMENT_REQUIRED`. Before `COMPLETE`, both review-event evidence and all assessment verified evidence references must pass fresh `evidence_verifier` authorization.

## Review, Queue & Downstream Handoff Lifecycles

- **Review State Machine ([review_schemas.py](review_schemas.py), [review_service.py](review_service.py)):**
  - Initial state: `PENDING` (no implicit auto-completion).
  - `START`: `PENDING` → `IN_REVIEW` (`REVIEWER`/`SUPERVISOR`, non-creator)
  - `OBSERVE`: `IN_REVIEW` → `IN_REVIEW` (`REVIEWER`/`SUPERVISOR`, non-creator)
  - `REQUEST_INFORMATION`: `IN_REVIEW` → `PENDING` (`REVIEWER`/`SUPERVISOR`, non-creator)
  - `COMPLETE`: `IN_REVIEW` → `COMPLETED` (`REVIEWER`/`SUPERVISOR`, non-creator, fresh evidence check, requires no unresolved blockers for `APPROVED_FOR_HANDOFF`)
  - `REJECT`: `PENDING | IN_REVIEW` → `REJECTED` (terminal; `REVIEWER`/`SUPERVISOR`, non-creator)
  - `REQUEST_REASSESSMENT`: `PENDING | IN_REVIEW | COMPLETED` → `REASSESSMENT_REQUIRED` (invalidates prior review approval for downstream handoff)
- **Downstream Handoff Preparation ([handoff_schemas.py](handoff_schemas.py), [handoff_service.py](handoff_service.py)):**
  - Preparation is **not filing** (`is_submission_authorization=False`, `is_filing_authorization=False`, `is_legal_determination=False`, `is_payment_authorization=False`).
  - Requires `audit.status == "SELECTED"`, `scoped.status == "READY"`, `overall_status` in `{READY_FOR_NEXT_STAGE, READY_FOR_HUMAN_REVIEW}`, current head revision/digest match, zero pending reassessments or open blockers, `COMPLETED` review with `APPROVED_FOR_HANDOFF` by an independent reviewer, active grants, fresh `policy_verifier` / `provider_verifier` / `evidence_verifier` confirmation, and bindings for canonical scope/cycle plus all eight upstream pins (`PY-05`, `PY-07`, `PY-08`, `PY-11`, `PY-12`, `PY-13`, `PY-15`, `PY-15-HISTORY`).

## Protected API Contracts (`/api/v1/py16`, Deferred to Stage 5B)

All client request/response bodies use strict `extra="forbid"` models in [py16_api_schemas.py](../../../py16_api_schemas.py); mutations require `Idempotency-Key` and return `409 Conflict` on payload/key divergence or CAS mismatch.

- `POST /api/v1/py16/disputes/{dispute_id}/assessments` & `GET /assessments/{assessment_id}`
- `GET /api/v1/py16/assessments/{assessment_id}/findings`
- `POST /api/v1/py16/disputes/{dispute_id}/reviews` & `POST /reviews/{review_id}/transitions`
- `POST /api/v1/py16/assessments/{assessment_id}/corrective-actions`
- `POST /api/v1/py16/disputes/{dispute_id}/reassessments`
- `GET /api/v1/py16/disputes/{dispute_id}/history`
- `GET /api/v1/py16/disputes/{dispute_id}/queues` & `POST /queues/{queue_entry_id}/transitions`
- `POST /api/v1/py16/disputes/{dispute_id}/handoffs`
- `GET /api/v1/py16/disputes/{dispute_id}/audit-events`

## Transaction Protocol, Concurrency & Data Integrity

1. Authenticate caller, derive canonical scope/payer (`SELECT` only), and lock dispute (`BEGIN IMMEDIATE` on SQLite; PostgreSQL read committed + grant-lock trigger + advisory transaction lock namespace in Stage 5B).
2. Reverify active `py16_access_grants` across all claims/lines/cycles, current canonical ownership, upstream providers/pins, policy bundle release, and evidence visibility.
3. Validate `Idempotency-Key` against `(subject, scope_key, key)` (replay if exact match and currently authorized; `409` on divergent request digest).
4. Enforce optimistic CAS `(revision, digest)` on head tables (`py16_assessment_heads`, `py16_review_packages`, `py16_escalation_queues`).
5. Write append-only immutable records (`assessments`, `review_events`, `corrective_actions`, `reassessment_events`, `handoff_records`, `audit_events`, `idempotency`), update CAS head conditionally, recheck grants/evidence prior to commit, and atomically roll back on any failure.
6. Database triggers in Stage 5B reject `UPDATE`, `DELETE`, and PostgreSQL `TRUNCATE` on all tables in `IMMUTABLE_TABLES`.
