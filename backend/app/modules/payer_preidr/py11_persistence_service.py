"""Atomic governed batching and review; no legacy execution fallback."""
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json, restore_snapshot
from .agents.py11_batching.canonical_adapter import read_canonical_records, prepare_canonical_batch
from .agents.py11_batching.governance_service import run_governed_py11, PRODUCTION_BATCH_REGISTRY
from .agents.py11_batching.governance_schemas import BatchEvaluationSnapshot, TrustedBatchGovernanceContext
from .agents.py11_batching.integration_schemas import CanonicalBatchScope, TrustedBatchContext
from .agents.py11_batching.schemas import BatchAssessmentRequest, BatchingConfig
from .py07_canonical_models import CanonicalDocument
from .py07_security import api_error
from .py11_api_schemas import BatchAssessmentView, BatchReviewView
from .py11_persistence_models import (
    PY11Assessment, PY11ScopeMember, PY11AssessmentHead, PY11Review, PY11ReviewRevision,
    PY11AuditEvent, PY11Idempotency,
)
from .py11_providers import BatchRuntime
from .py11_security import authorize, lock_dispute, scope_key


def canonical_scope(dispute_id, lines):
    return CanonicalBatchScope(dispute_id=dispute_id, lines=tuple(sorted(lines, key=lambda item: str(item.line_id))))


def references(value):
    """Collect retained evidence, including nested trusted upstream/source facts."""
    if hasattr(value, 'model_dump'):
        value = value.model_dump(mode='json')
    refs = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {'evidence_references', 'source_references', 'verified_evidence_references',
                       'verified_scope_evidence_references'}:
                refs.update(item)
            elif key == 'source_reference' and isinstance(item, str):
                refs.add(item)
            if key.endswith('_snapshot') and isinstance(item, str):
                refs.update(references(restore_snapshot(item)))
            else:
                refs.update(references(item))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            refs.update(references(item))
    return frozenset(refs)


def evidence_access(session, actor, scope, refs, now, provider):
    for ref in refs:
        try:
            identifier = UUID(ref)
        except ValueError:
            continue
        doc = session.get(CanonicalDocument, identifier, populate_existing=True)
        if doc is not None and (doc.dispute_id != scope.dispute_id or doc.visibility != 'SHARED'):
            raise api_error(403, 'evidence_access_denied', 'Referenced evidence is unavailable or unauthorized.')
    if refs:
        try:
            allowed = provider(session, actor, scope, frozenset(refs), now) if provider else False
        except Exception:
            raise api_error(503, 'evidence_unavailable', 'Trusted evidence visibility is unavailable.') from None
        if allowed is not True:
            raise api_error(403, 'evidence_access_denied', 'Trusted evidence visibility is unavailable or denied.')
    clean(session)


def clean(session):
    if session.new or session.dirty or session.deleted:
        raise api_error(503, 'provider_has_pending_writes', 'Trusted providers must be read-only.')


def _runtime(session, actor, scope, identifier, evaluation_at, checked_at, correlation, provider):
    if provider is None:
        raw = BatchRuntime(request=BatchAssessmentRequest(dispute_id=str(scope.dispute_id), assessment_id=identifier,
            assessment_timestamp=evaluation_at, correlation_id=correlation,
            line_items=[{'line_item_id': str(member.line_id)} for member in scope.lines]),
            context=TrustedBatchContext(scope=scope, evaluation_at=evaluation_at),
            governance=TrustedBatchGovernanceContext(evaluation_at=evaluation_at), registry=PRODUCTION_BATCH_REGISTRY)
    else:
        try:
            raw = provider(session, actor, scope, identifier, evaluation_at, checked_at)
        except HTTPException:
            raise
        except Exception:
            raise api_error(503, 'trusted_runtime_unavailable', 'Trusted batching context is unavailable.') from None
    if not isinstance(raw, BatchRuntime):
        raise api_error(503, 'trusted_runtime_unavailable', 'Typed trusted batching context is required.')
    result = BatchRuntime.model_validate(raw.model_dump(mode='python'))
    request = result.request
    if (request.dispute_id != str(scope.dispute_id) or request.assessment_id != identifier
            or request.assessment_timestamp != evaluation_at or result.context.scope != scope
            or result.context.evaluation_at != evaluation_at or result.governance.evaluation_at != evaluation_at
            or {item.line_item_id for item in request.line_items} != {str(member.line_id) for member in scope.lines}):
        raise api_error(503, 'trusted_scope_mismatch', 'Trusted runtime identity does not match canonical selection.')
    for pin in result.context.pins:
        if pin.valid_until <= checked_at:
            raise api_error(409, 'stale_upstream', 'Upstream authority expired; reassess with current context.')
    for fact in result.governance.scope_facts:
        if fact.valid_until is not None and fact.valid_until <= checked_at:
            raise api_error(409, 'stale_governance', 'Applicability evidence expired.')
    for bundle in result.registry.bundles:
        if bundle.digest in result.governance.released_bundle_digests and bundle.review_due_at is not None and bundle.review_due_at <= checked_at:
            raise api_error(409, 'stale_governance', 'Released policy review expired.')
    # Correlation is caller metadata, not provider authority.
    result = result.model_copy(update={'request': request.model_copy(update={'correlation_id': correlation})})
    clean(session)
    return result


