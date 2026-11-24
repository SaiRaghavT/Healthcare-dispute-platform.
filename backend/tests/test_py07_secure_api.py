"""Protected PY-07 API tests: synthetic data and isolated, migrated SQLite only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID

from alembic import command as alembic_command
from alembic.config import Config
from fastapi.testclient import TestClient
from jose import jwt
import pytest
from sqlalchemy import create_engine, event, func, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.py07_db import get_py07_db
from app.modules.payer_preidr.main import app
from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalBase, CanonicalDispute, CanonicalClaim, CanonicalLine, CanonicalOrganization,
)
from app.modules.payer_preidr import py07_persistence_service as storage
from app.modules.payer_preidr.py07_api import py07_app, get_py07_evidence_provider, get_py07_clock
from app.modules.payer_preidr.py07_persistence_models import (
    PY07AccessGrant, PY07Assessment, PY07AssessmentHead, PY07AuditEvent, PY07CandidateResult,
    PY07Idempotency, PY07Review, PY07ReviewRevision,
)
from app.modules.payer_preidr import py07_security
from py07_test_identity import create_access_token, configure_identity
from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import VerifiedReviewEvidence


CASE = UUID("a0000000-0000-0000-0000-000000000701")
OTHER_CASE = UUID("b0000000-0000-0000-0000-000000000702")
ACTOR = "synthetic-actor"
PREFIX = "/api/v1/py07"
ALL_PERMISSIONS = {"assessment.execute", "assessment.read", "review.create", "review.read", "review.start",
                   "review.observe", "review.request_information", "review.complete", "review.cancel"}


@pytest.fixture
def api_db(tmp_path, monkeypatch):
    configure_identity(monkeypatch)
    monkeypatch.setattr(py07_security.settings, "jwt_secret", "synthetic-test-key-not-a-real-production-credential")
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'py07.sqlite').as_posix()}",
                           connect_args={"check_same_thread": False, "timeout": 15},
                           execution_options={"schema_translate_map": {"pre_idr_payer": None, "public": None}})
    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        CanonicalBase.metadata.create_all(connection)  # Isolated source fixture only; migrations never create public tables.
        config = Config("backend/alembic_py07_canonical.ini")
        config.attributes["connection"] = connection
        alembic_command.upgrade(config, "head")
    with Session(engine) as session:
        payer_id, provider_id = UUID("d0000000-0000-0000-0000-000000000701"), UUID("e0000000-0000-0000-0000-000000000701")
        session.add_all([
            CanonicalOrganization(organization_id=payer_id, organization_name="Synthetic Payer", organization_type="PAYER", is_active=True),
            CanonicalOrganization(organization_id=provider_id, organization_name="Synthetic Provider", organization_type="PROVIDER", is_active=True),
        ])
        session.flush()
        for identifier, claim in ((CASE, "000701"), (OTHER_CASE, "000702")):
            from uuid import uuid5, NAMESPACE_URL
            claim_id = uuid5(NAMESPACE_URL, f"synthetic/claim/{identifier}")
            session.add(CanonicalDispute(dispute_id=identifier, organization_id=payer_id, organization_type="PAYER",
                                        opposing_organization_id=provider_id, opposing_organization_type="PROVIDER",
                                        workflow_side="PAYER", source_system="synthetic"))
            session.flush()
            session.add(CanonicalClaim(dispute_claim_id=claim_id, dispute_id=identifier, claim_number=claim, source_system="synthetic"))
            session.flush()
            session.add(CanonicalLine(line_item_id=uuid5(NAMESPACE_URL, f"synthetic/line/{identifier}"),
                                      dispute_claim_id=claim_id, dispute_id=identifier, line_number=1,
                                      service_date=date(2026, 7, 1), source_system="synthetic"))
        session.commit()
        for permission in ALL_PERMISSIONS:
            session.add(PY07AccessGrant(subject_reference=ACTOR, dispute_id=CASE, permission=permission,
                                        role="ASSESSOR" if permission.startswith("assessment.") else "SUPERVISOR",
                                        policy_reference="synthetic-policy", valid_until=datetime.now(timezone.utc) + timedelta(days=1), active=True))
        session.commit()
    def sessions():
        with Session(engine, autoflush=False) as session:
            yield session
    previous = dict(py07_app.dependency_overrides)
    py07_app.dependency_overrides[get_py07_db] = sessions
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, engine
    py07_app.dependency_overrides.clear()
    py07_app.dependency_overrides.update(previous)
    engine.dispose()


def headers(key="synthetic-key", actor=ACTOR):
    return {"Authorization": f"Bearer {create_access_token(actor)}", "Idempotency-Key": key}


def execute(client, key="assessment-1", body=None, actor=ACTOR, case=CASE):
    return client.post(f"{PREFIX}/disputes/{case}/assessments", json=body if body is not None else {}, headers=headers(key, actor))


def create_review(client, assessment=None, key="review-1"):
    assessment = assessment or execute(client).json()
    response = client.post(f"{PREFIX}/assessments/{assessment['assessment_id']}/reviews", json={}, headers=headers(key))
    assert response.status_code == 201, response.text
    return response.json()


def payload(review, action="START", **changes):
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import PY07HumanReviewPackage
    package = PY07HumanReviewPackage.model_validate(review["package"])
    dispositions = {"COMPLETE": "REVIEW_RECORDED", "REQUEST_INFORMATION": "NEEDS_MORE_INFORMATION", "CANCEL": "CANCELLED"}
    data = {"expected_revision": review["revision"], "expected_package_digest": review["package_digest"],
            "assessment_digest": package.assessment.digest, "action": action,
            "disposition": dispositions.get(action), "rationale": "Explicit synthetic review action"}
    data.update(changes)
    return data


def transition(client, review, action="START", key="transition-1", actor=ACTOR, **changes):
    return client.post(f"{PREFIX}/reviews/{review['review_id']}/transitions", json=payload(review, action, **changes),
                        headers=headers(key, actor))


def counts(engine):
    with Session(engine) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in (
            PY07Assessment, PY07CandidateResult, PY07Review, PY07ReviewRevision, PY07AuditEvent, PY07Idempotency))


def test_assessment_execution_read_provenance_and_empty_production_rules(api_db):
    client, engine = api_db
    response = execute(client)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["dispute_id"] == str(CASE)
    assert result["eligibility"]["assessment_status"] == "UNKNOWN"
    assert result["eligibility"]["human_review_required"]
    assert result["candidate_pathways"]["candidates"][0]["pathway"] == "UNDETERMINED"
    assert not result["eligibility"]["is_legal_determination"]
    assert result["preparation"]["facts"]
    read = client.get(f"{PREFIX}/assessments/{result['assessment_id']}", headers=headers())
    assert read.status_code == 200 and read.json() == result
    assert counts(engine) == (1, 1, 0, 0, 1, 1)


@pytest.mark.parametrize("header", [None, "Bearer private-invalid-token", "Basic private-value", "Bearer "])
def test_missing_invalid_tokens_are_rejected_without_echoing(api_db, header):
    client, _ = api_db
    supplied = {"Idempotency-Key": "k"}
    if header: supplied["Authorization"] = header
    response = client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={}, headers=supplied)
    assert response.status_code == 401
    assert "private" not in response.text and "Traceback" not in response.text


@pytest.mark.parametrize("claims", [{"sub": ACTOR}, {"sub": ACTOR, "exp": 0},
                                    {"sub": " ", "exp": 9999999999}, {"sub": ACTOR, "exp": "9999999999"}])
def test_expiry_and_subject_claims_are_mandatory_and_strict(api_db, claims):
    client, _ = api_db
    claims = {"iss":py07_security.settings.py07_jwt_issuer,"aud":py07_security.settings.py07_jwt_audience,"iat":1,**claims}
    token = jwt.encode(claims, py07_security.settings.py07_jwt_verification_key.get_secret_value(), algorithm="HS256")
    response = client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={},
                           headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "k"})
    assert response.status_code == 401


def test_wrong_signature_and_claimed_admin_roles_do_not_authorize(api_db):
    client, _ = api_db
    wrong = jwt.encode({"sub": ACTOR, "exp": 9999999999}, "synthetic-wrong-signing-key", algorithm="HS256")
    assert client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={},
                        headers={"Authorization": f"Bearer {wrong}", "Idempotency-Key": "k"}).status_code == 401
    claimed = jwt.encode({"sub": "unauthorized", "exp": 9999999999, "roles": ["admin"], "permissions": list(ALL_PERMISSIONS),
                          "iss":py07_security.settings.py07_jwt_issuer,"aud":py07_security.settings.py07_jwt_audience,"iat":1},
                          py07_security.settings.py07_jwt_verification_key.get_secret_value(), algorithm="HS256")
    assert client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={},
                        headers={"Authorization": f"Bearer {claimed}", "Idempotency-Key": "k"}).status_code == 403


@pytest.mark.parametrize("field,value", [("active", False), ("role", "UNKNOWN"),
                                        ("valid_until", datetime(2020, 1, 1, tzinfo=timezone.utc))])
def test_grants_must_be_active_current_and_have_a_supported_role(api_db, field, value):
    client, engine = api_db
    with Session(engine) as session:
        session.execute(update(PY07AccessGrant).values(**{field: value}))
        session.commit()
    assert execute(client).status_code == 403
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_ownership_scope_and_read_concealment(api_db):
    client, _ = api_db
    assessment = execute(client).json()
    assert execute(client, case=OTHER_CASE).status_code == 403
    assert client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}", headers=headers(actor="other-actor")).status_code == 404
    review = create_review(client, assessment)
    assert client.get(f"{PREFIX}/reviews/{review['review_id']}", headers=headers(actor="other-actor")).status_code == 404


@pytest.mark.parametrize("body", [
    {"rules": [{"approval_status": "approved"}]}, {"actor_reference": "trusted"},
    {"authorized_reviewer_references": [ACTOR]}, {"potential_federal_idr_eligibility": True},
    {"line_item_id": "unsupported-line"},
    {"observations": [{"fact_path": "provider.participating", "raw_value": True,
                        "evidence": [{"evidence_id": "e", "verification_status": "verified"}]}]},
])
def test_http_cannot_supply_rules_identity_approvals_or_verified_evidence(api_db, body):
    client, engine = api_db
    response = execute(client, body=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_malformed_facts_and_cross_claim_identity_are_redacted(api_db):
    client, _ = api_db
    for path, value in (("service.service_date", "PRIVATE-PATIENT-VALUE"), ("other.claim_number", "other-claim")):
        response = execute(client, body={"observations": [{"fact_path": path, "raw_value": value}]})
        assert response.status_code == 422
        assert value not in response.text


def test_raw_decimal_precision_and_authenticated_submission_provenance(api_db):
    client, _ = api_db
    value = "100.000000000000000000000000000001"
    response = execute(client, body={"observations": [{"fact_path": "negotiation.initial_payment_amount", "raw_value": value}]})
    assert response.status_code == 201
    fact = next(f for f in response.json()["preparation"]["facts"] if f["fact_path"] == "negotiation.initial_payment_amount")
    assert fact["value"] == value
    assert fact["observations"][0]["original"]["provenance"]["details"]["submitted_by_reference"] == ACTOR


def test_assessment_idempotency_replays_same_result_and_rejects_changed_payload(api_db):
    client, engine = api_db
    first, repeat = execute(client), execute(client)
    assert first.status_code == repeat.status_code == 201
    assert first.json() == repeat.json()
    changed = execute(client, body={"correlation_id": "different"})
    assert changed.status_code == 409
    assert counts(engine) == (1, 1, 0, 0, 1, 1)


def test_create_read_review_and_server_derived_reviewer(api_db):
    client, engine = api_db
    review = create_review(client)
    assert review["package"]["state"] == "PENDING" and not review["package"]["history"]
    assert review["package"]["assessment"]["candidate_pathways"][0]["pathway"] == "UNDETERMINED"
    started = transition(client, review)
    assert started.status_code == 200, started.text
    current = started.json()
    assert current["revision"] == 1 and current["package"]["state"] == "IN_REVIEW"
    assert current["package"]["history"][0]["command"]["actor_reference"] == ACTOR
    read = client.get(f"{PREFIX}/reviews/{review['review_id']}", headers=headers())
    assert read.status_code == 200 and read.json() == current
    assert counts(engine) == (1, 1, 1, 2, 3, 3)


def test_review_creation_retries_are_idempotent(api_db):
    client, engine = api_db
    assessment = execute(client).json()
    first = create_review(client, assessment)
    again = create_review(client, assessment)
    assert first == again
    assert counts(engine) == (1, 1, 1, 1, 2, 2)


def test_transition_idempotency_and_stale_conflicts(api_db):
    client, engine = api_db
    review = create_review(client)
    first = transition(client, review)
    repeat = transition(client, review)
    assert first.status_code == repeat.status_code == 200 and first.json() == repeat.json()
    assert transition(client, review, key="different-key").status_code == 409
    assert transition(client, review, rationale="changed").status_code == 409
    assert counts(engine) == (1, 1, 1, 2, 3, 3)


@pytest.mark.parametrize("extra", [{"actor_reference": "other"}, {"occurred_at": "2026-01-01T00:00:00Z"},
                                  {"evidence_receipts": []}, {"permissions": ["COMPLETE"]}])
def test_transition_cannot_accept_trusted_fields_from_body(api_db, extra):
    client, _ = api_db
    review = create_review(client)
    assert transition(client, review, **extra).status_code == 422


def test_completion_fails_closed_without_evidence_provider(api_db):
    client, engine = api_db
    active = transition(client, create_review(client)).json()
    response = transition(client, active, "COMPLETE", key="completion")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "evidence_verification_unavailable"
    assert counts(engine) == (1, 1, 1, 2, 3, 3)


def test_new_assessment_makes_old_review_stale(api_db):
    client, _ = api_db
    old = execute(client).json()
    review = create_review(client, old)
    assert execute(client, key="assessment-2").status_code == 201
    assert transition(client, review).status_code == 409
    response = client.post(f"{PREFIX}/assessments/{old['assessment_id']}/reviews", json={}, headers=headers("old-review"))
    assert response.status_code == 409


def test_atomic_rollback_when_audit_persistence_fails(api_db, monkeypatch):
    client, engine = api_db
    review = create_review(client)
    before = counts(engine)
    def fail(*args, **kwargs):
        raise SQLAlchemyError("PRIVATE SQL OR PATIENT VALUE")
    monkeypatch.setattr(storage, "_audit", fail)
    response = transition(client, review)
    assert response.status_code == 503
    assert "PRIVATE" not in response.text and "Traceback" not in response.text
    assert counts(engine) == before
    assert client.get(f"{PREFIX}/reviews/{review['review_id']}", headers=headers()).json()["revision"] == 0


def test_assessment_transaction_rolls_back_all_snapshots_on_failure(api_db, monkeypatch):
    client, engine = api_db
    monkeypatch.setattr(storage, "_audit", lambda *args, **kwargs: (_ for _ in ()).throw(SQLAlchemyError("private")))
    assert execute(client).status_code == 503
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_real_concurrent_updates_have_one_winner_and_one_409(api_db):
    client, engine = api_db
    review = create_review(client)
    barrier = Barrier(2)
    def send(index):
        barrier.wait(timeout=10)
        return transition(client, review, key=f"concurrent-{index}").status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, (1, 2)))
    assert sorted(responses) == [200, 409]
    assert counts(engine) == (1, 1, 1, 2, 3, 3)


def test_real_concurrent_retries_return_identical_response_without_duplicate_audit(api_db):
    client, engine = api_db
    review = create_review(client)
    barrier = Barrier(2)
    def send(_):
        barrier.wait(timeout=10)
        return transition(client, review)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, (1, 2)))
    assert [r.status_code for r in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    assert counts(engine) == (1, 1, 1, 2, 3, 3)


@pytest.mark.parametrize("model", [PY07Assessment, PY07CandidateResult, PY07ReviewRevision, PY07AuditEvent])
@pytest.mark.parametrize("action", ["update", "delete"])
def test_automated_snapshots_revisions_and_audits_are_append_only_in_database(api_db, model, action):
    client, engine = api_db
    transition(client, create_review(client))
    before = counts(engine)
    table = model.__table__
    first_column = next(iter(table.c))
    statement = table.update().values({first_column: first_column}) if action == "update" else table.delete()
    with pytest.raises(IntegrityError, match="PY07 immutable record"):
        with engine.begin() as connection:
            connection.execute(statement)
    assert counts(engine) == before


def test_each_resource_endpoint_requires_authentication(api_db):
    client, _ = api_db
    assessment = execute(client).json()
    review = create_review(client, assessment)
    requests = [
        ("get", f"/assessments/{assessment['assessment_id']}", None),
        ("post", f"/assessments/{assessment['assessment_id']}/reviews", {}),
        ("get", f"/reviews/{review['review_id']}", None),
        ("post", f"/reviews/{review['review_id']}/transitions", payload(review)),
    ]
    for method, path, data in requests:
        response = client.request(method, PREFIX + path, json=data, headers={"Idempotency-Key": "k"})
        assert response.status_code == 401


def test_idempotency_is_actor_and_operation_scoped(api_db):
    client, engine = api_db
    with Session(engine) as session:
        for permission in ALL_PERMISSIONS:
            session.add(PY07AccessGrant(subject_reference="synthetic-actor-2", dispute_id=CASE, permission=permission,
                                        role="ASSESSOR" if permission.startswith("assessment.") else "SUPERVISOR",
                                        policy_reference="synthetic-policy", valid_until=datetime.now(timezone.utc) + timedelta(days=1), active=True))
        session.commit()
    first = execute(client, key="shared-key").json()
    second = execute(client, key="shared-key", actor="synthetic-actor-2").json()
    assert first["assessment_id"] != second["assessment_id"]
    # Same key can create a review in a different operation namespace.
    review = create_review(client, second, key="shared-key")
    started = transition(client, review, key="shared-key")
    assert started.status_code == 200
    cancelled = transition(client, started.json(), "CANCEL", key="shared-key", actor="synthetic-actor-2")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["package"]["state"] == "CANCELLED"


def test_retried_request_rechecks_revoked_authorization(api_db):
    client, engine = api_db
    assert execute(client).status_code == 201
    with Session(engine) as session:
        session.execute(update(PY07AccessGrant).values(active=False))
        session.commit()
    assert execute(client).status_code == 403
    assert counts(engine)[0] == 1


@pytest.mark.parametrize("key", [None, "", " ", "k" * 129])
def test_mutations_require_bounded_nonblank_idempotency_keys(api_db, key):
    client, engine = api_db
    supplied = headers()
    if key is None: supplied.pop("Idempotency-Key")
    else: supplied["Idempotency-Key"] = key
    response = client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={}, headers=supplied)
    assert response.status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_nonexistent_resources_and_cross_review_creation_identity_are_safe(api_db):
    client, _ = api_db
    absent = "f0000000-0000-0000-0000-000000000999"
    assert client.get(f"{PREFIX}/assessments/{absent}", headers=headers()).status_code == 404
    assert client.get(f"{PREFIX}/reviews/{absent}", headers=headers()).status_code == 404
    assert client.post(f"{PREFIX}/assessments/{absent}/reviews", json={}, headers=headers()).status_code == 404
    assessment = execute(client).json()
    response = client.post(f"{PREFIX}/assessments/{assessment['assessment_id']}/reviews",
                           json={"actor_reference": "spoofed", "approval_status": "APPROVED"}, headers=headers("new"))
    assert response.status_code == 422


def test_invalid_state_and_decision_fail_without_persistence(api_db):
    client, engine = api_db
    review = create_review(client)
    before = counts(engine)
    assert transition(client, review, "COMPLETE").status_code == 422  # PENDING cannot complete before START.
    assert transition(client, review, "START", disposition="REVIEW_RECORDED").status_code == 422
    assert transition(client, review, "CANCEL", disposition="LEGAL_APPROVAL").status_code == 422
    assert counts(engine) == before


def test_database_connection_failures_are_redacted(api_db, monkeypatch):
    client, _ = api_db
    def fail(*args, **kwargs):
        raise SQLAlchemyError("PRIVATE CONNECTION STRING AND PATIENT")
    monkeypatch.setattr(Session, "scalars", fail)
    response = execute(client)
    assert response.status_code == 503
    assert "PRIVATE" not in response.text and "PATIENT" not in response.text


def test_commit_failure_rolls_back_revision_audit_and_idempotency(api_db, monkeypatch):
    client, engine = api_db
    review = create_review(client)
    before = counts(engine)
    monkeypatch.setattr(Session, "commit", lambda *args: (_ for _ in ()).throw(SQLAlchemyError("private")))
    assert transition(client, review).status_code == 503
    assert counts(engine) == before


def test_expired_assessment_is_not_reused_for_review(api_db):
    client, _ = api_db
    assessment = execute(client).json()
    future = datetime.now(timezone.utc) + timedelta(days=2)
    py07_app.dependency_overrides[get_py07_clock] = lambda: (lambda: future)
    # Grants expire sooner, so extend authorization only; the assessment remains stale.
    engine = api_db[1]
    with Session(engine) as session:
        session.execute(update(PY07AccessGrant).values(valid_until=future + timedelta(days=1)))
        session.commit()
    response = client.post(f"{PREFIX}/assessments/{assessment['assessment_id']}/reviews", json={}, headers=headers("late-review"))
    assert response.status_code == 409


def synthetic_governed_executor(prepared, now):
    """Test-only approved artificial rules; never change a production registry."""
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import (
        freeze_regulatory_rule, TrustedGovernanceContext, run_governed_py07,
    )
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import ArchivedSourceEvidence, RuleBundle, RuleBundleRegistry
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
    base = dict(version="fixture-v1", jurisdiction="*", applicability_scope={"description": "Synthetic only", "universal": True},
                publication_date=(now - timedelta(days=3)).date(), effective_from=date(2026, 1, 1),
                approval_status="APPROVED", owner_reference="synthetic-owner", approver_reference="synthetic-legal",
                approval_reference="synthetic-review-record", approval_timestamp=now - timedelta(days=1), review_due_at=now + timedelta(days=30))
    records = []
    for purpose, category in (("eligibility", None), ("pathway", "OTHER")):
        rule = dict(rule_id=f"synthetic-{purpose}", name="Artificial fixture", rule_version="fixture-v1",
                    source_reference="https://example.invalid/synthetic", jurisdiction=None, effective_from=date(2026, 1, 1),
                    approval_status="approved", enabled=True, fixture_only=True, owner="synthetic-owner", approver="synthetic-legal",
                    evaluation={"conditions": [{"fact_path": "other.claim_number", "operator": "exists"}], "human_review_required": False})
        metadata = dict(base, rule_id=rule["rule_id"], source_url=rule["source_reference"], source_sha256="1" * 64)
        records.append(freeze_regulatory_rule(rule, metadata, pathway=category))
    bundle = RuleBundle(bundle_id="synthetic-only", rules=tuple(records), **base)
    evidence = ArchivedSourceEvidence(source_url="https://example.invalid/synthetic", content_sha256="1" * 64,
                                       available=True, retrieved_at=now - timedelta(days=3),
                                       reviewed_by_reference="synthetic-legal", reviewed_at=now - timedelta(days=2))
    context = TrustedGovernanceContext(evaluation_at=now, authorized_approver_references=frozenset({"synthetic-legal"}),
                                       approved_bundle_digests=frozenset({bundle.digest}), source_evidence=(evidence,), allow_test_fixtures=True)
    scope = PreparationScope(dispute_id=prepared.request.dispute_id, claim_number=prepared.request.context.other["claim_number"].value)
    return run_governed_py07(prepared.request, registry=RuleBundleRegistry(bundles=(bundle,)), context=context,
                             preparation=prepared, scope=scope)


def synthetic_verifier(package, subject, now, session):
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import ReviewIssueResolution
    ref = "synthetic-review-artifact"
    receipt = VerifiedReviewEvidence(review_id=package.review_id, assessment_digest=package.assessment.digest,
                    evidence_reference=ref, content_sha256="2" * 64, verification_reference="synthetic-verification-record",
                    verified_by_reference="synthetic-verifier", verified_at=now,
                    valid_until=package.assessment_valid_until, available=True)
    resolutions = tuple(ReviewIssueResolution(review_id=package.review_id, assessment_digest=package.assessment.digest,
                    issue_id=issue.issue_id, resolver_reference="synthetic-resolver", resolved_at=now,
                    rationale="Explicit synthetic qualified resolution", evidence_references=(ref,))
                    for issue in package.assessment.issues if issue.kind != "unverified_evidence")
    return storage.ReviewEvidenceAttestations(authorized_verifier_references=frozenset({"synthetic-verifier"}),
                    authorized_resolver_references=frozenset({"synthetic-resolver"}), evidence_receipts=(receipt,), issue_resolutions=resolutions)


def test_authorized_trusted_completion_is_atomic_and_preserves_original_assessment(api_db, monkeypatch):
    client, engine = api_db
    monkeypatch.setattr(storage, "_run_assessment", synthetic_governed_executor)
    py07_app.dependency_overrides[get_py07_evidence_provider] = lambda: synthetic_verifier
    assessment = execute(client).json()
    assert assessment["eligibility"]["assessment_status"] == "PASS"  # Explicit artificial fixture only.
    active = transition(client, create_review(client, assessment)).json()
    completed = transition(client, active, "COMPLETE", key="complete", evidence_references=["synthetic-review-artifact"])
    assert completed.status_code == 200, completed.text
    assert completed.json()["package"]["state"] == "COMPLETED"
    assert completed.json()["revision"] == 2
    stored = client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}", headers=headers()).json()
    assert stored == assessment
    assert stored["candidate_pathways"]["candidates"][0]["status"] == "UNKNOWN"
    assert counts(engine) == (1, 1, 1, 3, 4, 4)
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import PRODUCTION_RULE_BUNDLE_REGISTRY
    assert PRODUCTION_RULE_BUNDLE_REGISTRY.bundles == ()


def test_bad_evidence_provider_cannot_commit_or_expose_errors(api_db):
    client, engine = api_db
    active = transition(client, create_review(client)).json()
    before = counts(engine)
    def fail(*args):
        raise RuntimeError("PRIVATE PROVIDER CREDENTIAL")
    py07_app.dependency_overrides[get_py07_evidence_provider] = lambda: fail
    response = transition(client, active, "COMPLETE", key="complete")
    assert response.status_code == 503 and "PRIVATE" not in response.text
    assert counts(engine) == before


def test_stale_assessment_digest_returns_409_before_any_provider_call(api_db):
    client, _ = api_db
    active = transition(client, create_review(client)).json()
    response = transition(client, active, "COMPLETE", key="complete", assessment_digest="f" * 64)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stale_assessment"


def test_weak_authentication_configuration_fails_closed_without_disclosing_key(api_db, monkeypatch):
    client, _ = api_db
    from pydantic import SecretStr
    monkeypatch.setattr(py07_security.settings, "py07_jwt_verification_key", SecretStr("synthetic-short-key"))
    response = execute(client)
    assert response.status_code == 503
    assert "synthetic-short-key" not in response.text


def test_new_subapplication_documents_protected_routes_without_changing_legacy_schema(api_db):
    client, _ = api_db
    schema = client.get(PREFIX + "/openapi.json").json()
    assert len(schema["paths"]) == 7
    assert "/disputes/{dispute_id}/grants" in schema["paths"]
    assert "/disputes/{dispute_id}/grants/revoke" in schema["paths"]
    assert all(operation.get("security") for path in schema["paths"].values() for operation in path.values())
    assert not any("py07" in path for path in client.get("/openapi.json").json()["paths"])
