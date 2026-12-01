"""Transactional PY-07 storage and atomic review CAS; no client-supplied trust."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .py07_canonical_repository import (
    resolve_scope, scope_key, head_id, check_submitted_documents, check_evidence_links,
)
from .agents.py07_eligibility_pathway.adapters import read_canonical_dispute_snapshot as read_dispute_snapshot
from .agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from .agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from .agents.py07_eligibility_pathway.governance_schemas import FrozenGovernanceModel, restore_snapshot, snapshot_digest, snapshot_json
from .agents.py07_eligibility_pathway.governance_service import TrustedGovernanceContext, run_governed_py07
from .agents.py07_eligibility_pathway.pathway_service import screen_candidate_pathways
from .agents.py07_eligibility_pathway.review_schemas import (
    AutomatedReviewSnapshot, PY07HumanReviewPackage, ReviewAuthorizationSnapshot, ReviewCommand,
    ReviewIssueResolution, ReviewPermission, VerifiedReviewEvidence,
)
from .agents.py07_eligibility_pathway.review_service import (
    ReviewAuthorizationError, ReviewWorkflowError, TrustedReviewContext,
    _next_state, build_py07_review_snapshot, record_py07_review_action,
)
from .py07_canonical_models import CanonicalDispute as Dispute
from .py07_api_schemas import AssessmentResponse, ReviewResponse
from .py07_persistence_models import (
    PY07Assessment, PY07AssessmentHead, PY07AuditEvent, PY07CandidateResult,
    PY07Idempotency, PY07Review, PY07ReviewRevision,
)
from .py07_security import api_error, require_permissions, utc


ASSESSMENT_VALIDITY = timedelta(hours=24)  # Operational review freshness, not a legal deadline.


class ReviewEvidenceAttestations(FrozenGovernanceModel):
    authorized_verifier_references: frozenset[str] = frozenset()
    authorized_resolver_references: frozenset[str] = frozenset()
    evidence_receipts: tuple[VerifiedReviewEvidence, ...] = ()
    issue_resolutions: tuple[ReviewIssueResolution, ...] = ()


def _run_assessment(prepared, now):
    # Production registries and permissions stay empty. HTTP cannot supply rules,
    # release manifests, approval identities or test-fixture execution flags.
    return run_governed_py07(prepared.request, context=TrustedGovernanceContext(evaluation_at=now))


def _audit(session, assessment_id, subject, operation, now, payload, review_id=None, revision=None):
    session.add(PY07AuditEvent(id=uuid4(), assessment_id=assessment_id, review_id=review_id, revision=revision,
                             actor_reference=subject, operation=operation, occurred_at=now,
                             payload_snapshot=snapshot_json(payload), payload_digest=snapshot_digest(payload)))
    session.flush()


def _replay(record, digest, model):
    if record.request_digest != digest:
        raise api_error(409, "idempotency_conflict", "Idempotency key belongs to a different request.")
    if record.response_snapshot is None:
        raise api_error(409, "request_in_progress", "The original request has not completed.")
    return model.model_validate(restore_snapshot(record.response_snapshot))


def _check_snapshot_evidence(session, snapshot):
    from .agents.py07_eligibility_pathway.fact_schemas import EligibilityPreparationResult
    if snapshot.preparation_payload is not None:
        prepared = EligibilityPreparationResult.model_validate(restore_snapshot(snapshot.preparation_payload))
        check_evidence_links(session, UUID(snapshot.dispute_id),
            (e for fact in prepared.report.facts for observation in fact.observations
             for e in observation.original.provenance.evidence))


def _check_replay_evidence(session, result):
    assessment_id = result.assessment_id if hasattr(result, "assessment_id") else result.assessment.assessment_id
    row = load_assessment(session, assessment_id)
    _check_snapshot_evidence(session, AutomatedReviewSnapshot.model_validate(restore_snapshot(row.review_snapshot)))
    return result


def _mutate(session, subject, operation, key, dispute_id, data, permissions, response_model, work, clock):
    digest = snapshot_digest((operation, str(dispute_id), data))
    identity = (subject, operation, key)
    try:
        grants = require_permissions(session, subject, dispute_id, permissions, now=clock(), write=True)
        dispute = session.scalar(select(Dispute).where(Dispute.id == dispute_id).execution_options(populate_existing=True))
        if dispute is None:
            raise api_error(404, "dispute_not_found", "Dispute was not found.")
        existing = session.get(PY07Idempotency, identity)
        if existing is not None:
            if any(utc(g.valid_until) <= clock() for g in grants):
                raise api_error(403, "permission_denied", "Permission has expired.")
            return _check_replay_evidence(session, _replay(existing, digest, response_model))
        record = PY07Idempotency(actor_reference=subject, operation=operation, request_key=key,
                                  dispute_id=dispute_id, request_digest=digest)
        session.add(record)
        session.flush()  # Unique reservation serializes retries inside this transaction.
        result = work(dispute, grants)
        record.response_snapshot = snapshot_json(result)
        if any(utc(g.valid_until) <= clock() for g in grants):
            raise api_error(403, "permission_denied", "Permission has expired.")
        session.flush()
        session.commit()
        return result
    except IntegrityError:
        session.rollback()
        # Another transaction may have committed this actor/operation/key first.
        require_permissions(session, subject, dispute_id, permissions, now=clock())
        existing = session.get(PY07Idempotency, identity)
        if existing is not None:
            return _check_replay_evidence(session, _replay(existing, digest, response_model))
        raise api_error(503, "persistence_unavailable", "The transaction could not be persisted.") from None
    except HTTPException:
        session.rollback()
        raise
    except ReviewAuthorizationError:
        session.rollback()
        raise api_error(403, "review_not_authorized", "Review action is not authorized.") from None
    except ReviewWorkflowError as exc:
        session.rollback()
        status = 409 if exc.code in {"stale_assessment", "stale_review_update", "idempotency_conflict"} else 422
        raise api_error(status, exc.code, "Review action did not satisfy workflow requirements.") from None
    except (SQLAlchemyError, ValidationError):
        session.rollback()
        raise api_error(503, "persistence_unavailable", "PY-07 persistence is unavailable.") from None
    except Exception:
        session.rollback()
        raise api_error(500, "operation_failed", "PY-07 operation could not complete.") from None


def execute_assessment(session, subject, dispute_id, body, key, clock, *, base_request=None, prepare_review=False):
    from .py07_execution_schemas import PersistedPY07Execution
    def work(dispute, grants):
        now, assessment_id = clock(), base_request.assessment_id if base_request is not None else uuid4()
        claim, line, scope = resolve_scope(session, dispute, body.dispute_claim_id, body.line_item_id)
        key_scope = scope_key(claim.dispute_claim_id, line.line_item_id if line is not None else None)
        check_submitted_documents(session, dispute.id, body.observations)
        source = read_dispute_snapshot(session, scope, claim_id=claim.dispute_claim_id)
        if source.status != "available":
            raise api_error(503, "source_unavailable", "Required dispute data is unavailable.")
        observations = [{
            "scope": scope, "fact_path": item.fact_path, "availability": item.availability,
            "raw_value": item.raw_value, "competing_raw_values": item.competing_raw_values, "reason": item.reason,
            "provenance": {"source_system": "authenticated_submission", "source_reference": f"submission/{assessment_id}",
                           "observed_at": now, "evidence": item.evidence, "details": {"submitted_by_reference": subject}},
        } for item in body.observations]
        prepared = prepare_eligibility_request(scope, sources=[source], observations=observations,
                    base_request=base_request if base_request is not None else {
                        "dispute_id": str(dispute.id), "assessment_id": assessment_id,
                        "correlation_id": body.correlation_id or str(uuid4())})
        if prepared.request is None:
            raise api_error(422, "invalid_facts", "Submitted facts failed preparation or identity validation.")
        governed = _run_assessment(prepared, now)
        pathways = governed.pathway_screening or screen_candidate_pathways(prepared, scope)
        # The governed audit may omit optional pathway execution; keep that audit
        # unchanged and retain the separately screened empty-production companion.
        review_snapshot = build_py07_review_snapshot(governed.eligibility, preparation=prepared,
                                                     pathway_screening=pathways, governance_audit=governed.audit)
        created_at = clock()
        if created_at < governed.eligibility.assessment_timestamp:
            raise api_error(503, "clock_unavailable", "Assessment time could not be validated.")
        row = PY07Assessment(id=assessment_id, dispute_id=dispute.id, actor_reference=subject,
                             dispute_claim_id=claim.dispute_claim_id,
                             line_item_id=line.line_item_id if line is not None else None, scope_key=key_scope,
                             created_at=created_at, valid_until=created_at + ASSESSMENT_VALIDITY,
                             assessment_digest=review_snapshot.digest, preparation_snapshot=snapshot_json(prepared),
                             eligibility_snapshot=snapshot_json(governed.eligibility), governance_snapshot=snapshot_json(governed.audit),
                             review_snapshot=snapshot_json(review_snapshot), ruleset_version=governed.eligibility.ruleset_version)
        session.add(row)
        session.flush()
        session.add(PY07CandidateResult(assessment_id=assessment_id, payload_snapshot=snapshot_json(pathways),
                                       payload_digest=snapshot_digest(pathways)))
        head = session.get(PY07AssessmentHead, head_id(dispute.id, key_scope))
        if head is None:
            session.add(PY07AssessmentHead(id=head_id(dispute.id, key_scope), dispute_id=dispute.id,
                                           scope_key=key_scope, assessment_id=assessment_id,
                                           assessment_digest=review_snapshot.digest))
        else:
            head.assessment_id, head.assessment_digest = assessment_id, review_snapshot.digest
        _audit(session, assessment_id, subject, "assessment.execute", created_at,
               {"assessment_digest": review_snapshot.digest, "governance": governed.audit,
                "candidate_digest": snapshot_digest(pathways), "policy_references": tuple(g.policy_reference for g in grants)})
        assessment_response = AssessmentResponse(assessment_id=assessment_id, dispute_id=dispute.id, assessment_digest=review_snapshot.digest,
                                   dispute_claim_id=row.dispute_claim_id, line_item_id=row.line_item_id,
                                   created_at=created_at, valid_until=row.valid_until, ruleset_version=row.ruleset_version,
                                   eligibility=governed.eligibility, candidate_pathways=pathways, preparation=prepared.report)
        if prepare_review:
            return PersistedPY07Execution(assessment=assessment_response,
                review=_create_review_work(session, row, subject, grants, clock))
        return assessment_response
    permissions = {"assessment.execute", "assessment.read"}
    data = body.model_dump(mode="python")
    if prepare_review:
        permissions.update({"review.create", "review.read"})
        # Model defaults generate fresh IDs on each parse. They are execution
        # outputs, not changed client input; replay retains the first stored IDs.
        generated = {name for name in ("assessment_id", "correlation_id")
                     if base_request is not None and name not in base_request.model_fields_set}
        if "correlation_id" in generated:
            data.pop("correlation_id", None)
        data = {"submission": data, "base_request": base_request.model_dump(mode="python", exclude=generated)
                if base_request is not None else None}
    return _mutate(session, subject, "workflow.execute" if prepare_review else "assessment.execute", key, dispute_id, data,
                   permissions, PersistedPY07Execution if prepare_review else AssessmentResponse, work, clock)


def load_assessment(session, assessment_id):
    row = session.get(PY07Assessment, assessment_id)
    if row is None:
        raise api_error(404, "not_found", "Requested resource was not found.")
    return row


def read_assessment(session, subject, assessment_id, clock):
    row = load_assessment(session, assessment_id)
    require_permissions(session, subject, row.dispute_id, {"assessment.read"}, now=clock(), conceal=True)
    candidates = session.get(PY07CandidateResult, assessment_id)
    from .agents.py07_eligibility_pathway.fact_schemas import EligibilityPreparationResult
    from .agents.py07_eligibility_pathway.pathway_schemas import PathwayScreeningResult
    from .agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
    if candidates is None or snapshot_digest(restore_snapshot(candidates.payload_snapshot)) != candidates.payload_digest:
        raise api_error(503, "snapshot_unavailable", "Stored assessment snapshot is unavailable.")
    snapshot = AutomatedReviewSnapshot.model_validate(restore_snapshot(row.review_snapshot))
    _check_snapshot_evidence(session, snapshot)
    if (snapshot.digest != row.assessment_digest or snapshot.assessment_id != row.id
            or snapshot.dispute_id != str(row.dispute_id) or snapshot.eligibility_payload != row.eligibility_snapshot
            or snapshot.preparation_payload != row.preparation_snapshot or snapshot.governance_payload != row.governance_snapshot
            or snapshot.pathway_payload != candidates.payload_snapshot):
        raise api_error(503, "snapshot_unavailable", "Stored assessment snapshot is unavailable.")
    return AssessmentResponse(assessment_id=row.id, dispute_id=row.dispute_id, assessment_digest=row.assessment_digest,
                              dispute_claim_id=row.dispute_claim_id, line_item_id=row.line_item_id,
                              created_at=utc(row.created_at), valid_until=utc(row.valid_until), ruleset_version=row.ruleset_version,
                              eligibility=EligibilityAssessmentResponse.model_validate(restore_snapshot(row.eligibility_snapshot)),
                              candidate_pathways=PathwayScreeningResult.model_validate(restore_snapshot(candidates.payload_snapshot)),
                              preparation=EligibilityPreparationResult.model_validate(restore_snapshot(row.preparation_snapshot)).report)


def _require_current_assessment(session, row, now):
    head = session.get(PY07AssessmentHead, head_id(row.dispute_id, row.scope_key), populate_existing=True)
    if head is None or head.assessment_id != row.id or head.assessment_digest != row.assessment_digest or utc(row.valid_until) <= now:
        raise api_error(409, "stale_assessment", "A newer or fresh assessment is required.")


def _review_response(row, package):
    return ReviewResponse(review_id=row.id, dispute_id=row.dispute_id, assessment_id=row.assessment_id,
                           revision=package.revision, package_digest=package.digest, package=package)


def _create_review_work(session, row, subject, grants, clock):
    now = clock()
    _require_current_assessment(session, row, now)
    snapshot = AutomatedReviewSnapshot.model_validate(restore_snapshot(row.review_snapshot))
    _check_snapshot_evidence(session, snapshot)
    if snapshot.digest != row.assessment_digest:
        raise api_error(503, "snapshot_unavailable", "Stored assessment snapshot is unavailable.")
    review_id = uuid4()
    package = PY07HumanReviewPackage(review_id=str(review_id), assessment=snapshot, created_at=now,
                                     assessment_valid_until=utc(row.valid_until))
    review = PY07Review(id=review_id, assessment_id=row.id, dispute_id=row.dispute_id, assessment_digest=snapshot.digest,
                         created_at=now, revision=0, package_digest=package.digest, state=package.state.value)
    session.add(review)
    session.flush()
    session.add(PY07ReviewRevision(review_id=review_id, revision=0, package_snapshot=snapshot_json(package),
                                   package_digest=package.digest, actor_reference=subject, occurred_at=now))
    _audit(session, row.id, subject, "review.create", now,
           {"package_digest": package.digest, "policy_references": tuple(g.policy_reference for g in grants)}, review_id, 0)
    return _review_response(review, package)


def create_review(session, subject, assessment_id, key, clock):
    row = load_assessment(session, assessment_id)
    def work(dispute, grants):
        return _create_review_work(session, row, subject, grants, clock)
    return _mutate(session, subject, "review.create", key, row.dispute_id, {"assessment_id": assessment_id},
                   {"assessment.read", "review.create", "review.read"}, ReviewResponse, work, clock)


def load_review(session, review_id, *, refresh=False):
    if refresh:
        row = session.scalar(select(PY07Review).where(PY07Review.id == review_id).with_for_update()
                             .execution_options(populate_existing=True))
    else:
        row = session.get(PY07Review, review_id)
    if row is None:
        raise api_error(404, "not_found", "Requested resource was not found.")
    return row


def _load_package(session, row):
    revision = session.get(PY07ReviewRevision, (row.id, row.revision))
    if revision is None:
        raise api_error(503, "snapshot_unavailable", "Stored review revision is unavailable.")
    package = PY07HumanReviewPackage.model_validate(restore_snapshot(revision.package_snapshot))
    _check_snapshot_evidence(session, package.assessment)
    if (package.digest != row.package_digest or package.digest != revision.package_digest
            or package.assessment.digest != row.assessment_digest or package.review_id != str(row.id)
            or package.assessment.dispute_id != str(row.dispute_id) or package.assessment.assessment_id != row.assessment_id
            or package.revision != row.revision or package.state.value != row.state):
        raise api_error(503, "snapshot_unavailable", "Stored review revision is unavailable.")
    return package


def read_review(session, subject, review_id, clock):
    row = load_review(session, review_id)
    require_permissions(session, subject, row.dispute_id, {"review.read"}, now=clock(), conceal=True)
    return _review_response(row, _load_package(session, row))


def transition_review(session, subject, review_id, body, key, clock, evidence_provider):
    initial = load_review(session, review_id)
    permission = f"review.{body.action.value.lower()}"
    def work(dispute, grants):
        row = load_review(session, review_id, refresh=True)
        assessment = load_assessment(session, row.assessment_id)
        now = clock()
        _require_current_assessment(session, assessment, now)
        if row.revision != body.expected_revision or row.package_digest != body.expected_package_digest:
            raise api_error(409, "stale_review_update", "Review revision has changed.")
        if body.assessment_digest != row.assessment_digest:
            raise api_error(409, "stale_assessment", "Assessment snapshot has changed.")
        package = _load_package(session, row)
        try:
            command = ReviewCommand(review_id=str(review_id), request_id="api-" + snapshot_digest((subject, "review.transition", key)),
                                    actor_reference=subject, occurred_at=now, **body.model_dump(mode="python"))
        except ValidationError:
            raise api_error(422, "invalid_review_command", "Review command failed validation.") from None
        _next_state(package.state, command.action)  # Reuse Stage 6A; reject invalid states before invoking a provider.
        attestations = ReviewEvidenceAttestations()
        if body.action.value == "COMPLETE":
            if evidence_provider is None:
                raise api_error(503, "evidence_verification_unavailable", "Trusted evidence verification is unavailable.")
            try:
                attestations = evidence_provider(package, subject, now, session)
                if not isinstance(attestations, ReviewEvidenceAttestations):
                    raise ValueError("untrusted evidence response")
                attestations = ReviewEvidenceAttestations.model_validate(attestations.model_dump(mode="python"))
            except Exception:
                raise api_error(503, "evidence_verification_unavailable", "Trusted evidence verification is unavailable.") from None
        context = TrustedReviewContext(ReviewAuthorizationSnapshot(
            authenticated_subject=subject, authorization_reference=";".join(g.policy_reference for g in grants),
            authorized_reviewer_references=frozenset({subject}), permissions=frozenset({ReviewPermission(body.action.value)}),
            authorized_review_ids=frozenset({str(review_id)}), current_assessment_digest=assessment.assessment_digest,
            current_package_digest=row.package_digest, current_revision=row.revision, evaluated_at=now,
            authorized_evidence_verifier_references=attestations.authorized_verifier_references,
            authorized_resolver_references=attestations.authorized_resolver_references,
            evidence_receipts=attestations.evidence_receipts, issue_resolutions=attestations.issue_resolutions,
        ))
        changed = record_py07_review_action(package, command, context=context)
        result = session.execute(update(PY07Review).where(
            PY07Review.id == review_id, PY07Review.revision == body.expected_revision,
            PY07Review.package_digest == body.expected_package_digest,
        ).values(revision=changed.revision, package_digest=changed.digest, state=changed.state.value)
          .execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise api_error(409, "stale_review_update", "Review revision has changed.")
        session.add(PY07ReviewRevision(review_id=review_id, revision=changed.revision,
                                       package_snapshot=snapshot_json(changed), package_digest=changed.digest,
                                       actor_reference=subject, occurred_at=now))
        _audit(session, assessment.id, subject, "review.transition", now, changed.history[-1], review_id, changed.revision)
        return _review_response(row, changed)
    return _mutate(session, subject, "review.transition", key, initial.dispute_id,
                   {"review_id": review_id, "body": body.model_dump(mode="python")},
                   {"review.read", permission}, ReviewResponse, work, clock)