def _check_canonical(session, scope, request, timezone=None):
    rows = read_canonical_records(session, scope)
    prepared, findings, _ = prepare_canonical_batch(request, scope, rows, BatchingConfig(governing_timezone=timezone))
    if prepared is None or findings:
        raise api_error(422, 'canonical_scope_mismatch', 'Canonical ownership or facts are missing or contradictory.')
    return rows


def _stored(session, row):
    if row is None:
        raise api_error(404, 'not_found', 'Assessment is unavailable.')
    view = BatchAssessmentView.model_validate(restore_snapshot(row.response_snapshot))
    payload = view.model_dump(mode='python', exclude={'digest'})
    audit = BatchEvaluationSnapshot.model_validate(restore_snapshot(row.governance_snapshot))
    if (snapshot_digest(payload) != view.digest or view.digest != row.assessment_digest
            or (view.assessment_id, view.dispute_id, view.scope_key, view.revision) !=
               (row.id, row.dispute_id, row.scope_key, row.revision)
            or view.scope.dispute_id != row.dispute_id or scope_key(view.scope) != row.scope_key
            or view.assessment.assessment_id != row.id or view.assessment.dispute_id != str(row.dispute_id)
            or snapshot_digest(audit) != view.governance_digest
            or view.runtime_digest != row.runtime_digest
            or audit.result_snapshot != snapshot_json(view.assessment)):
        raise ValueError('stored batching snapshot integrity failure')
    members = session.scalars(select(PY11ScopeMember).where(PY11ScopeMember.assessment_id == row.id)).all()
    actual = {(item.claim_id, item.line_id, item.cycle_id, item.dispute_id, item.scope_key) for item in members}
    expected = {(item.claim_id, item.line_id, item.negotiation_cycle_id, row.dispute_id, row.scope_key) for item in view.scope.lines}
    if actual != expected or len(members) != len(expected):
        raise ValueError('stored member scope integrity failure')
    if set(restore_snapshot(row.evidence_snapshot)) != set(references(audit)):
        raise ValueError('stored evidence integrity failure')
    events = session.scalars(select(PY11AuditEvent).where(PY11AuditEvent.assessment_id == row.id,
        PY11AuditEvent.operation == 'assessment.execute', PY11AuditEvent.review_id.is_(None))).all()
    if len(events) != 1:
        raise ValueError('assessment audit missing or ambiguous')
    payload = restore_snapshot(events[0].payload_snapshot)
    if (payload != {'digest':view.digest, 'revision':view.revision}
            or snapshot_digest(payload) != events[0].payload_digest or events[0].actor_reference != row.actor_reference):
        raise ValueError('assessment audit integrity failure')
    return view


def _read(session, actor, row, now, evidence, grants=None, permission='assessment.read'):
    view = _stored(session, row)
    authorize(session, actor, view.scope, permission, now, conceal=True, provider=grants)
    evidence_access(session, actor, view.scope, references(restore_snapshot(row.governance_snapshot)), now, evidence)
    return view


def _audit(session, identifier, actor, operation, now, payload, review_id=None, revision=None):
    session.add(PY11AuditEvent(id=uuid4(), assessment_id=identifier, review_id=review_id, revision=revision,
        actor_reference=actor, operation=operation, occurred_at=now, payload_snapshot=snapshot_json(payload),
        payload_digest=snapshot_digest(payload)))


def _key(key):
    if not isinstance(key, str) or not key or key != key.strip() or len(key) > 128:
        raise api_error(422, 'invalid_idempotency_key', 'A bounded nonblank idempotency key is required.')


