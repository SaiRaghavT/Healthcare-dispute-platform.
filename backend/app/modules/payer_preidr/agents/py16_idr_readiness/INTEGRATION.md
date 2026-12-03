# PY-16 Stage 3 — Canonical Ownership & Trusted Upstream Integration Contracts

## Scoped Entry Point

`run_scoped_py16(...)` in [scoped_integration.py](scoped_integration.py) provides opt-in trusted execution over server-owned canonical records and authenticated upstream envelopes while leaving legacy `run_py16` and `graph/orchestrator.py` unchanged.

## Verified Contracts

1. **Canonical Ownership ([canonical_adapter.py](canonical_adapter.py)):**
   - `read_canonical_records` performs SELECT-only reads (rejecting dirty sessions or autoflush) across `public.dispute_case`, active `public.organization` (`PAYER` owner and distinct active opposing `PROVIDER`), `public.dispute_claim`, `public.dispute_line_item`, and `public.dispute_document`.
   - `validate_canonical` enforces single-payer dispute ownership, distinct active provider identity, composite claim/line membership, canonical `negotiation_cycle_id` consistency, and request metadata parity.
2. **Eight Pinned Upstream Envelopes ([upstream_adapter.py](upstream_adapter.py)):**
   - Reuses `PY-05`, `PY-07`, `PY-08`, `PY-11`, `PY-12` strict pin/digest/freshness/version/cycle verification.
   - Verifies `PY-13` governed `TriageAssessmentView`, `TriageEvaluationSnapshot`, dependency digest parity against `PY-05..PY-12`, bundle lineage, and `HandlingTier`.
   - Verifies `PY-15` governed `PY15AssessmentView` (`PY15ReadinessContext`), `NegotiationEvaluationSnapshot`, canonical scope digest, and dependency parity against `PY-05..PY-13`.
   - Verifies `PY-15-HISTORY` (`PY15OutcomeHistoryContext`) cryptographic event hash chain (`SESSION_OPEN` through `OUTCOME_RECORDED`), bound `NegotiationEvaluationSnapshot` digests per event, maker-checker independence on `HUMAN_DECISION`, verified evidence references, and valid outcome metadata.
3. **Outcome & Stage 2 Safety Preservation:**
   - Legacy `run_py16` remains incapable of establishing negotiation completion (`PY-15: negotiation_completion_unverified`).
   - Only `run_scoped_py16` passes a cryptographically verified `VerifiedNegotiationOutcome` into `assess_readiness`: clean terminal `UNRESOLVED` unlocks verified `Dimension.NEGOTIATION` completion without submission authorization; missing outcomes remain `UNKNOWN`; `HUMAN_REPORTED_AGREEMENT`/`WITHDRAWN`/`CLOSED` or undecided financial proposals remain `REQUIRES_REVIEW`; tampered, mismatched, or post-terminal histories fail closed as `CONFLICT`.
   - Request `evidence` references and `ReadinessApplicabilityInputs` evidence references are verified pre- and post-evaluation against canonical document ACLs (`SHARED` vs `ORGANIZATION_PRIVATE`) and independent `evidence_verifier` / `provider_verifier` callbacks.
   - Caller `case_metadata.dimension_applicability` exemptions are rejected; `ReadinessApplicabilityInputs` captures typed applicability facts (`jurisdiction`, `plan_type`, `erisa_status`, `service_category`, `idr_pathway`, `batching_applicability`, `negotiation_exemption`, `state_vs_federal`) without inventing Stage 4 exemptions or legal rules.
4. **Immutable Snapshot Artifacts:**
   - Returns `ScopedReadinessResult` carrying SHA-256 digest-verified JSON snapshots for `assessment`, `canonical`, `upstream`, and `applicability`, refusing ready status whenever blocking findings exist.

## External Prerequisites (Deferred to Stages 4–6)

- **Stage 4:** Governed versioned `ReadinessPolicyBundle` lifecycle (`DRAFT`/`PENDING_APPROVAL`/`APPROVED`/`RETIRED`), dual-control release checks, reviewed HTTPS/SHA-256 source citations, governed applicability exemption rules over `ReadinessApplicabilityInputs`, and replayable governed evaluation snapshots.
- **Stages 5A/5B/5C:** Protected PY-16 persistence, JWT/member-grant API routes, standalone trusted approval signature verification, isolated Alembic migrations, and live PostgreSQL Stage 5C enforcement.
- **Deployment Prerequisites:** Production canonical/upstream runtime providers, IdP/evidence/provider verifier services, approved payer/regulatory readiness policies (production registry stays inactive).
