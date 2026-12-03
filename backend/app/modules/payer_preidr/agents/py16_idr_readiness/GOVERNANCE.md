# PY-16 Stage 4 — Governed Readiness Policy & Exemption Contracts

## Production Registry Boundary

`PRODUCTION_READINESS_REGISTRY` in [governance_service.py](governance_service.py) is intentionally empty (`version="py16-empty-production-v1"`, `bundles=()`). No legal deadlines, filing thresholds, or statutory readiness exemptions are embedded. Legacy `run_py16` and `graph/orchestrator.py` remain unchanged and unprivileged.

## Governance Lifecycle & Selection ([governance_schemas.py](governance_schemas.py), [governance_service.py](governance_service.py))

1. **Bundle Lifecycle (`GovernanceState`):** `DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`. Transitions via `transition_readiness_bundle` enforce maker (`owner_reference`) != checker (`approver_reference`), criteria immutability per version, checker clock matching, and hash-chained `ReadinessRegistryEvent` history.
2. **Independent Release & Source Integrity:** `ReadinessReleaseRecord` requires an authorized releaser distinct from both `owner_reference` and `approver_reference`, `approved_at <= released_at <= evaluation_at`, valid SHA-256 `SourceReference` (HTTPS without embedded credentials), and matching `ArchivedSourceEvidence` reviewed before evaluation.
3. **Applicability Matching & Rollback:** `run_governed_py16` matches exactly one active, unreleased-tamper-free bundle against canonical `payer_references`, `effective_from..effective_to` in `governing_timezone`, governed `HandlingTier`, `TriageScope` (`scope_facts` with verified evidence & freshness windows), and `allowed_pathways`. Superseded versions (`supersedes`) cannot reactivate on retirement; rollback requires releasing a new explicitly approved version.
4. **Governed Exemptions & Mandatory Safety Dimensions:**
   - `MANDATORY_SAFETY_DIMENSIONS` (`eligibility`, `deadline`, `evidence`, `approval`) can never be exempted by policy.
   - Non-mandatory exemptions (`DimensionExemptionRule`) require matching, verified Stage 3 `ReadinessApplicabilityInputs` evidence (checked against canonical document ACLs and `evidence_verifier` before and after assessment) and never waive underlying `FAIL` or `CONFLICT` findings.
   - Caller `case_metadata.dimension_applicability` remains unconditionally rejected.
5. **Replayable Audit Snapshots:** Returns `ReadinessEvaluationSnapshot` with SHA-256 digest verification across `input`, `registry`, `governance`, `selected_bundle`, and `scoped` artifacts (`verify_readiness_evaluation_replay`), while always keeping `is_submission_authorization=False`.

## Remaining Operational Prerequisites (Stages 5A–5C & Deployment)

- Protected operational persistence, JWT/member-grant API routes (`/api/v1/py16`), isolated Alembic migrations, and standalone approval signature verification (Stages 5A/5B).
- Live isolated PostgreSQL Stage 5C migration/trigger/concurrency verification.
- Approved payer/regulatory `ReadinessPolicyBundle` releases, production runtime/evidence/policy providers, and `orchestrator.py` governed wiring.