def _record(session, actor, operation, key, dispute_id, request_digest, response):
    session.add(PY11Idempotency(actor_reference=actor, operation=operation, request_key=key,
        dispute_id=dispute_id, request_digest=request_digest, response_snapshot=snapshot_json(response)))


def _replay(session, actor, operation, key, digest):
    record = session.get(PY11Idempotency, (actor, operation, key), populate_existing=True)
    if record is None:
        return None
    if record.request_digest != digest:
        raise api_error(409, 'idempotency_conflict', 'Idempotency key belongs to different input.')
    return restore_snapshot(record.response_snapshot)


def _current(session, view):
    head = session.get(PY11AssessmentHead, (view.dispute_id, view.scope_key), populate_existing=True)
    if head is None or head.assessment_id != view.assessment_id or head.assessment_digest != view.digest or head.revision != view.revision:
        raise api_error(409, 'stale_assessment', 'Review requires the current scoped assessment.')


def assess_batches(session, actor, dispute_id, body, key, clock, *, runtime=None, evidence=None, grants=None):
    _key(key)
    scope = canonical_scope(dispute_id, body.lines)
    request_digest = snapshot_digest((str(dispute_id), body.model_copy(update={'lines': scope.lines})))
    try:
        lock_dispute(session, dispute_id)
        now = clock()
        authorize(session, actor, scope, 'assessment.execute', now, provider=grants)
        replay = _replay(session, actor, 'assessment.execute', key, request_digest)
        if replay is not None:
            retained = BatchAssessmentView.model_validate(replay)
            view = _read(session, actor, session.get(PY11Assessment, retained.assessment_id), now, evidence, grants)
            if snapshot_json(view) != snapshot_json(replay):
                raise ValueError('idempotency snapshot mismatch')
            session.commit()
            return view
        selected_key = scope_key(scope)
        head = session.get(PY11AssessmentHead, (dispute_id, selected_key), populate_existing=True)
        if (head.revision if head else 0) != body.expected_head_revision or (head.assessment_digest if head else None) != body.expected_head_digest:
            raise api_error(409, 'stale_assessment_head', 'Assessment head changed.')
        identifier = uuid4()
        # Ownership is validated before calling trusted upstream integrations.
        minimal = BatchAssessmentRequest(dispute_id=str(dispute_id), assessment_id=identifier, assessment_timestamp=now,
            correlation_id=body.correlation_id, line_items=[{'line_item_id': str(item.line_id)} for item in scope.lines])
        _check_canonical(session, scope, minimal)
        prepared = _runtime(session, actor, scope, identifier, now, now, body.correlation_id, runtime)
        rows = _check_canonical(session, scope, prepared.request, prepared.governance.governing_timezone)
        result = run_governed_py11(prepared.request, governance=prepared.governance, context=prepared.context,
            registry=prepared.registry, records=rows, py07=prepared.py07, py08=prepared.py08)
        refs = references(result.audit)
        evidence_access(session, actor, scope, refs, now, evidence)
        checked_at = clock()
        current = _runtime(session, actor, scope, identifier, now, checked_at, body.correlation_id, runtime)
        if snapshot_digest(current) != snapshot_digest(prepared):
            raise api_error(409, 'trusted_context_changed', 'Governance or upstream context changed; retry with current inputs.')
        current_rows = _check_canonical(session, scope, prepared.request, prepared.governance.governing_timezone)
        if current_rows != rows:
            raise api_error(409, 'canonical_context_changed', 'Canonical records changed during evaluation.')
        authorize(session, actor, scope, 'assessment.execute', checked_at, provider=grants)
        evidence_access(session, actor, scope, refs, checked_at, evidence)
        clean(session)
        data = dict(assessment_id=identifier, dispute_id=dispute_id, scope=scope, scope_key=selected_key,
            revision=body.expected_head_revision + 1, created_at=now, assessment=result.assessment,
            governance_digest=snapshot_digest(result.audit), runtime_digest=snapshot_digest(prepared))
        view = BatchAssessmentView(**data, digest=snapshot_digest(data))
        session.add(PY11Assessment(id=identifier, dispute_id=dispute_id, scope_key=selected_key, revision=view.revision,
            actor_reference=actor, created_at=now, assessment_digest=view.digest, response_snapshot=snapshot_json(view),
            governance_snapshot=snapshot_json(result.audit), runtime_digest=view.runtime_digest,
            evidence_snapshot=snapshot_json(sorted(refs))))
        session.flush()
        for member in scope.lines:
            session.add(PY11ScopeMember(assessment_id=identifier, dispute_id=dispute_id, scope_key=selected_key,
                claim_id=member.claim_id, line_id=member.line_id, cycle_id=member.negotiation_cycle_id))
        if head is None:
            session.add(PY11AssessmentHead(dispute_id=dispute_id, scope_key=selected_key, assessment_id=identifier,
                assessment_digest=view.digest, revision=view.revision))
        else:
            changed = session.execute(update(PY11AssessmentHead).where(PY11AssessmentHead.dispute_id == dispute_id,
                PY11AssessmentHead.scope_key == selected_key, PY11AssessmentHead.revision == body.expected_head_revision,
                PY11AssessmentHead.assessment_digest == body.expected_head_digest).values(
                    assessment_id=identifier, assessment_digest=view.digest, revision=view.revision))
            if changed.rowcount != 1:
                raise api_error(409, 'stale_assessment_head', 'Assessment head changed.')
        _audit(session, identifier, actor, 'assessment.execute', now, {'digest': view.digest, 'revision': view.revision})
        _record(session, actor, 'assessment.execute', key, dispute_id, request_digest, view)
        session.commit()
        return view
    except IntegrityError:
        session.rollback()
        raise api_error(409, 'concurrent_update', 'Concurrent request changed this scope.') from None
    except Exception:
        session.rollback()
        raise


