"""Transactional PY-16 readiness assessments, reviews, blockers, queues, handoffs, and audit persistence."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from .agents.py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from .agents.py13_dispute_triage.upstream_adapter import clone
from .agents.py16_idr_readiness.canonical_adapter import read_canonical_records
from .agents.py16_idr_readiness.governance_schemas import (
    ReadinessEvaluationSnapshot,
    ReadinessPolicyBundle,
)
from .agents.py16_idr_readiness.governance_service import (
    authority_issues,
    run_governed_py16,
    verify_readiness_evaluation_replay,
)
from .agents.py16_idr_readiness.handoff_service import prepare_py16_downstream_handoff
from .agents.py16_idr_readiness.integration_schemas import CanonicalReadinessScope
from .agents.py16_idr_readiness.queue_schemas import PY16QueuePackage
from .agents.py16_idr_readiness.queue_service import (
    apply_py16_queue_transition,
    create_py16_queue_package,
)
from .agents.py16_idr_readiness.review_schemas import (
    PY16BlockerRecord,
    PY16CorrectiveActionRecord,
    PY16ReassessmentRecord,
    PY16ReviewAction,
    PY16ReviewPackage,
    PY16ReviewState,
)
from .agents.py16_idr_readiness.review_service import (
    apply_py16_review_transition,
    build_py16_corrective_action,
    build_py16_reassessment_event,
    create_py16_review_package,
    extract_py16_blockers,
)
from .py07_canonical_models import CanonicalDispute
from .py07_security import api_error, utc
from .py16_persistence_models import (
    PY16AccessGrant,
    PY16AssessmentHead,
    PY16AssessmentRecord,
    PY16AuditEvent,
    PY16CorrectiveActionRecord as PY16CorrectiveActionORM,
    PY16EscalationQueueEventRecord,
    PY16EscalationQueueRecord,
    PY16EvaluationSnapshotRecord,
    PY16EvidenceRecord,
    PY16HandoffRecord,
    PY16Idempotency,
    PY16PolicyBundle,
    PY16ReadinessBlockerRecord,
    PY16ReassessmentEventRecord,
    PY16ReleaseRecord,
    PY16ReviewEventRecord,
    PY16ReviewPackageRecord,
    PY16ScopeMember,
    PY16SourcePinRecord,
)
from .py16_providers import ReadinessRuntime
from .py16_security import (
    authorize,
    has_active_member_grants,
    lock_dispute,
    member_key,
    scope_key,
    scope_members,
)


def fail(code: str = "readiness_conflict", status: int = 409, message: str | None = None):
    raise api_error(
        status,
        code,
        message or "Readiness scope, state, or trusted evidence is unavailable for this operation.",
    )


def checked_time(now: datetime, clock) -> datetime:
    checked = clock() if clock is not None else now
    if checked.tzinfo is None or checked.utcoffset() is None or checked < now:
        fail("trusted_clock_changed", 503)
    return utc(checked)


def authorize_read(session, actor: str, scope, permission: str, now: datetime, grant_provider=None) -> UUID:
    return authorize(session, actor, scope, permission, now, conceal=True, provider=grant_provider)


def resolved_role(session, actor: str, scope, permission: str, payer_org_id: UUID) -> str:
    roles: set[str] = set()
    for c, l, cyc in scope_members(scope):
        row = session.scalar(
            select(PY16AccessGrant)
            .where(
                PY16AccessGrant.subject_reference == actor,
                PY16AccessGrant.dispute_id == scope.dispute_id,
                PY16AccessGrant.payer_organization_id == payer_org_id,
                PY16AccessGrant.member_key == member_key(c, l, cyc),
                PY16AccessGrant.permission == permission,
            )
            .execution_options(populate_existing=True)
        )
        if row is not None and row.active:
            roles.add(row.role)
    if len(roles) != 1:
        fail("ambiguous_or_missing_role", 403)
    return next(iter(roles))


def check_evidence(session, actor: str, scope, refs: frozenset[str], now: datetime, evidence_provider) -> None:
    if not refs:
        return
    if evidence_provider is None:
        fail("evidence_authority_unavailable", 503)
    try:
        allowed = evidence_provider(session, actor, scope, refs, now)
    except Exception:
        fail("evidence_authority_unavailable", 503)
    if allowed is not True:
        fail("evidence_access_denied", 403)


def retained_refs(audit: ReadinessEvaluationSnapshot) -> frozenset[str]:
    refs: set[str] = set()
    raw_input = restore_snapshot(audit.input_snapshot)
    for item in raw_input.get("evidence", ()):
        if isinstance(item, dict) and item.get("reference"):
            refs.add(item["reference"])
    gov_data = restore_snapshot(audit.governance_snapshot)
    for fact in gov_data.get("scope_facts", ()):
        refs.update(fact.get("evidence_references", ()))
    if audit.scoped.applicability_snapshot:
        app_data = restore_snapshot(audit.scoped.applicability_snapshot)
        for fact in app_data.get("facts", ()):
            refs.update(fact.get("evidence_references", ()))
    if audit.scoped.verified_negotiation_outcome is not None:
        refs.update(audit.scoped.verified_negotiation_outcome.evidence_references)
    return frozenset(refs)


def _assessment_data(row: PY16AssessmentRecord, scope: CanonicalReadinessScope, audit: ReadinessEvaluationSnapshot) -> dict:
    return {
        "assessment_id": row.id,
        "dispute_id": row.dispute_id,
        "payer_organization_id": row.payer_organization_id,
        "scope": scope,
        "scope_key": row.scope_key,
        "revision": row.revision,
        "actor_reference": row.actor_reference,
        "created_at": utc(row.created_at),
        "governance_digest": audit.digest,
        "selection_status": audit.status,
        "overall_status": audit.assessment.overall_status.value,
        "handling_tier": audit.scoped.handling_tier,
        "assessment": audit.assessment,
        "is_submission_authorization": False,
        "is_legal_determination": False,
    }


def persist_policy(session, audit: ReadinessEvaluationSnapshot) -> str | None:
    if audit.selected_bundle_snapshot is None:
        return None
    bundle = clone(ReadinessPolicyBundle, restore_snapshot(audit.selected_bundle_snapshot))
    existing = session.scalar(
        select(PY16PolicyBundle).where(
            PY16PolicyBundle.bundle_id == bundle.bundle_id,
            PY16PolicyBundle.version == bundle.version,
            PY16PolicyBundle.state == bundle.state.value,
        )
    )
    if existing is not None and existing.digest != bundle.digest:
        fail("immutable_policy_version_conflict")
    registry = restore_snapshot(audit.registry_snapshot)
    row = session.get(PY16PolicyBundle, bundle.digest)
    source_hashes = snapshot_json([s.model_dump(mode="python") for s in bundle.sources])
    if row is None:
        session.add(
            PY16PolicyBundle(
                digest=bundle.digest,
                bundle_id=bundle.bundle_id,
                version=bundle.version,
                state=bundle.state.value,
                registry_version=registry["version"],
                registry_digest=audit.registry_digest,
                owner_reference=bundle.owner_reference,
                approver_reference=bundle.approver_reference,
                approved_at=bundle.approved_at,
                review_due_at=bundle.review_due_at,
                source_hashes_snapshot=source_hashes,
                snapshot=audit.selected_bundle_snapshot,
            )
        )
        session.flush()
    elif (
        row.snapshot != audit.selected_bundle_snapshot
        or row.bundle_id != bundle.bundle_id
        or row.version != bundle.version
        or row.state != bundle.state.value
    ):
        fail("policy_storage_integrity", 503)

    release_digest: str | None = None
    gov = restore_snapshot(audit.governance_snapshot)
    for release in gov.get("release_records", ()):
        if release.get("bundle_digest") != bundle.digest:
            continue
        digest = snapshot_digest(release)
        release_digest = digest
        rec = session.get(PY16ReleaseRecord, digest)
        if rec is None:
            session.add(
                PY16ReleaseRecord(
                    digest=digest,
                    bundle_digest=bundle.digest,
                    bundle_id=release["bundle_id"],
                    version=release["version"],
                    released_by_reference=release["released_by_reference"],
                    release_reference=release["release_reference"],
                    released_at=utc(datetime.fromisoformat(release["released_at"]))
                    if isinstance(release["released_at"], str)
                    else utc(release["released_at"]),
                    snapshot=snapshot_json(release),
                )
            )
            session.flush()
        elif rec.bundle_digest != bundle.digest or rec.snapshot != snapshot_json(release):
            fail("release_storage_integrity", 503)
    return release_digest


def verify_policy_storage(session, audit: ReadinessEvaluationSnapshot) -> None:
    if audit.selected_bundle_snapshot is None:
        return
    bundle = clone(ReadinessPolicyBundle, restore_snapshot(audit.selected_bundle_snapshot))
    row = session.get(PY16PolicyBundle, bundle.digest, populate_existing=True)
    if row is None or (row.snapshot, row.bundle_id, row.version, row.state) != (
        audit.selected_bundle_snapshot,
        bundle.bundle_id,
        bundle.version,
        bundle.state.value,
    ):
        fail("policy_storage_integrity", 503)
    gov = restore_snapshot(audit.governance_snapshot)
    for release in gov.get("release_records", ()):
        if release.get("bundle_digest") != bundle.digest:
            continue
        rel = session.get(PY16ReleaseRecord, snapshot_digest(release), populate_existing=True)
        if rel is None or rel.bundle_digest != bundle.digest or rel.snapshot != snapshot_json(release):
            fail("release_storage_integrity", 503)


def load_assessment(session, identifier: UUID):
    row = session.get(PY16AssessmentRecord, identifier, populate_existing=True)
    if row is None:
        fail("not_found", 404)
    if row.is_submission_authorization:
        fail("assessment_integrity", 503)
    scope = clone(CanonicalReadinessScope, restore_snapshot(row.scope_snapshot))
    audit = verify_readiness_evaluation_replay(restore_snapshot(row.audit_snapshot))
    data = _assessment_data(row, scope, audit)
    if (
        snapshot_digest(data) != row.digest
        or row.scope_key != scope_key(scope)
        or scope.dispute_id != row.dispute_id
        or scope.caller_organization_id != row.payer_organization_id
        or audit.assessment.assessment_id != row.id
        or audit.assessment.dispute_id != str(row.dispute_id)
    ):
        fail("assessment_integrity", 503)
    members = session.scalars(select(PY16ScopeMember).where(PY16ScopeMember.assessment_id == row.id)).all()
    expected = {(member_key(c, l, cyc), c, l, cyc, row.dispute_id, row.scope_key) for c, l, cyc in scope_members(scope)}
    actual = {(m.member_key, m.claim_id, m.line_id, m.cycle_id, m.dispute_id, m.scope_key) for m in members}
    if actual != expected or len(members) != len(expected):
        fail("assessment_scope_integrity", 503)
    snap = session.get(PY16EvaluationSnapshotRecord, audit.digest, populate_existing=True)
    if snap is None or (snap.assessment_id, snap.dispute_id, snap.scope_key) != (row.id, row.dispute_id, row.scope_key):
        fail("evaluation_storage_integrity", 503)
    verify_policy_storage(session, audit)
    return row, scope, audit, {**data, "digest": row.digest}


def checked_runtime(session, actor: str, scope: CanonicalReadinessScope, identifier: UUID, now: datetime, body, providers):
    runtime_provider, provider_verifier, evidence_provider, policy_verifier = providers
    if any(p is None for p in providers):
        fail("trusted_providers_unavailable", 503)
    try:
        raw_runtime = runtime_provider(session, actor, scope, identifier, now, body)
    except Exception:
        fail("trusted_providers_unavailable", 503)
    runtime = ReadinessRuntime.model_validate(
        raw_runtime.model_dump(mode="python") if hasattr(raw_runtime, "model_dump") else raw_runtime
    )
    if (
        runtime.context.subject_reference != actor
        or runtime.context.scope != scope
        or runtime.request.dispute_id != str(scope.dispute_id)
        or runtime.request.assessment_id != identifier
        or runtime.request.assessment_timestamp != now
        or runtime.context.evaluation_at != now
        or runtime.governance.evaluation_at != now
    ):
        fail("runtime_scope_or_clock_mismatch", 503)
    return runtime


def evaluate_runtime(session, actor: str, scope: CanonicalReadinessScope, runtime: ReadinessRuntime, now: datetime, providers):
    _, provider_verifier, evidence_provider, policy_verifier = providers
    audit = run_governed_py16(
        runtime.request,
        context=runtime.context,
        session=session,
        governance=runtime.governance,
        registry=runtime.registry,
        provider_verifier=lambda *a: provider_verifier(session, *a),
        evidence_verifier=lambda subject, actual_scope, refs, at: evidence_provider(
            session, subject, actual_scope, refs, at
        ),
        policy_verifier=lambda *a: policy_verifier(session, *a),
        applicability_inputs=runtime.applicability_inputs,
        **{
            k: getattr(runtime, k)
            for k in ("py05", "py07", "py08", "py11", "py12", "py13", "py15", "py15_history")
        },
    )
    check_evidence(session, actor, scope, retained_refs(audit), now, evidence_provider)
    return audit


def transaction_authority(
    session,
    actor: str,
    scope: CanonicalReadinessScope,
    permission: str,
    runtime: ReadinessRuntime,
    audit: ReadinessEvaluationSnapshot,
    now: datetime,
    clock,
    providers,
    grant_provider,
    extra_refs: frozenset[str] = frozenset(),
) -> None:
    checked = checked_time(now, clock)
    authorize_read(session, actor, scope, permission, checked, grant_provider)
    check_evidence(session, actor, scope, retained_refs(audit) | extra_refs, checked, providers[2])
    if audit.status != "SELECTED":
        return
    if any(pin.valid_until <= checked for pin in runtime.context.pins):
        fail("upstream_expired_during_operation")
    if runtime.py05.valid_until <= checked or runtime.py07.assessment.valid_until <= checked:
        fail("upstream_expired_during_operation")
    governance = runtime.governance.model_copy(update={"evaluation_at": checked})
    bundle = clone(ReadinessPolicyBundle, restore_snapshot(audit.selected_bundle_snapshot))
    if authority_issues(bundle, governance):
        fail("policy_expired_during_operation")
    tz = ZoneInfo(bundle.governing_timezone)
    if now.astimezone(tz).date() != checked.astimezone(tz).date():
        fail("policy_date_boundary_changed")
    if any(f.valid_until is None or f.valid_until <= checked for f in governance.scope_facts):
        fail("applicability_expired_during_operation")
    _, provider, _, policy = providers
    records = read_canonical_records(session, scope)
    rec_digest = snapshot_digest(records)
    if (
        provider(
            session,
            actor,
            "canonical",
            runtime.context.canonical_provider_reference,
            scope,
            str(scope.dispute_id),
            rec_digest,
            rec_digest,
            checked,
        )
        is not True
    ):
        fail("canonical_authority_changed")
    for pin in runtime.context.pins:
        if (
            provider(
                session,
                actor,
                pin.source,
                pin.provider_reference,
                scope,
                pin.assessment_id,
                pin.payload_digest,
                pin.snapshot_digest,
                checked,
            )
            is not True
        ):
            fail("upstream_authority_changed")
    if policy(session, actor, scope, bundle.digest, snapshot_digest(runtime.governance), checked) is not True:
        fail("policy_authority_changed")


def replay(session, actor: str, scope: CanonicalReadinessScope, key: str, operation: str, body):
    receipt = session.get(PY16Idempotency, (actor, scope_key(scope), key), populate_existing=True)
    if receipt is None:
        return None
    if receipt.operation != operation or receipt.request_digest != snapshot_digest(body):
        fail("idempotency_conflict")
    data = restore_snapshot(receipt.response_snapshot)
    if snapshot_digest(data) != receipt.response_digest:
        fail("idempotency_integrity", 503)
    return data


def receipt_and_audit(
    session,
    actor: str,
    scope: CanonicalReadinessScope,
    key: str,
    operation: str,
    body,
    result: dict,
    resource: UUID,
    now: datetime,
) -> None:
    session.add(
        PY16Idempotency(
            subject=actor,
            scope_key=scope_key(scope),
            key=key,
            operation=operation,
            request_digest=snapshot_digest(body),
            response_snapshot=snapshot_json(result),
            response_digest=snapshot_digest(result),
        )
    )
    identifier = uuid4()
    data = {
        "id": identifier,
        "dispute_id": scope.dispute_id,
        "scope_key": scope_key(scope),
        "subject": actor,
        "operation": operation,
        "resource_id": resource,
        "created_at": utc(now),
        "response_digest": snapshot_digest(result),
    }
    session.add(
        PY16AuditEvent(
            id=identifier,
            dispute_id=scope.dispute_id,
            scope_key=scope_key(scope),
            subject=actor,
            operation=operation,
            resource_id=resource,
            created_at=utc(now),
            snapshot=snapshot_json(data),
            digest=snapshot_digest(data),
        )
    )


def create_assessment_op(session, actor: str, dispute_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        lock_dispute(session, dispute_id)
        dispute = session.get(CanonicalDispute, dispute_id, populate_existing=True)
        if dispute is None:
            fail("not_found", 404)
        scope = CanonicalReadinessScope(
            dispute_id=dispute_id,
            caller_organization_id=dispute.organization_id,
            claims=tuple(sorted(body.claims, key=lambda c: str(c.claim_id))),
            negotiation_cycle_id=body.negotiation_cycle_id,
        )
        authorize_read(session, actor, scope, "assessment.execute", now, grant_provider)
        identifier = uuid4()
        runtime = checked_runtime(session, actor, scope, identifier, now, body, providers)
        audit = evaluate_runtime(session, actor, scope, runtime, now, providers)

        previous = replay(session, actor, scope, key, "assessment.execute", body)
        if previous is not None:
            _, original_scope, original_audit, _ = load_assessment(session, previous["assessment_id"])
            if original_scope != scope:
                fail("idempotency_scope_changed")
            if original_audit.status == "SELECTED":
                if (
                    audit.status != "SELECTED"
                    or original_audit.selected_bundle_digest != audit.selected_bundle_digest
                    or original_audit.scoped.canonical_digest != audit.scoped.canonical_digest
                ):
                    fail("idempotency_authority_changed")
                old_sources = restore_snapshot(original_audit.scoped.upstream_snapshot)["assessments"]
                new_sources = restore_snapshot(audit.scoped.upstream_snapshot)["assessments"]
                if snapshot_digest(old_sources) != snapshot_digest(new_sources):
                    fail("idempotency_upstream_changed")
            transaction_authority(
                session,
                actor,
                scope,
                "assessment.execute",
                runtime,
                audit,
                now,
                clock,
                providers,
                grant_provider,
                retained_refs(original_audit),
            )
            session.rollback()
            return previous

        sk = scope_key(scope)
        head = session.get(PY16AssessmentHead, (dispute_id, sk), populate_existing=True)
        if (head.revision if head else 0) != body.expected_head_revision or (head.digest if head else None) != body.expected_head_digest:
            fail("stale_assessment_head")
        if head is not None:
            load_assessment(session, head.assessment_id)

        release_digest = persist_policy(session, audit)
        row = PY16AssessmentRecord(
            id=identifier,
            dispute_id=dispute_id,
            payer_organization_id=scope.caller_organization_id,
            scope_key=sk,
            revision=body.expected_head_revision + 1,
            actor_reference=actor,
            created_at=utc(now),
            selection_status=audit.status,
            overall_status=audit.assessment.overall_status.value,
            handling_tier=audit.scoped.handling_tier,
            bundle_digest=audit.selected_bundle_digest,
            release_digest=release_digest,
            is_submission_authorization=False,
            scope_snapshot=snapshot_json(scope),
            audit_snapshot=snapshot_json(audit),
            digest="",
        )
        data = _assessment_data(row, scope, audit)
        row.digest = snapshot_digest(data)
        session.add(row)
        session.flush()

        session.add(
            PY16EvaluationSnapshotRecord(
                digest=audit.digest,
                assessment_id=identifier,
                dispute_id=dispute_id,
                scope_key=sk,
                evaluation_at=audit.evaluation_at,
                audit_snapshot=snapshot_json(audit),
            )
        )
        for c, l, cyc in scope_members(scope):
            session.add(
                PY16ScopeMember(
                    assessment_id=identifier,
                    member_key=member_key(c, l, cyc),
                    dispute_id=dispute_id,
                    scope_key=sk,
                    claim_id=c,
                    line_id=l,
                    cycle_id=cyc,
                )
            )
        for pin in runtime.context.pins:
            session.add(
                PY16SourcePinRecord(
                    assessment_id=identifier,
                    source_name=pin.source,
                    dispute_id=dispute_id,
                    scope_key=sk,
                    provider_reference=pin.provider_reference,
                    upstream_assessment_id=pin.assessment_id,
                    payload_digest=pin.payload_digest,
                    snapshot_digest=pin.snapshot_digest,
                    pin_snapshot=snapshot_json(pin),
                )
            )
        for item in runtime.request.evidence:
            ev_id = uuid4()
            ev_body = {"id": ev_id, "assessment_id": identifier, **item.model_dump(mode="python")}
            session.add(
                PY16EvidenceRecord(
                    id=ev_id,
                    assessment_id=identifier,
                    dispute_id=dispute_id,
                    scope_key=sk,
                    document_id=None,
                    evidence_type=item.evidence_type,
                    status=item.status.value,
                    evidence_reference=item.reference,
                    verified_by_reference=actor,
                    verified_at=utc(now),
                    snapshot=snapshot_json(ev_body),
                    digest=snapshot_digest(ev_body),
                )
            )
        for blocker in extract_py16_blockers(audit, assessment_digest=row.digest):
            session.add(
                PY16ReadinessBlockerRecord(
                    blocker_id=blocker.blocker_id,
                    assessment_id=identifier,
                    dispute_id=dispute_id,
                    scope_key=sk,
                    dimension=blocker.dimension.value,
                    finding_code=blocker.finding_code,
                    severity=blocker.severity,
                    initial_status=blocker.status.value,
                    snapshot=snapshot_json(blocker),
                    digest=blocker.digest,
                )
            )
        if head is None:
            session.add(
                PY16AssessmentHead(
                    dispute_id=dispute_id,
                    scope_key=sk,
                    assessment_id=identifier,
                    revision=row.revision,
                    digest=row.digest,
                    reassessment_pending=False,
                    updated_at=utc(now),
                )
            )
        else:
            res = session.execute(
                update(PY16AssessmentHead)
                .where(
                    PY16AssessmentHead.dispute_id == dispute_id,
                    PY16AssessmentHead.scope_key == sk,
                    PY16AssessmentHead.revision == body.expected_head_revision,
                    PY16AssessmentHead.digest == body.expected_head_digest,
                )
                .values(
                    assessment_id=identifier,
                    revision=row.revision,
                    digest=row.digest,
                    reassessment_pending=False,
                    updated_at=utc(now),
                )
            )
            if res.rowcount != 1:
                fail("stale_assessment_head")

        view = {**data, "digest": row.digest, "reassessment_pending": False}
        receipt_and_audit(session, actor, scope, key, "assessment.execute", body, view, identifier, now)
        session.flush()
        authorize_read(session, actor, scope, "assessment.execute", now, grant_provider)
        final = evaluate_runtime(session, actor, scope, runtime, now, providers)
        if final.digest != audit.digest:
            fail("evidence_changed_during_transaction")
        transaction_authority(session, actor, scope, "assessment.execute", runtime, final, now, clock, providers, grant_provider)
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def read_assessment_op(session, actor: str, identifier: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    row, scope, audit, view = load_assessment(session, identifier)
    authorize_read(session, actor, scope, "assessment.read", now, grant_provider)
    head = session.get(PY16AssessmentHead, (row.dispute_id, row.scope_key), populate_existing=True)
    checked = checked_time(now, clock)
    authorize_read(session, actor, scope, "assessment.read", checked, grant_provider)
    check_evidence(session, actor, scope, retained_refs(audit), checked, evidence_provider)
    return {**view, "reassessment_pending": bool(head.reassessment_pending) if head else False}


def list_assessments_op(session, actor: str, dispute_id: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    rows = session.scalars(
        select(PY16AssessmentRecord)
        .where(PY16AssessmentRecord.dispute_id == dispute_id)
        .order_by(PY16AssessmentRecord.created_at, PY16AssessmentRecord.id)
        .limit(201)
    ).all()
    if len(rows) > 200:
        fail("history_limit", 422)
    if not rows:
        fail("not_found", 404)
    return [read_assessment_op(session, actor, r.id, now, evidence_provider, grant_provider, clock) for r in rows]


def _load_blockers_and_actions(session, row: PY16AssessmentRecord):
    blocker_rows = session.scalars(
        select(PY16ReadinessBlockerRecord)
        .where(PY16ReadinessBlockerRecord.assessment_id == row.id)
        .execution_options(populate_existing=True)
    ).all()
    blockers = []
    for b_row in blocker_rows:
        b = PY16BlockerRecord.model_validate(restore_snapshot(b_row.snapshot))
        if b.digest != b_row.digest or b.assessment_id != row.id or b.assessment_digest != row.digest:
            fail("blocker_integrity", 503)
        blockers.append(b)
    action_rows = session.scalars(
        select(PY16CorrectiveActionORM)
        .where(PY16CorrectiveActionORM.assessment_id == row.id)
        .order_by(PY16CorrectiveActionORM.occurred_at, PY16CorrectiveActionORM.action_id)
        .execution_options(populate_existing=True)
    ).all()
    actions = []
    for a_row in action_rows:
        a = PY16CorrectiveActionRecord.model_validate(restore_snapshot(a_row.snapshot))
        if a.digest != a_row.digest or a.assessment_id != row.id or a.assessment_digest != row.digest:
            fail("corrective_action_integrity", 503)
        actions.append(a)
    return blockers, actions


def read_findings_op(session, actor: str, identifier: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    row, scope, audit, _ = load_assessment(session, identifier)
    authorize_read(session, actor, scope, "findings.read", now, grant_provider)
    blockers, actions = _load_blockers_and_actions(session, row)
    refs = set(retained_refs(audit))
    for b in blockers:
        refs.update(b.evidence_references)
    for a in actions:
        refs.update(a.evidence_references)
    checked = checked_time(now, clock)
    authorize_read(session, actor, scope, "findings.read", checked, grant_provider)
    check_evidence(session, actor, scope, frozenset(refs), checked, evidence_provider)
    return {
        "assessment_id": row.id,
        "dispute_id": row.dispute_id,
        "assessment_digest": row.digest,
        "blocker_count": len(blockers),
        "blockers": [b.model_dump(mode="python") for b in blockers],
        "corrective_actions": [a.model_dump(mode="python") for a in actions],
        "is_submission_authorization": False,
    }


def _open_blocker_count(blockers: list[PY16BlockerRecord], actions: list[PY16CorrectiveActionRecord]) -> int:
    latest = {b.blocker_id: b.status for b in blockers}
    for act in actions:
        if not act.requires_reassessment and act.blocker_id in latest:
            latest[act.blocker_id] = act.target_status
    return sum(1 for st in latest.values() if st.value != "RESOLVED")


def create_review_op(session, actor: str, dispute_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        lock_dispute(session, dispute_id)
        row, scope, audit, _ = load_assessment(session, body.assessment_id)
        if row.dispute_id != dispute_id or row.revision != body.assessment_revision or row.digest != body.assessment_digest:
            fail("assessment_binding_mismatch")
        payer_org_id = authorize_read(session, actor, scope, "review.create", now, grant_provider)
        role = resolved_role(session, actor, scope, "review.create", payer_org_id)
        if role not in {"REVIEWER", "SUPERVISOR"}:
            fail("forbidden_role", 403)
        previous = replay(session, actor, scope, key, "review.create", body)
        if previous is not None:
            check_evidence(session, actor, scope, retained_refs(audit), checked_time(now, clock), providers[2])
            session.rollback()
            return previous
        head = session.get(PY16AssessmentHead, (dispute_id, row.scope_key), populate_existing=True)
        if head is None or head.assessment_id != row.id or head.revision != row.revision or head.reassessment_pending:
            fail("stale_or_pending_assessment")
        existing = session.scalar(
            select(PY16ReviewPackageRecord).where(PY16ReviewPackageRecord.assessment_id == row.id)
        )
        if existing is not None:
            fail("duplicate_review_package")
        blockers, _ = _load_blockers_and_actions(session, row)
        refs = retained_refs(audit)
        check_evidence(session, actor, scope, refs, now, providers[2])
        pkg = create_py16_review_package(
            audit,
            dispute_id=dispute_id,
            payer_organization_id=payer_org_id,
            scope_key=row.scope_key,
            assessment_revision=row.revision,
            assessment_digest=row.digest,
            assessment_actor_reference=row.actor_reference,
            release_digest=row.release_digest,
            verified_evidence_references=tuple(sorted(refs)),
            blockers=tuple(blockers),
        )
        session.add(
            PY16ReviewPackageRecord(
                review_id=pkg.review_id,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                scope_key=row.scope_key,
                assessment_id=pkg.assessment_id,
                assessment_revision=pkg.assessment_revision,
                assessment_digest=pkg.assessment_digest,
                state=pkg.state.value,
                disposition=None,
                revision=pkg.revision,
                package_digest=pkg.package_digest,
                snapshot=snapshot_json(pkg),
            )
        )
        view = pkg.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "review.create", body, view, pkg.review_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "review.create", checked, grant_provider)
        check_evidence(session, actor, scope, refs, checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def _load_review(session, review_id: UUID):
    r_row = session.get(PY16ReviewPackageRecord, review_id, populate_existing=True)
    if r_row is None:
        fail("not_found", 404)
    pkg = PY16ReviewPackage.model_validate(restore_snapshot(r_row.snapshot))
    if (
        pkg.package_digest != r_row.package_digest
        or pkg.revision != r_row.revision
        or pkg.state.value != r_row.state
        or pkg.assessment_digest != r_row.assessment_digest
    ):
        fail("review_storage_integrity", 503)
    events = session.scalars(
        select(PY16ReviewEventRecord)
        .where(PY16ReviewEventRecord.review_id == review_id)
        .order_by(PY16ReviewEventRecord.revision)
        .execution_options(populate_existing=True)
    ).all()
    prev = "0" * 64
    if len(events) != len(pkg.history):
        fail("review_history_integrity", 503)
    for idx, (ev_row, ev_model) in enumerate(zip(events, pkg.history), start=1):
        data = restore_snapshot(ev_row.snapshot)
        if (
            ev_row.revision != idx
            or ev_row.previous_digest != prev
            or snapshot_digest(data) != ev_row.digest
            or snapshot_digest(ev_model.model_dump(mode="python")) != snapshot_digest(data)
        ):
            fail("review_history_integrity", 503)
        prev = ev_row.digest
    return r_row, pkg, prev


def transition_review_op(session, actor: str, review_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        r_row = session.get(PY16ReviewPackageRecord, review_id, populate_existing=True)
        if r_row is None:
            fail("not_found", 404)
        lock_dispute(session, r_row.dispute_id)
        r_row, pkg, prev_digest = _load_review(session, review_id)
        row, scope, audit, _ = load_assessment(session, pkg.assessment_id)
        perm = "review.complete" if body.action == PY16ReviewAction.COMPLETE else "review.transition"
        payer_org_id = authorize_read(session, actor, scope, perm, now, grant_provider)
        role = resolved_role(session, actor, scope, perm, payer_org_id)

        previous = replay(session, actor, scope, key, "review.transition", body)
        if previous is not None:
            check_evidence(
                session,
                actor,
                scope,
                retained_refs(audit) | frozenset(body.evidence_references),
                checked_time(now, clock),
                providers[2],
            )
            session.rollback()
            return previous

        head = session.get(PY16AssessmentHead, (row.dispute_id, row.scope_key), populate_existing=True)
        if head is None or head.reassessment_pending:
            fail("reassessment_pending")
        blockers, actions = _load_blockers_and_actions(session, row)
        open_count = _open_blocker_count(blockers, actions)

        updated_pkg = apply_py16_review_transition(
            pkg,
            actor_reference=actor,
            actor_role=role,
            occurred_at=now,
            expected_revision=body.expected_revision,
            expected_package_digest=body.expected_package_digest,
            assessment_id=body.assessment_id,
            assessment_revision=body.assessment_revision,
            assessment_digest=body.assessment_digest,
            action=body.action,
            rationale=body.rationale,
            evidence_references=body.evidence_references,
            current_head_revision=head.revision,
            open_blocker_count=open_count,
            disposition=body.disposition,
            evidence_verifier=lambda sub, refs, at: providers[2](session, sub, scope, refs, at) is True
            if providers[2] is not None
            else False,
        )
        new_event = updated_pkg.history[-1]
        ev_id = uuid4()
        ev_snap = snapshot_json(new_event)
        session.add(
            PY16ReviewEventRecord(
                id=ev_id,
                review_id=review_id,
                dispute_id=row.dispute_id,
                revision=new_event.revision,
                action=new_event.action.value,
                disposition=new_event.disposition.value if new_event.disposition else None,
                actor_reference=actor,
                occurred_at=utc(now),
                previous_digest=prev_digest,
                snapshot=ev_snap,
                digest=snapshot_digest(new_event),
            )
        )
        res = session.execute(
            update(PY16ReviewPackageRecord)
            .where(
                PY16ReviewPackageRecord.review_id == review_id,
                PY16ReviewPackageRecord.revision == body.expected_revision,
                PY16ReviewPackageRecord.package_digest == body.expected_package_digest,
            )
            .values(
                state=updated_pkg.state.value,
                disposition=updated_pkg.disposition.value if updated_pkg.disposition else None,
                revision=updated_pkg.revision,
                package_digest=updated_pkg.package_digest,
                snapshot=snapshot_json(updated_pkg),
            )
        )
        if res.rowcount != 1:
            fail("stale_review_head")

        view = updated_pkg.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "review.transition", body, view, ev_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, perm, checked, grant_provider)
        check_evidence(session, actor, scope, retained_refs(audit) | frozenset(body.evidence_references), checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def record_corrective_action_op(session, actor: str, assessment_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        a_row = session.get(PY16AssessmentRecord, assessment_id, populate_existing=True)
        if a_row is None:
            fail("not_found", 404)
        lock_dispute(session, a_row.dispute_id)
        row, scope, audit, _ = load_assessment(session, assessment_id)
        if body.assessment_id != row.id or body.assessment_revision != row.revision or body.assessment_digest != row.digest:
            fail("assessment_binding_mismatch")
        payer_org_id = authorize_read(session, actor, scope, "action.record", now, grant_provider)
        role = resolved_role(session, actor, scope, "action.record", payer_org_id)

        previous = replay(session, actor, scope, key, "action.record", body)
        if previous is not None:
            check_evidence(session, actor, scope, frozenset(body.evidence_references), checked_time(now, clock), providers[2])
            session.rollback()
            return previous

        b_row = session.get(PY16ReadinessBlockerRecord, body.blocker_id, populate_existing=True)
        if b_row is None or b_row.assessment_id != row.id:
            fail("not_found", 404)
        blocker = PY16BlockerRecord.model_validate(restore_snapshot(b_row.snapshot))
        if blocker.digest != b_row.digest:
            fail("blocker_integrity", 503)

        check_evidence(session, actor, scope, frozenset(body.evidence_references), now, providers[2])
        action = build_py16_corrective_action(
            blocker=blocker,
            dispute_id=row.dispute_id,
            actor_reference=actor,
            actor_role=role,
            occurred_at=now,
            action_summary=body.action_summary,
            target_status=body.target_status,
            evidence_references=body.evidence_references,
            requires_reassessment=body.requires_reassessment,
        )
        session.add(
            PY16CorrectiveActionORM(
                action_id=action.action_id,
                blocker_id=blocker.blocker_id,
                assessment_id=row.id,
                dispute_id=row.dispute_id,
                scope_key=row.scope_key,
                actor_reference=actor,
                occurred_at=utc(now),
                target_status=action.target_status.value,
                snapshot=snapshot_json(action),
                digest=action.digest,
            )
        )
        view = action.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "action.record", body, view, action.action_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "action.record", checked, grant_provider)
        check_evidence(session, actor, scope, frozenset(body.evidence_references), checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def request_reassessment_op(session, actor: str, dispute_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        lock_dispute(session, dispute_id)
        row, scope, audit, _ = load_assessment(session, body.prior_assessment_id)
        if (
            row.dispute_id != dispute_id
            or row.revision != body.prior_assessment_revision
            or row.digest != body.prior_assessment_digest
        ):
            fail("assessment_binding_mismatch")
        payer_org_id = authorize_read(session, actor, scope, "reassessment.request", now, grant_provider)
        role = resolved_role(session, actor, scope, "reassessment.request", payer_org_id)

        previous = replay(session, actor, scope, key, "reassessment.request", body)
        if previous is not None:
            check_evidence(session, actor, scope, frozenset(body.evidence_references), checked_time(now, clock), providers[2])
            session.rollback()
            return previous

        head = session.get(PY16AssessmentHead, (dispute_id, row.scope_key), populate_existing=True)
        if head is None or head.revision != body.expected_head_revision or head.digest != body.expected_head_digest:
            fail("stale_assessment_head")

        check_evidence(session, actor, scope, retained_refs(audit) | frozenset(body.evidence_references), now, providers[2])
        for cid in body.corrective_action_ids:
            ca = session.get(PY16CorrectiveActionORM, cid, populate_existing=True)
            if ca is None or ca.assessment_id != row.id:
                fail("invalid_corrective_action_reference")
            ca_model = PY16CorrectiveActionRecord.model_validate(restore_snapshot(ca.snapshot))
            if ca_model.digest != ca.digest:
                fail("invalid_corrective_action_reference")

        r_row = session.scalar(
            select(PY16ReviewPackageRecord).where(PY16ReviewPackageRecord.assessment_id == row.id)
        )
        prior_review = None
        prev_rev_digest = "0" * 64
        if r_row is not None:
            _, prior_review, prev_rev_digest = _load_review(session, r_row.review_id)

        reassessment, updated_review = build_py16_reassessment_event(
            dispute_id=dispute_id,
            scope_key=row.scope_key,
            prior_assessment_id=row.id,
            prior_assessment_revision=row.revision,
            prior_assessment_digest=row.digest,
            requested_by_reference=actor,
            requested_by_role=role,
            requested_at=now,
            trigger_reason=body.trigger_reason,
            evidence_references=body.evidence_references,
            prior_review=prior_review,
            corrective_action_ids=body.corrective_action_ids,
        )
        session.add(
            PY16ReassessmentEventRecord(
                reassessment_id=reassessment.reassessment_id,
                dispute_id=dispute_id,
                scope_key=row.scope_key,
                prior_assessment_id=row.id,
                prior_assessment_digest=row.digest,
                new_assessment_id=None,
                new_assessment_digest=None,
                requested_by_reference=actor,
                requested_at=utc(now),
                snapshot=snapshot_json(reassessment),
                digest=reassessment.digest,
            )
        )
        if updated_review is not None and updated_review != prior_review and r_row is not None:
            new_ev = updated_review.history[-1]
            ev_id = uuid4()
            session.add(
                PY16ReviewEventRecord(
                    id=ev_id,
                    review_id=updated_review.review_id,
                    dispute_id=dispute_id,
                    revision=new_ev.revision,
                    action=new_ev.action.value,
                    disposition=new_ev.disposition.value if new_ev.disposition else None,
                    actor_reference=actor,
                    occurred_at=utc(now),
                    previous_digest=prev_rev_digest,
                    snapshot=snapshot_json(new_ev),
                    digest=snapshot_digest(new_ev),
                )
            )
            upd = session.execute(
                update(PY16ReviewPackageRecord)
                .where(
                    PY16ReviewPackageRecord.review_id == r_row.review_id,
                    PY16ReviewPackageRecord.revision == prior_review.revision,
                    PY16ReviewPackageRecord.package_digest == prior_review.package_digest,
                )
                .values(
                    state=updated_review.state.value,
                    disposition=updated_review.disposition.value if updated_review.disposition else None,
                    revision=updated_review.revision,
                    package_digest=updated_review.package_digest,
                    snapshot=snapshot_json(updated_review),
                )
            )
            if upd.rowcount != 1:
                fail("stale_review_head")

        h_upd = session.execute(
            update(PY16AssessmentHead)
            .where(
                PY16AssessmentHead.dispute_id == dispute_id,
                PY16AssessmentHead.scope_key == row.scope_key,
                PY16AssessmentHead.revision == body.expected_head_revision,
                PY16AssessmentHead.digest == body.expected_head_digest,
            )
            .values(reassessment_pending=True, updated_at=utc(now))
        )
        if h_upd.rowcount != 1:
            fail("stale_assessment_head")

        view = reassessment.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "reassessment.request", body, view, reassessment.reassessment_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "reassessment.request", checked, grant_provider)
        check_evidence(session, actor, scope, retained_refs(audit) | frozenset(body.evidence_references), checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def create_queue_op(session, actor: str, dispute_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        lock_dispute(session, dispute_id)
        row, scope, audit, _ = load_assessment(session, body.assessment_id)
        if row.dispute_id != dispute_id or row.revision != body.assessment_revision or row.digest != body.assessment_digest:
            fail("assessment_binding_mismatch")
        payer_org_id = authorize_read(session, actor, scope, "queue.manage", now, grant_provider)
        previous = replay(session, actor, scope, key, "queue.create", body)
        if previous is not None:
            check_evidence(session, actor, scope, retained_refs(audit), checked_time(now, clock), providers[2])
            session.rollback()
            return previous
        blockers, actions = _load_blockers_and_actions(session, row)
        qpkg = create_py16_queue_package(
            audit,
            dispute_id=dispute_id,
            payer_organization_id=payer_org_id,
            scope_key=row.scope_key,
            assessment_revision=row.revision,
            assessment_digest=row.digest,
            assessment_actor_reference=row.actor_reference,
            blocker_count=_open_blocker_count(blockers, actions),
        )
        session.add(
            PY16EscalationQueueRecord(
                queue_entry_id=qpkg.queue_entry_id,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                scope_key=row.scope_key,
                assessment_id=qpkg.assessment_id,
                queue_type=qpkg.queue_type.value,
                queue_state=qpkg.queue_state.value,
                assigned_to_reference=None,
                revision=qpkg.revision,
                package_digest=qpkg.package_digest,
                snapshot=snapshot_json(qpkg),
            )
        )
        view = qpkg.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "queue.create", body, view, qpkg.queue_entry_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "queue.manage", checked, grant_provider)
        check_evidence(session, actor, scope, retained_refs(audit), checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def _load_queue(session, queue_entry_id: UUID):
    q_row = session.get(PY16EscalationQueueRecord, queue_entry_id, populate_existing=True)
    if q_row is None:
        fail("not_found", 404)
    qpkg = PY16QueuePackage.model_validate(restore_snapshot(q_row.snapshot))
    if (
        qpkg.package_digest != q_row.package_digest
        or qpkg.revision != q_row.revision
        or qpkg.queue_state.value != q_row.queue_state
        or qpkg.assigned_to_reference != q_row.assigned_to_reference
    ):
        fail("queue_storage_integrity", 503)
    events = session.scalars(
        select(PY16EscalationQueueEventRecord)
        .where(PY16EscalationQueueEventRecord.queue_entry_id == queue_entry_id)
        .order_by(PY16EscalationQueueEventRecord.revision)
        .execution_options(populate_existing=True)
    ).all()
    prev = "0" * 64
    if len(events) != len(qpkg.history):
        fail("queue_history_integrity", 503)
    for idx, (ev_row, ev_model) in enumerate(zip(events, qpkg.history), start=1):
        data = restore_snapshot(ev_row.snapshot)
        if (
            ev_row.revision != idx
            or ev_row.previous_digest != prev
            or snapshot_digest(data) != ev_row.digest
            or snapshot_digest(ev_model.model_dump(mode="python")) != snapshot_digest(data)
        ):
            fail("queue_history_integrity", 503)
        prev = ev_row.digest
    return q_row, qpkg, prev


def list_queues_op(session, actor: str, dispute_id: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    rows = session.scalars(
        select(PY16EscalationQueueRecord)
        .where(PY16EscalationQueueRecord.dispute_id == dispute_id)
        .order_by(PY16EscalationQueueRecord.queue_entry_id)
        .limit(201)
    ).all()
    if len(rows) > 200:
        fail("history_limit", 422)
    if not rows:
        fail("not_found", 404)
    output = []
    for q_row in rows:
        _, qpkg, _ = _load_queue(session, q_row.queue_entry_id)
        _, scope, audit, _ = load_assessment(session, qpkg.assessment_id)
        authorize_read(session, actor, scope, "queue.read", now, grant_provider)
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "queue.read", checked, grant_provider)
        check_evidence(session, actor, scope, retained_refs(audit), checked, evidence_provider)
        output.append(qpkg.model_dump(mode="python"))
    return output


def transition_queue_op(session, actor: str, queue_entry_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        q_row = session.get(PY16EscalationQueueRecord, queue_entry_id, populate_existing=True)
        if q_row is None:
            fail("not_found", 404)
        lock_dispute(session, q_row.dispute_id)
        q_row, qpkg, prev_digest = _load_queue(session, queue_entry_id)
        row, scope, audit, _ = load_assessment(session, qpkg.assessment_id)
        payer_org_id = authorize_read(session, actor, scope, "queue.manage", now, grant_provider)
        previous = replay(session, actor, scope, key, "queue.transition", body)
        if previous is not None:
            check_evidence(
                session,
                actor,
                scope,
                retained_refs(audit) | frozenset(body.evidence_references),
                checked_time(now, clock),
                providers[2],
            )
            session.rollback()
            return previous

        updated = apply_py16_queue_transition(
            qpkg,
            actor_reference=actor,
            occurred_at=now,
            expected_revision=body.expected_revision,
            expected_package_digest=body.expected_package_digest,
            assessment_id=body.assessment_id,
            assessment_revision=body.assessment_revision,
            assessment_digest=body.assessment_digest,
            action=body.action,
            rationale=body.rationale,
            evidence_references=body.evidence_references,
            target_assignee_reference=body.target_assignee_reference,
            assignee_verifier=lambda target, at: has_active_member_grants(
                session, target, scope, "queue.manage", at, payer_org_id
            ),
            evidence_verifier=lambda sub, refs, at: providers[2](session, sub, scope, refs, at) is True
            if providers[2] is not None
            else False,
        )
        new_ev = updated.history[-1]
        ev_id = uuid4()
        session.add(
            PY16EscalationQueueEventRecord(
                id=ev_id,
                queue_entry_id=queue_entry_id,
                dispute_id=row.dispute_id,
                revision=new_ev.revision,
                action=new_ev.action.value,
                actor_reference=actor,
                occurred_at=utc(now),
                previous_digest=prev_digest,
                snapshot=snapshot_json(new_ev),
                digest=snapshot_digest(new_ev),
            )
        )
        upd = session.execute(
            update(PY16EscalationQueueRecord)
            .where(
                PY16EscalationQueueRecord.queue_entry_id == queue_entry_id,
                PY16EscalationQueueRecord.revision == body.expected_revision,
                PY16EscalationQueueRecord.package_digest == body.expected_package_digest,
            )
            .values(
                queue_type=updated.queue_type.value,
                queue_state=updated.queue_state.value,
                assigned_to_reference=updated.assigned_to_reference,
                revision=updated.revision,
                package_digest=updated.package_digest,
                snapshot=snapshot_json(updated),
            )
        )
        if upd.rowcount != 1:
            fail("stale_queue_head")

        view = updated.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "queue.transition", body, view, ev_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "queue.manage", checked, grant_provider)
        check_evidence(session, actor, scope, retained_refs(audit) | frozenset(body.evidence_references), checked, providers[2])
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def prepare_handoff_op(session, actor: str, dispute_id: UUID, body, key: str, now: datetime, providers, grant_provider=None, clock=None):
    try:
        lock_dispute(session, dispute_id)
        row, scope, audit, _ = load_assessment(session, body.assessment_id)
        if (
            row.dispute_id != dispute_id
            or row.revision != body.assessment_revision
            or row.digest != body.assessment_digest
        ):
            fail("assessment_binding_mismatch")
        payer_org_id = authorize_read(session, actor, scope, "handoff.prepare", now, grant_provider)
        role = resolved_role(session, actor, scope, "handoff.prepare", payer_org_id)

        previous = replay(session, actor, scope, key, "handoff.prepare", body)
        if previous is not None:
            check_evidence(session, actor, scope, retained_refs(audit), checked_time(now, clock), providers[2])
            session.rollback()
            return previous

        head = session.get(PY16AssessmentHead, (dispute_id, row.scope_key), populate_existing=True)
        if head is None or head.revision != body.expected_head_revision or head.digest != body.expected_head_digest:
            fail("stale_assessment_head")

        r_row, review_pkg, _ = _load_review(session, body.review_id)
        if r_row.package_digest != body.review_package_digest or review_pkg.dispute_id != dispute_id:
            fail("review_binding_mismatch")

        blockers, actions = _load_blockers_and_actions(session, row)
        pin_rows = session.scalars(
            select(PY16SourcePinRecord).where(PY16SourcePinRecord.assessment_id == row.id)
        ).all()
        upstream_pins = {p.source_name: p.payload_digest for p in pin_rows}

        runtime = checked_runtime(session, actor, scope, row.id, audit.evaluation_at, body, providers)
        _, provider_verifier, evidence_provider, policy_verifier = providers
        records = read_canonical_records(session, scope)
        rec_digest = snapshot_digest(records)

        def check_providers(sub, sc, pins_map, at):
            if (
                provider_verifier(
                    session,
                    sub,
                    "canonical",
                    runtime.context.canonical_provider_reference,
                    sc,
                    str(sc.dispute_id),
                    rec_digest,
                    rec_digest,
                    at,
                )
                is not True
            ):
                return False
            for pin in runtime.context.pins:
                if (
                    pins_map.get(pin.source) != pin.payload_digest
                    or provider_verifier(
                        session,
                        sub,
                        pin.source,
                        pin.provider_reference,
                        sc,
                        pin.assessment_id,
                        pin.payload_digest,
                        pin.snapshot_digest,
                        at,
                    )
                    is not True
                ):
                    return False
            return True

        handoff = prepare_py16_downstream_handoff(
            audit,
            scope=scope,
            scope_key=row.scope_key,
            assessment_revision=row.revision,
            assessment_digest=row.digest,
            current_head_revision=head.revision,
            current_head_digest=head.digest,
            review_package=review_pkg,
            upstream_pins=upstream_pins,
            prepared_by_reference=actor,
            prepared_by_role=role,
            prepared_at=now,
            rationale=body.rationale,
            open_blocker_count=_open_blocker_count(blockers, actions),
            has_active_reassessment=bool(head.reassessment_pending),
            grant_verifier=lambda sub, sc, at: has_active_member_grants(
                session, sub, sc, "handoff.prepare", at, payer_org_id
            ),
            policy_verifier=lambda sub, sc, bdigest, gdigest, at: policy_verifier(
                session, sub, sc, bdigest, gdigest, at
            )
            is True,
            evidence_verifier=lambda sub, sc, refs, at: evidence_provider(session, sub, sc, refs, at) is True,
            provider_verifier=check_providers,
        )
        session.add(
            PY16HandoffRecord(
                handoff_id=handoff.handoff_id,
                dispute_id=dispute_id,
                payer_organization_id=payer_org_id,
                scope_key=row.scope_key,
                assessment_id=row.id,
                assessment_revision=row.revision,
                assessment_digest=row.digest,
                review_id=handoff.review_id,
                review_package_digest=handoff.review_package_digest,
                bundle_digest=handoff.bundle_digest,
                release_digest=handoff.release_digest,
                status=handoff.status.value,
                prepared_by_reference=actor,
                prepared_at=utc(now),
                is_submission_authorization=False,
                snapshot=snapshot_json(handoff),
                handoff_digest=handoff.handoff_digest,
            )
        )
        view = handoff.model_dump(mode="python")
        receipt_and_audit(session, actor, scope, key, "handoff.prepare", body, view, handoff.handoff_id, now)
        session.flush()
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "handoff.prepare", checked, grant_provider)
        check_evidence(session, actor, scope, frozenset(handoff.verified_evidence_references), checked, evidence_provider)
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def read_history_op(session, actor: str, dispute_id: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    rows = session.scalars(
        select(PY16AssessmentRecord)
        .where(PY16AssessmentRecord.dispute_id == dispute_id)
        .order_by(PY16AssessmentRecord.revision, PY16AssessmentRecord.id)
        .limit(201)
    ).all()
    if len(rows) > 200:
        fail("history_limit", 422)
    if not rows:
        fail("not_found", 404)
    assessments = []
    target_scope_key = rows[-1].scope_key
    refs: set[str] = set()
    scopes: dict[str, CanonicalReadinessScope] = {}
    for row in rows:
        _, scope, audit, view = load_assessment(session, row.id)
        authorize_read(session, actor, scope, "history.read", now, grant_provider)
        scopes[row.scope_key] = scope
        refs.update(retained_refs(audit))
        assessments.append(view)

    re_rows = session.scalars(
        select(PY16ReassessmentEventRecord)
        .where(PY16ReassessmentEventRecord.dispute_id == dispute_id)
        .order_by(PY16ReassessmentEventRecord.requested_at)
        .execution_options(populate_existing=True)
    ).all()
    reassessments = []
    for rr in re_rows:
        rec = PY16ReassessmentRecord.model_validate(restore_snapshot(rr.snapshot))
        if rec.digest != rr.digest:
            fail("reassessment_integrity", 503)
        refs.update(rec.evidence_references)
        reassessments.append(rec.model_dump(mode="python"))

    h_rows = session.scalars(
        select(PY16HandoffRecord)
        .where(PY16HandoffRecord.dispute_id == dispute_id)
        .order_by(PY16HandoffRecord.prepared_at)
        .execution_options(populate_existing=True)
    ).all()
    handoffs = []
    for hr in h_rows:
        data = restore_snapshot(hr.snapshot)
        if hr.is_submission_authorization or snapshot_digest({k: v for k, v in data.items() if k != "handoff_digest"}) != hr.handoff_digest:
            fail("handoff_integrity", 503)
        handoffs.append(data)

    checked = checked_time(now, clock)
    for sc in scopes.values():
        authorize_read(session, actor, sc, "history.read", checked, grant_provider)
        check_evidence(session, actor, sc, frozenset(refs), checked, evidence_provider)
    return {
        "dispute_id": dispute_id,
        "scope_key": target_scope_key,
        "assessments": assessments,
        "reassessments": reassessments,
        "handoffs": handoffs,
    }


def read_audit_op(session, actor: str, dispute_id: UUID, now: datetime, evidence_provider, grant_provider=None, clock=None):
    rows = session.scalars(
        select(PY16AuditEvent)
        .where(PY16AuditEvent.dispute_id == dispute_id)
        .order_by(PY16AuditEvent.created_at, PY16AuditEvent.id)
        .limit(201)
    ).all()
    if not rows:
        fail("not_found", 404)
    if len(rows) > 200:
        fail("history_limit", 422)
    output = []
    for row in rows:
        assessment = session.scalar(
            select(PY16AssessmentRecord)
            .where(PY16AssessmentRecord.dispute_id == dispute_id, PY16AssessmentRecord.scope_key == row.scope_key)
            .order_by(PY16AssessmentRecord.revision.desc())
        )
        if assessment is None:
            fail("audit_resource_scope_integrity", 503)
        _, scope, audit, _ = load_assessment(session, assessment.id)
        authorize_read(session, actor, scope, "audit.read", now, grant_provider)
        refs = retained_refs(audit)
        check_evidence(session, actor, scope, refs, now, evidence_provider)
        data = restore_snapshot(row.snapshot)
        cols = {
            "id": row.id,
            "dispute_id": row.dispute_id,
            "scope_key": row.scope_key,
            "subject": row.subject,
            "operation": row.operation,
            "resource_id": row.resource_id,
            "created_at": utc(row.created_at),
        }
        if snapshot_digest(data) != row.digest or any(data.get(k) != v for k, v in cols.items()):
            fail("audit_integrity", 503)
        checked = checked_time(now, clock)
        authorize_read(session, actor, scope, "audit.read", checked, grant_provider)
        check_evidence(session, actor, scope, refs, checked, evidence_provider)
        output.append({**data, "digest": row.digest})
    return output
