# PY-16 Development Handoff

Branch: `feature/pre-idr-payer-engine` | Verification Date: `2026-12-03` | Git HEAD: `5ceb757f0aa0bcb4540d1d8b96a6c1cb4dbe7b0a`

**Development Decision:** **GO** (PY-16 Stages 1–6 implemented and verified offline; Stage 5C deferred)
**Production Deployment Decision:** **NO-GO** (`PRODUCTION_READINESS_REGISTRY` inactive/empty; Stage 5C live PostgreSQL, external runtime/provider wiring, and business/regulatory policy approvals remain prerequisite)

---

## 1. Completed Stages and Functions

Legacy `run_py16` (`backend/app/modules/payer_preidr/agents/py16_idr_readiness/agent.py`) and `backend/app/modules/payer_preidr/graph/orchestrator.py` preserve their existing unprivileged contracts. Additive verified Stages 1–6 deliver:

- **Stage 1 & 2 — Safety Remediation (`schemas.py`, `service.py`, `graph.py`):**
  - Enforces strict typing (`PY16Request`, `PY16Config`, `ReadinessRule`, `PY16Response`), timezone-aware timestamps, duplicate/future approval checks, all-nine mandatory readiness dimensions (`ELIGIBILITY`, `NEGOTIATION`, `DEADLINE`, `QPA`, `BATCHING`, `FINANCIAL`, `TRIAGE`, `EVIDENCE`, `APPROVAL`) in default rules, worst-case aggregation precedence (`CONFLICT` > `FAIL` > `UNKNOWN` > `REQUIRES_REVIEW`), and explicit `is_submission_authorization=False` / `is_legal_determination=False`.
- **Stage 3 — Canonical Ownership & Trusted Upstream Integration (`integration_schemas.py`, `canonical_adapter.py`, `upstream_adapter.py`, `scoped_integration.py`):**
  - `run_scoped_py16`: performs `SELECT`-only canonical verification of active payer organization, payer-owned dispute, claim/line/cycle scope, and opposing provider; validates all eight typed upstream envelopes/pins (`PY-05`, `PY-07`, `PY-08`, `PY-11`, `PY-12`, `PY-13`, `PY-15`, `PY-15-HISTORY`), evidence ACL visibility, hash-chained `PY-15-HISTORY` outcome records (`COMPLETE_TERMINAL` `UNRESOLVED` vs human-review/missing/conflict), and `ReadinessApplicabilityInputs` without executing exemptions.
- **Stage 4 — Governed Readiness Policies & Exemptions (`governance_schemas.py`, `governance_service.py`):**
  - `transition_readiness_bundle` & `run_governed_py16`: manages `DRAFT` → `PENDING_APPROVAL` → `APPROVED` → `RETIRED` policy bundles with independent owner/approver/releaser, HTTPS + SHA-256 archived source citations, effective dates in `governing_timezone`, payer/tier/scope/pathway matching, supersession/no-auto-rollback, ambiguity fail-closed (`CONFLICT`), and `MANDATORY_SAFETY_DIMENSIONS` (`eligibility`, `deadline`, `evidence`, `approval`) non-exemptability.
  - Non-mandatory exemptions (`DimensionExemptionRule`) evaluate strictly over verified Stage 3 `ReadinessApplicabilityInputs`, never mask underlying `FAIL`/`CONFLICT`, and produce SHA-256 replayable `ReadinessEvaluationSnapshot` records (`verify_readiness_evaluation_replay`).
  - `PRODUCTION_READINESS_REGISTRY` remains empty (`version="py16-empty-production-v1"`, `bundles=()`).
- **Stage 5A — Review, Escalation Queue, Reassessment & Handoff Contracts (`review_schemas.py`, `review_service.py`, `queue_schemas.py`, `queue_service.py`, `handoff_schemas.py`, `handoff_service.py`, `py16_persistence_models.py`, `py16_api_schemas.py`, `STAGE5A_PERSISTENCE_DESIGN.md`):**
  - Review lifecycle (`PENDING`, `IN_REVIEW`, `COMPLETED`, `REJECTED`, `REASSESSMENT_REQUIRED`), blocker extraction (`extract_py16_blockers` for `FAIL`/`CONFLICT`/`UNKNOWN`), corrective actions (`build_py16_corrective_action`), reassessment invalidation (`build_py16_reassessment_event`), escalation queues (`create_py16_queue_package`, `apply_py16_queue_transition`), and non-authorizing downstream handoff preparation (`prepare_py16_downstream_handoff`).