def read_assessment(session, actor, identifier, clock, *, evidence=None, grants=None):
    return _read(session, actor, session.get(PY11Assessment, identifier), clock(), evidence, grants)


def list_assessments(session, actor, dispute_id, clock, *, offset=0, limit=50, evidence=None, grants=None):
    if not 0 <= offset or not 1 <= limit <= 100:
        raise api_error(422, 'invalid_pagination', 'Invalid pagination.')
    # Filter before pagination so inaccessible scopes do not affect visible counts/order.
    from .py11_persistence_models import PY11AccessGrant
    member = PY11ScopeMember
    grant = PY11AccessGrant
    allowed = select(grant.member_key).where(grant.subject_reference == actor, grant.dispute_id == dispute_id,
        grant.permission == 'assessment.read', grant.active.is_(True), grant.valid_until > clock(),
        grant.role.in_(['ASSESSOR', 'REVIEWER', 'SUPERVISOR']), grant.policy_reference != '')
    # SQL checks each member's explicit identities; no grants on one line authorize others.
    authorized_member = select(grant.member_key).where(grant.subject_reference == actor,
        grant.dispute_id == member.dispute_id, grant.claim_id == member.claim_id, grant.line_id == member.line_id,
        (grant.cycle_id == member.cycle_id) | (grant.cycle_id.is_(None) & member.cycle_id.is_(None)),
        grant.member_key.in_(allowed), grant.permission == 'assessment.read').exists()
    unauthorized_member = select(member.line_id).where(member.assessment_id == PY11Assessment.id, ~authorized_member).exists()
    rows = session.scalars(select(PY11Assessment).where(PY11Assessment.dispute_id == dispute_id, ~unauthorized_member)
        .order_by(PY11Assessment.created_at.desc(), PY11Assessment.id.desc()).offset(offset).limit(limit)).all()
    return [_read(session, actor, row, clock(), evidence, grants) for row in rows]


def _package(data):
    result = BatchReviewView(**data, package_digest=snapshot_digest(data))
    if len(snapshot_json(result).encode('utf-8')) > 1_000_000:
        raise api_error(409, 'review_history_limit', 'Review package exceeds the technical storage budget.')
    return result


def _review(session, row):
    if row is None:
        raise api_error(404, 'not_found', 'Review is unavailable.')
    record = session.get(PY11ReviewRevision, (row.id, row.revision))
    if record is None:
        raise ValueError('review revision missing')
    view = BatchReviewView.model_validate(restore_snapshot(record.package_snapshot))
    if (view.package_digest != snapshot_digest(view.model_dump(mode='python', exclude={'package_digest'}))
            or view.package_digest != row.package_digest or record.package_digest != row.package_digest
            or (view.review_id, view.assessment_id, view.dispute_id, view.assessment_digest, view.revision, view.state) !=
               (row.id, row.assessment_id, row.dispute_id, row.assessment_digest, row.revision, row.state)):
        raise ValueError('review integrity failure')
    revisions = session.scalars(select(PY11ReviewRevision).where(PY11ReviewRevision.review_id == row.id)
        .order_by(PY11ReviewRevision.revision).limit(1002)).all()
    if len(revisions) != view.revision + 1 or len(revisions) > 1001:
        raise ValueError('review revision chain is incomplete or its head was rolled back')
    previous = None
    for index, item in enumerate(revisions):
        package = BatchReviewView.model_validate(restore_snapshot(item.package_snapshot))
        if (item.revision != index or package.revision != index or len(package.history) != index
                or package.package_digest != item.package_digest
                or package.package_digest != snapshot_digest(package.model_dump(mode='python', exclude={'package_digest'}))
                or (package.review_id, package.assessment_id, package.dispute_id, package.assessment_digest) !=
                   (row.id, row.assessment_id, row.dispute_id, row.assessment_digest)):
            raise ValueError('review revision chain integrity failure')
        if previous is not None:
            event = package.history[-1]
            if (package.history[:-1] != previous.history or event.get('expected_revision') != index-1
                    or event.get('expected_package_digest') != previous.package_digest
                    or event.get('assessment_digest') != row.assessment_digest
                    or event.get('assessment_id') != row.assessment_id):
                raise ValueError('review event assessment binding failure')
        audit = session.scalar(select(PY11AuditEvent).where(PY11AuditEvent.review_id == row.id, PY11AuditEvent.revision == index))
        if audit is None:
            raise ValueError('review audit missing')
        payload = restore_snapshot(audit.payload_snapshot)
        if (audit.assessment_id != row.assessment_id or snapshot_digest(payload) != audit.payload_digest
                or payload != {'package_digest': package.package_digest, 'history': package.history}):
            raise ValueError('review audit binding failure')
        previous = package
    return view


def _review_evidence(session, actor, assessment, review, now, evidence):
    evidence_access(session, actor, assessment.scope, references(review.history), now, evidence)


def read_review(session, actor, identifier, clock, *, evidence=None, grants=None):
    row = session.get(PY11Review, identifier)
    if row is None:
        raise api_error(404, 'not_found', 'Review is unavailable.')
    assessment = _read(session, actor, session.get(PY11Assessment, row.assessment_id), clock(), evidence, grants, 'review.read')
    review = _review(session, row)
    if assessment.digest != review.assessment_digest:
        raise ValueError('review assessment binding failure')
    _review_evidence(session, actor, assessment, review, clock(), evidence)
    return review