- **Stage 5B — Protected Operational API, Security, Persistence & Migrations (`py16_db.py`, `py16_security.py`, `py16_providers.py`, `py16_persistence_service.py`, `py16_api.py`, `alembic_py16.ini`, `migrations_py16/env.py`, `20261203_01_py16_storage.py`, `config.py`, `main.py`):**
  - Dedicated fail-closed `get_py16_db` session dependency, JWT identity + exact payer/dispute/claim/line/cycle grants (`PY16_ROLE_PERMISSIONS`), dispute locking (`BEGIN IMMEDIATE` SQLite / `READ COMMITTED` + advisory lock PostgreSQL), atomic transactional persistence with commit-boundary reauthorization, and 20 `pre_idr_payer.py16_*` tables.
- **Stage 6 — End-to-End Verification (`backend/tests/test_py16_end_to_end.py`):**
  - Verified canonical payer dispute → `PY-05..PY-15` → `PY-16` governed readiness → persistence → blocker/corrective action → reassessment → independent human review → escalation queues → non-authorizing downstream handoff → immutable audit & history retrieval.

---

## 2. Protected API Endpoints & Storage Structure

Mounted under `/api/v1/py16` ([main.py](file:///C:/Users/i-mamatha.yellaboina/OneDrive%20-%20Feuji%20Software%20Solutions%20Pvt%20Ltd/Desktop/PreIDR_CRM%20Dispute/backend/app/modules/payer_preidr/main.py), [py16_api.py](file:///C:/Users/i-mamatha.yellaboina/OneDrive%20-%20Feuji%20Software%20Solutions%20Pvt%20Ltd/Desktop/PreIDR_CRM%20Dispute/backend/app/modules/payer_preidr/py16_api.py)):

- `POST /disputes/{dispute_id}/assessments` · `GET /disputes/{dispute_id}/assessments` · `GET /assessments/{assessment_id}`
- `GET /assessments/{assessment_id}/findings`
- `POST /disputes/{dispute_id}/reviews` · `POST /reviews/{review_id}/transitions`
- `POST /assessments/{assessment_id}/corrective-actions`
- `POST /disputes/{dispute_id}/reassessments`
- `GET /disputes/{dispute_id}/history`
- `POST /disputes/{dispute_id}/queues` · `GET /disputes/{dispute_id}/queues` · `POST /queues/{queue_entry_id}/transitions`
- `POST /disputes/{dispute_id}/handoffs`
- `GET /disputes/{dispute_id}/audit-events`

**20 Additive `pre_idr_payer.py16_*` Tables (`py16_persistence_models.py`):**
- **16 Immutable (`IMMUTABLE_TABLES`):** `py16_grant_audit_events`, `py16_policy_bundles`, `py16_release_records`, `py16_assessments`, `py16_scope_members`, `py16_source_pins`, `py16_evaluation_snapshots`, `py16_evidence_records`, `py16_review_events`, `py16_readiness_blockers`, `py16_corrective_actions`, `py16_reassessment_events`, `py16_escalation_queue_events`, `py16_handoff_records`, `py16_idempotency`, `py16_audit_events`.
- **4 Controlled Mutable Head/Grant Tables (`MUTABLE_HEAD_TABLES`):** `py16_access_grants`, `py16_assessment_heads`, `py16_review_packages`, `py16_escalation_queues`.
- Both `py16_assessments` (`ck_py16_assessment_no_auto_submit`) and `py16_handoff_records` (`ck_py16_handoff_no_auto_submit`) enforce `is_submission_authorization IS FALSE`.

---

## 3. Verified Security & Review Controls

- **Fail-Closed Identity & DB:** Unset/untrusted `settings.py16_database_url` fails closed (`503 py16_database_unavailable`). Missing/expired/invalid JWTs return `401`. Cross-payer, inactive organization, wrong claim/line/cycle, or ungranted requests return concealed `404`.
- **Role Segregation & Maker-Checker:** Roles derive strictly from `PY16AccessGrant` rows (`GRANT_ADMIN`, `ASSESSOR`, `REVIEWER`, `SUPERVISOR`). Assessment creator is blocked (`403 maker_checker_violation`) from starting/observing/completing/rejecting reviews and from `HUMAN_REVIEW` queue assignments even if holding `SUPERVISOR` privileges.
- **CAS, Idempotency & Rollback:** Head mutations check paired `(expected_revision, expected_digest)`. Reassessment invalidates prior open or `COMPLETED` reviews into `REASSESSMENT_REQUIRED` and sets `reassessment_pending=True`. Actor-scoped idempotency replays matching requests and rejects divergent payloads (`409 idempotency_conflict`). Post-evaluation evidence/grant/policy/provider revocation rolls back transactions with zero partial rows.
- **Downstream Handoff Guard:** Requires `SELECTED`/`READY` governed evaluation, current head revision/digest, `COMPLETED` (`APPROVED_FOR_HANDOFF`) independent review, zero unresolved blockers or pending reassessments, all eight canonical/upstream pins, fresh policy/provider/evidence checks, and permanently enforces `is_submission_authorization=False`, `is_filing_authorization=False`, `is_legal_determination=False`, `is_payment_authorization=False`.

---

## 4. PRD Traceability & Gaps

The original editable PRD document is not present in the checkout (`docs/prd/payer-preidr/` contains only `.gitkeep`). Requirements below rely strictly on verified repository excerpts (`docs/PY12_DEVELOPMENT_HANDOFF.md`, `docs/PY13_DEVELOPMENT_HANDOFF.md`, `docs/PY15_DEVELOPMENT_HANDOFF.md`). Where original PRD text is unavailable, acceptance is marked **PENDING / UNVERIFIED**.

| Requirement | Status & Evidence |
| --- | --- |
| **FR-026** | **Implemented (PY-16 Integration Coverage):** PY-16 consumes and pins governed `PY-13` `HandlingTier` (separate from urgency) and enforces tier applicability on `ReadinessPolicyBundle`; upstream tier scoring remains owned by PY-13. |
| **FR-030** | **Implemented (Decision Support Bounded):** Governed readiness evaluation, exemptions (`ReadinessApplicabilityInputs`), and downstream handoff preparation require independent human review and approved policy bundles (`PRODUCTION_READINESS_REGISTRY` inactive). |
| **FR-031** | **Implemented (Fail-Closed Non-Execution):** Verified across legacy, scoped, governed, review, queue, persistence (`ck_py16_*_no_auto_submit`), API, and handoff contracts: `is_submission_authorization`, `is_filing_authorization`, `is_legal_determination`, and `is_payment_authorization` remain `False`. |
| **FR-032** | **PENDING / UNVERIFIED:** Exact `FR-032` text is absent from available repository PRD excerpts. PY-16 delivers non-authorizing internal downstream handoff preparation (`prepare_py16_downstream_handoff`, `PY16DownstreamHandoffPackage`), not external submission integration; formal FR-032 acceptance awaits original PRD verification. |
| **FR-043** | **Partial Platform Coverage:** PY-16 delivers versioned effective-dated `ReadinessPolicyBundle` definitions, `governing_timezone` date boundary enforcement, payer/tier/scope/pathway applicability, and policy supersession/retirement; platform-wide forms/fees/calendars remain external. |
| **FR-044** | **Partial Platform Coverage:** Maker != checker != releaser separation, reviewed HTTPS + SHA-256 source evidence, immutable bundle versions, and deterministic calculation replay are implemented; external change-control/sign-off processes remain operational prerequisites. |
| **FR-047** | **Partial Platform Coverage (SQLite-Verified / Live-PG Deferred):** All assessments, source pins, evaluation snapshots, blockers, corrective actions, reassessments, review/queue histories, handoffs, idempotency receipts, grant audits, and API audits are persisted in append-only tables guarded by SQLite/offline-PG DDL triggers. Live PostgreSQL enforcement, WORM evidence storage, and retention controls remain Stage 5C / operational prerequisites. |

---

## 5. Verification Results & Exclusions (All 84 Disjoint Backend Test Files)

All checks ran offline (`PY07_TEST_PG_BIN` disabled, no `PY*_STAGE5C_MANIFEST`, zero live DB changes) against the final codebase (`git diff --check` exit code `0`; zero trailing whitespace on new files):

| Disjoint Partition | Files | Passed | Skipped | Deselected | Failed | Execution Mode |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Stage 6 End-to-End (`test_py16_end_to_end.py`) | 1 | 3 | 0 | 0 | 0 | Outside sandbox (`TestClient`) |
| Stage 5B Protected API (`test_py16_protected_api.py`) | 1 | 3 | 0 | 0 | 0 | Outside sandbox (`TestClient`) |
| PY-16 Stages 1–5B (`storage_migrations`, `stage5a_contracts`, `rule_governance`, `scoped_integration`, `idr_readiness`, `safety_remediation`), Orchestrator & 6 non-API PY-15 suites | 13 | 443 | 0 | 0 | 0 | Sandboxed |
| Remaining API / End-to-End / PG-runtime backend suites | 25 | 568 | 108 | 0 | 0 | Outside sandbox (`TestClient`) |
| Remaining non-API backend suites (`-k "not test_live_isolated_postgres_migrations_runtime_and_immutability"`) | 43 | 1,519 | 24 | 1 | 0 | Sandboxed |
| PY-07 candidate pathways (`test_py07_candidate_pathways.py`) | 1 | 40 | 0 | 0 | 0 | Sandboxed |
| **Total Disjoint Backend** | **84** | **2,576** | **132** | **1** | **0** | **100% of `backend/tests/test_*.py`** |

- Combined PY-16 test count across all 7 `test_py16_*.py` files: `3 + 3 + 22 + 10 + 12 + 67 + 122 = 239` tests (all passing).
- All `132` skips and `1` deselection (`test_live_isolated_postgres_migrations_runtime_and_immutability`) are deferred live-PostgreSQL environment tests (`test_py07_canonical_migrations`, `test_py07_postgres_authorization`, `test_py07_restored_clone`, `test_py07_safe_locking`, `test_py08_postgres_runtime`, `test_py11_postgres_runtime`, `test_py13_storage_migrations`).

---

## 6. Stage 5C Deferred Verification

**Status: DEFERRED.** No live PostgreSQL server was started and `healthcare_dispute_db_1` was neither migrated nor modified (`backend/migrations_py16/env.py` raises `RuntimeError` if invoked against non-SQLite online connections). Deferred live-PostgreSQL verification includes:
1. Executing `backend/alembic_py16.ini` upgrade/downgrade against an isolated test PostgreSQL clone.
2. Live verification of PL/pgSQL functions & triggers: `py16_validate_ownership` (`py16_access_grants`, `py16_assessments`), `py16_reject_history_change` (`BEFORE UPDATE OR DELETE OR TRUNCATE` on 16 immutable tables), `py16_lock_grant_change` (`py16/dispute/` advisory transaction locks and no-truncate triggers), and head identity/no-delete triggers (`py16_assessment_heads`, `py16_review_packages`, `py16_escalation_queues`).
3. Real `READ COMMITTED` concurrent session race testing (`pg_advisory_xact_lock`, concurrent CAS/grant revocations, least-privilege DB role enforcement).

---

## 7. External Runtime/Provider & Production Policy Prerequisites

- **Runtime/Provider Dependencies:** Dedicated isolated `PY16_DATABASE_URL`, production JWT/JWKS IdP configuration, server-side `get_py16_runtime_provider` assembly from canonical/upstream persistence, real `provider_verifier` / `evidence_verifier` (with WORM/ACL storage) / `policy_verifier` / `grant_provider`, external grant provisioning workflows, and opt-in `orchestrator.py` integration.
- **Policy Activation Prerequisites:** Legal/clinical/operational authoring and independent checker approval + separate release attestation of real `ReadinessPolicyBundle` rules, reviewed HTTPS + SHA-256 regulatory source archives, and PRD confirmation for FR-032 before replacing the empty `PRODUCTION_READINESS_REGISTRY`.

---

## 8. Final Decisions

- **Development GO/NO-GO:** **GO** (Stages 1–6 verified complete, 2,576 passed, 0 failed across 84 backend test files; Stage 5C deferred cleanly without weakening protections).
- **Production GO/NO-GO:** **NO-GO** (Stage 5C live PostgreSQL unverified, `PRODUCTION_READINESS_REGISTRY` inactive, external providers unconfigured, and FR-032 original PRD wording unverified).