def mutate_review(session, actor, identifier, key, clock, *, body=None, evidence=None, grants=None, runtime=None):
    """Create a review or append one immutable, authorized transition."""
    _key(key)
    operation = 'review.create' if body is None else 'review.' + {'REQUEST_INFORMATION': 'request_information'}.get(body.action, body.action.lower())
    digest = snapshot_digest((str(identifier), body))
    try:
        if body is None:
            assessment_row = session.get(PY11Assessment, identifier)
            review_row = None
        else:
            review_row = session.get(PY11Review, identifier)
            assessment_row = session.get(PY11Assessment, review_row.assessment_id) if review_row else None
        if assessment_row is None:
            raise api_error(404, 'not_found', 'Assessment or review is unavailable.')
        # End the discovery read before reserving SQLite's writer; no writes occurred.
        dispute_id = assessment_row.dispute_id
        assessment_id = assessment_row.id
        if session.get_bind().dialect.name == 'sqlite':
            session.rollback()
        lock_dispute(session, dispute_id)
        assessment_row = session.get(PY11Assessment, assessment_id, populate_existing=True)
        now = clock()
        assessment = _read(session, actor, assessment_row, now, evidence, grants, operation)
        replay = _replay(session, actor, operation, key, digest)
        if replay is not None:
            replay_view = BatchReviewView.model_validate(replay)
            stored = session.get(PY11ReviewRevision, (replay_view.review_id, replay_view.revision))
            if stored is None or stored.package_snapshot != snapshot_json(replay_view):
                raise ValueError('idempotent review binding failure')
            # Reauthorize evidence in the entire current review, including later observations.
            current = _review(session, session.get(PY11Review, replay_view.review_id, populate_existing=True))
            _review_evidence(session, actor, assessment, current, clock(), evidence)
            session.commit()
            return replay_view
        _current(session, assessment)
        if body is None:
            if session.scalar(select(PY11Review).where(PY11Review.assessment_id == assessment.assessment_id)):
                raise api_error(409, 'review_exists', 'This assessment already has a review.')
            data = dict(review_id=uuid4(), dispute_id=dispute_id, assessment_id=assessment.assessment_id,
                assessment_digest=assessment.digest, revision=0, state='PENDING', history=(),
                is_legal_determination=False, is_submission_authorization=False)
            view = _package(data)
        else:
            review_row = session.get(PY11Review, identifier, populate_existing=True)
            previous = _review(session, review_row)
            if previous.revision >= 1000:
                raise api_error(409, 'review_history_limit', 'Review history requires an operational archival decision.')
            _review_evidence(session, actor, assessment, previous, now, evidence)
            if (body.expected_revision, body.expected_package_digest, body.assessment_digest) != (
                    previous.revision, previous.package_digest, assessment.digest):
                raise api_error(409, 'stale_review', 'Review or assessment digest changed.')
            transitions = {'START': ({'PENDING', 'NEEDS_MORE_INFORMATION'}, 'IN_REVIEW'),
                'OBSERVE': ({'IN_REVIEW'}, 'IN_REVIEW'), 'REQUEST_INFORMATION': ({'IN_REVIEW'}, 'NEEDS_MORE_INFORMATION'),
                'COMPLETE': ({'IN_REVIEW'}, 'COMPLETED'), 'CANCEL': ({'PENDING', 'IN_REVIEW', 'NEEDS_MORE_INFORMATION'}, 'CANCELLED')}
            states, target = transitions[body.action]
            if previous.state not in states:
                raise api_error(409, 'invalid_transition', 'Review action is invalid in the current state.')
            groups = {item.group_id for item in assessment.assessment.proposed_groups}
            if any(item.group_id not in groups for item in body.group_dispositions):
                raise api_error(422, 'invalid_group_binding', 'Disposition references a group outside this assessment.')
            evidence_access(session, actor, assessment.scope, body.evidence_references, now, evidence)
            event = dict(actor_reference=actor, occurred_at=now, assessment_id=assessment.assessment_id,
                **body.model_dump(mode='python'))
            data = previous.model_dump(mode='python', exclude={'package_digest'})
            data.update(revision=previous.revision + 1, state=target, history=(*previous.history, event))
            view = _package(data)
        # Final policy/evidence checks precede pending ORM writes.
        current_runtime = _runtime(session, actor, assessment.scope, assessment.assessment_id,
            assessment.created_at, clock(), assessment.assessment.correlation_id, runtime)
        if snapshot_digest(current_runtime) != assessment.runtime_digest:
            raise api_error(409, 'trusted_context_changed', 'Review requires reassessment against current trusted context.')
        _check_canonical(session, assessment.scope, current_runtime.request, current_runtime.governance.governing_timezone)
        authorize(session, actor, assessment.scope, operation, clock(), provider=grants)
        _review_evidence(session, actor, assessment, view, clock(), evidence)
        evidence_access(session, actor, assessment.scope, references(restore_snapshot(assessment_row.governance_snapshot)), clock(), evidence)
        if body is None:
            session.add(PY11Review(id=view.review_id, assessment_id=assessment.assessment_id, dispute_id=dispute_id,
                scope_key=assessment.scope_key, assessment_digest=assessment.digest, revision=0, state=view.state,
                package_digest=view.package_digest))
            session.flush()
        else:
            updated = session.execute(update(PY11Review).where(PY11Review.id == identifier,
                PY11Review.revision == body.expected_revision, PY11Review.package_digest == body.expected_package_digest)
                .values(revision=view.revision, package_digest=view.package_digest, state=view.state))
            if updated.rowcount != 1:
                raise api_error(409, 'stale_review', 'Review changed concurrently.')
        session.add(PY11ReviewRevision(review_id=view.review_id, revision=view.revision,
            package_snapshot=snapshot_json(view), package_digest=view.package_digest))
        _audit(session, assessment.assessment_id, actor, operation, now,
            {'package_digest': view.package_digest, 'history': view.history}, view.review_id, view.revision)
        _record(session, actor, operation, key, dispute_id, digest, view)
        session.commit()
        return view
    except IntegrityError:
        session.rollback()
        raise api_error(409, 'concurrent_update', 'Concurrent request changed this review.') from None
    except Exception:
        session.rollback()
        raise
