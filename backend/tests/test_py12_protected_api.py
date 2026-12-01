"""Stage 5B protected PY-12 API, persistence, JWT, grant, CAS, idempotency, and maker-checker tests."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from jose import jwt
import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.modules.payer_preidr import py12_api, py12_db
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    GovernanceState,
    snapshot_digest,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import SourceReference
from app.modules.payer_preidr.agents.py12_financial_exposure import (
    FinancialAssessmentRequest,
    FinancialRuleBundle,
    PRODUCTION_FINANCIAL_REGISTRY,
    TrustedFinancialGovernanceContext,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.canonical_adapter import PY12CanonicalReadBase
from app.modules.payer_preidr.agents.py12_financial_exposure.governance_schemas import (
    FinancialApplicabilityFact,
    FinancialScope,
    FinancialScopeConstraint,
    IDREFeeAllocation,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.governance_service import (
    create_release_record,
    freeze_financial_rule,
    register_financial_bundle,
    transition_financial_bundle,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import (
    CanonicalFinancialScope,
    TrustedFinancialContext,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialRule, ScenarioType
from app.modules.payer_preidr.config import settings
from app.modules.payer_preidr.main import app as root_app
from app.modules.payer_preidr.py07_canonical_models import CanonicalOrganization
from app.modules.payer_preidr.py12_api import py12_app
from app.modules.payer_preidr.py12_persistence_models import (
    PY12AccessGrant,
    PY12Assessment,
    PY12AuditEvent,
    PY12EvaluationSnapshotRecord,
    PY12FinancialReleaseRecord,
    PY12Idempotency,
    PY12Review,
    PY12ReviewRevision,
    PY12RuleBundleRecord,
    PY12ScopeMember,
    PY12UpstreamPin,
)
from app.modules.payer_preidr.py12_providers import FinancialRuntime
from app.modules.payer_preidr.py12_security import ROLE_PERMISSIONS, member_key

DISPUTE_1 = UUID("11111111-1111-1111-1111-111111111111")
DISPUTE_2 = UUID("11111111-1111-1111-1111-111111111112")
CLAIM_1 = UUID("22222222-2222-2222-2222-222222222221")
LINE_1 = UUID("33333333-3333-3333-3333-333333333331")
ORG_PAYER_1 = UUID("44444444-4444-4444-4444-444444444441")
ORG_PAYER_2 = UUID("44444444-4444-4444-4444-444444444442")
ORG_PROVIDER = UUID("44444444-4444-4444-4444-444444444449")
DOC_SHARED = UUID("77777777-7777-7777-7777-777777777771")
DOC_PRIVATE = UUID("77777777-7777-7777-7777-777777777772")

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SECRET = "py12-test-hmac-verification-secret-at-least-32-bytes!!"
ISSUER = "https://auth.payer.example.gov"
AUDIENCE = "pre-idr-py12"

HASH_ADMIN = sha256(b"py12-admin-5b").hexdigest()
HASH_IDRE = sha256(b"py12-idre-5b").hexdigest()
OWNER = "policy-owner@payer.example"
APPROVER = "fin-approver@payer.example"
RELEASER = "fin-releaser@payer.example"
REVIEWER_SRC = "src-reviewer@payer.example"


def _token(sub: str, *, key: str = SECRET, iss: str = ISSUER, aud: str = AUDIENCE, exp_offset: int = 3600) -> str:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    return jwt.encode(
        {"sub": sub, "iss": iss, "aud": aud, "iat": now_ts - 10, "exp": now_ts + exp_offset},
        key,
        algorithm="HS256",
        headers={"kid": "k1"},
    )


def _auth(sub: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(sub)}"}


def _grant_role(session: Session, subject: str, dispute_id: UUID, org_id: UUID, role: str, *, valid_until: datetime | None = None, active: bool = True):
    mkey = member_key(CLAIM_1, LINE_1, None)
    vu = valid_until or (NOW + timedelta(days=5))
    for perm in ROLE_PERMISSIONS[role]:
        session.add(
            PY12AccessGrant(
                subject_reference=subject,
                dispute_id=dispute_id,
                payer_organization_id=org_id,
                member_key=mkey,
                permission=perm,
                claim_id=CLAIM_1,
                line_id=LINE_1,
                cycle_id=None,
                role=role,
                policy_reference=f"POL-{role}",
                valid_until=vu,
                active=active,
            )
        )


def _governed_bundle_and_policy(scope: CanonicalFinancialScope, evaluation_at: datetime):
    approved_at = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
    review_due = datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc)
    pub_date = date(2026, 1, 10)
    src_a = SourceReference(source_url="https://rules.example.gov/admin", source_sha256=HASH_ADMIN, pinpoint="Sec 1", publication_date=pub_date)
    src_b = SourceReference(source_url="https://rules.example.gov/idre", source_sha256=HASH_IDRE, pinpoint="Sec 2", publication_date=pub_date)
    r1_draft = freeze_financial_rule(
        FinancialRule(rule_id="ADM-1", rule_version="1.0.0", name="Admin", rule_kind="fee_schedule", amount=Decimal("50.00"), currency="USD", effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31), source_reference=str(src_a.source_url), source_pinpoint=src_a.pinpoint, owner=OWNER),
        src_a, policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,),
    )
    r2_draft = freeze_financial_rule(
        FinancialRule(rule_id="IDR-1", rule_version="1.0.0", name="IDRE", rule_kind="fee_schedule", amount=Decimal("350.00"), currency="USD", effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31), source_reference=str(src_b.source_url), source_pinpoint=src_b.pinpoint, owner=OWNER),
        src_b, policy_category="idre_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,), idre_allocation=IDREFeeAllocation(allocation_mode="fixed_payer_share", payer_share_ratio=Decimal("0.50")),
    )
    draft = FinancialRuleBundle(
        bundle_id="TX-API", version="1.0.0", state=GovernanceState.DRAFT, owner_reference=OWNER,
        jurisdiction="TX", currency="USD", payer_references=(str(ORG_PAYER_1),),
        scope=FinancialScope(description="TX", constraints=(FinancialScopeConstraint(field="plan_context.plan_type", accepted_values=("PPO",)),)),
        effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31), applicability_date_basis="service_date",
        governing_timezone="America/Chicago", rules=(r1_draft, r2_draft),
    )
    reg = register_financial_bundle(PRODUCTION_FINANCIAL_REGISTRY, draft, registry_version="v1", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc))
    pending = draft.model_copy(update={"state": GovernanceState.PENDING_APPROVAL, "rules": tuple(freeze_financial_rule(i.rule.model_copy(update={"approval_status": "pending_approval"}), i.source, policy_category=i.policy_category, applicable_scenario_types=i.applicable_scenario_types, idre_allocation=i.idre_allocation) for i in draft.rules)})
    reg = transition_financial_bundle(reg, pending, registry_version="v2", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 25, 12, 0, tzinfo=timezone.utc))
    r1_app = freeze_financial_rule(r1_draft.rule.model_copy(update={"approval_status": "approved", "enabled": True, "approver": APPROVER, "approval_reference": "APR-1", "approved_at": approved_at}), src_a, policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,))
    r2_app = freeze_financial_rule(r2_draft.rule.model_copy(update={"approval_status": "approved", "enabled": True, "approver": APPROVER, "approval_reference": "APR-1", "approved_at": approved_at}), src_b, policy_category="idre_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,), idre_allocation=IDREFeeAllocation(allocation_mode="fixed_payer_share", payer_share_ratio=Decimal("0.50")))
    approved = pending.model_copy(update={"state": GovernanceState.APPROVED, "approver_reference": APPROVER, "approval_reference": "APR-1", "approved_at": approved_at, "review_due_at": review_due, "rules": (r1_app, r2_app)})
    reg = transition_financial_bundle(reg, approved, registry_version="v3", authenticated_subject=APPROVER, recorded_at=approved_at, authorized_approver_references=frozenset({APPROVER}))
    rel = create_release_record(approved, released_by_reference=RELEASER, release_reference="REL-1", released_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc), authorized_release_references=frozenset({RELEASER}))
    ev = (
        ArchivedSourceEvidence(source_url="https://rules.example.gov/admin", content_sha256=HASH_ADMIN, retrieved_at=datetime(2026, 1, 12, 9, 0, tzinfo=timezone.utc), reviewed_by_reference=REVIEWER_SRC, reviewed_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc), available=True),
        ArchivedSourceEvidence(source_url="https://rules.example.gov/idre", content_sha256=HASH_IDRE, retrieved_at=datetime(2026, 1, 12, 9, 0, tzinfo=timezone.utc), reviewed_by_reference=REVIEWER_SRC, reviewed_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc), available=True),
    )
    obs = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    exp = NOW + timedelta(days=5)
    facts = (
        FinancialApplicabilityFact(field="jurisdiction_context.state", availability="available", value="TX", source_reference="can.jur", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
        FinancialApplicabilityFact(field="plan_context.plan_type", availability="available", value="PPO", source_reference="can.plan", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
        FinancialApplicabilityFact(field="payer_context.payer_id", availability="available", value=str(ORG_PAYER_1), source_reference="can.payer", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
    )
    gov = TrustedFinancialGovernanceContext(
        evaluation_at=evaluation_at, governing_timezone="America/Chicago", expected_registry_digest=reg.digest,
        canonical_scope_digest=snapshot_digest(scope), released_bundle_digests=frozenset({approved.digest}),
        release_records=(rel,), authorized_approver_references=frozenset({APPROVER}),
        authorized_release_references=frozenset({RELEASER}), authorized_source_reviewer_references=frozenset({REVIEWER_SRC}),
        source_evidence=ev, scope_facts=facts, verified_scope_evidence_references=frozenset({"EV-SCOPE"}),
    )
    return reg, gov


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "py07_jwt_issuer", ISSUER)
    monkeypatch.setattr(settings, "py07_jwt_audience", AUDIENCE)
    monkeypatch.setattr(settings, "py07_jwt_algorithms", ("HS256",))
    monkeypatch.setattr(settings, "py07_jwt_verification_key", SecretStr(SECRET))
    monkeypatch.setattr(settings, "py07_jwt_key_id", "k1")

    db_url = "sqlite:///" + (tmp_path / "py12_api.sqlite").as_posix()
    engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
        execution_options={"schema_translate_map": {"public": None, "pre_idr_payer": None}},
    )
    with engine.begin() as conn:
        PY12CanonicalReadBase.metadata.create_all(conn)
        CanonicalOrganization.__table__.create(conn)
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_test_claim_dispute ON dispute_claim (dispute_claim_id, dispute_id)"
        )
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_test_line_dispute ON dispute_line_item (line_item_id, dispute_id)"
        )
        command.upgrade(Config("backend/alembic_py12.ini") if False else _alembic_cfg(conn), "head")
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        conn.execute(text("INSERT INTO organization VALUES (:id, 'Payer One', 'PAYER', 1)"), {"id": ORG_PAYER_1.hex})
        conn.execute(text("INSERT INTO organization VALUES (:id, 'Payer Two', 'PAYER', 1)"), {"id": ORG_PAYER_2.hex})
        conn.execute(text("INSERT INTO organization VALUES (:id, 'Provider Co', 'PROVIDER', 1)"), {"id": ORG_PROVIDER.hex})
        conn.execute(text("""INSERT INTO dispute_case
            (dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type,
             workflow_side, status, currency, source_system, organization_type, opposing_organization_type)
            VALUES (:d, :org, :opp, 'PIDR-5B', 'OON_EMERGENCY', 'PAYER', 'OPEN', 'USD', 'test', 'PAYER', 'PROVIDER')"""),
            {"d": DISPUTE_1.hex, "org": ORG_PAYER_1.hex, "opp": ORG_PROVIDER.hex})
        conn.execute(text("""INSERT INTO dispute_case
            (dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type,
             workflow_side, status, currency, source_system, organization_type, opposing_organization_type)
            VALUES (:d, :org, :opp, 'PIDR-5B-2', 'OON_EMERGENCY', 'PAYER', 'OPEN', 'USD', 'test', 'PAYER', 'PROVIDER')"""),
            {"d": DISPUTE_2.hex, "org": ORG_PAYER_2.hex, "opp": ORG_PROVIDER.hex})
        conn.execute(text("""INSERT INTO dispute_claim
            (dispute_claim_id, dispute_id, claim_number, claim_type, claim_status,
             billed_amount, allowed_amount, paid_amount, currency, source_system)
            VALUES (:c, :d, 'CLM-5B-1', 'MEDICAL', 'OPEN', 500.00, 300.00, 200.00, 'USD', 'test')"""),
            {"c": CLAIM_1.hex, "d": DISPUTE_1.hex})
        conn.execute(text("""INSERT INTO dispute_line_item
            (line_item_id, dispute_claim_id, dispute_id, line_number, service_code, service_code_system,
             service_date, units, billed_amount, allowed_amount, paid_amount, disputed_amount, currency, source_system)
            VALUES (:l, :c, :d, 1, '99284', 'CPT', '2026-06-15', 1, 500.00, 300.00, 200.00, 300.00, 'USD', 'test')"""),
            {"l": LINE_1.hex, "c": CLAIM_1.hex, "d": DISPUTE_1.hex})
        conn.execute(text("INSERT INTO document (document_id, dispute_id, organization_id, visibility) VALUES (:doc, :d, :org, 'SHARED')"), {"doc": DOC_SHARED.hex, "d": DISPUTE_1.hex, "org": ORG_PAYER_1.hex})
        conn.execute(text("INSERT INTO document (document_id, dispute_id, organization_id, visibility) VALUES (:doc, :d, :org, 'ORGANIZATION_PRIVATE')"), {"doc": DOC_PRIVATE.hex, "d": DISPUTE_1.hex, "org": ORG_PAYER_2.hex})

    with Session(engine, autoflush=False) as seed:
        _grant_role(seed, "assessor-1", DISPUTE_1, ORG_PAYER_1, "ASSESSOR")
        _grant_role(seed, "reviewer-1", DISPUTE_1, ORG_PAYER_1, "REVIEWER")
        _grant_role(seed, "supervisor-1", DISPUTE_1, ORG_PAYER_1, "SUPERVISOR")
        _grant_role(seed, "expired-user", DISPUTE_1, ORG_PAYER_1, "ASSESSOR", valid_until=NOW - timedelta(minutes=1))
        _grant_role(seed, "revoked-user", DISPUTE_1, ORG_PAYER_1, "ASSESSOR", active=False)
        _grant_role(seed, "grant-admin-1", DISPUTE_1, ORG_PAYER_1, "GRANT_ADMIN")
        seed.commit()

    def override_db():
        with Session(engine, autoflush=False) as s:
            yield s

    state = {"runtime": None, "evidence": lambda *_args: True, "clock": NOW}
    py12_app.dependency_overrides[py12_db.get_py12_db] = override_db
    py12_app.dependency_overrides[py12_api.get_py12_clock] = lambda: (lambda: state["clock"])
    py12_app.dependency_overrides[py12_api.get_py12_runtime_provider] = lambda: state["runtime"]
    py12_app.dependency_overrides[py12_api.get_py12_evidence_provider] = lambda: state["evidence"]
    try:
        yield TestClient(py12_app), engine, state
    finally:
        py12_app.dependency_overrides.clear()
        engine.dispose()


def _alembic_cfg(conn) -> Config:
    c = Config("backend/alembic_py12.ini")
    c.attributes["connection"] = conn
    return c


def _body(*, head_rev: int = 0, head_dig: str | None = None, prepare_review: bool = False) -> dict:
    return {
        "claims": [{"claim_id": str(CLAIM_1), "claim_number": "CLM-5B-1", "line_ids": [str(LINE_1)]}],
        "scenarios": [
            {
                "scenario_id": "idr-1",
                "scenario_type": "idr",
                "potential_award_amount": "250.00",
                "operating_cost": "40.00",
                "legal_cost": "60.00",
                "timing_cost": "0.00",
                "currency": "USD",
            }
        ],
        "correlation_id": "corr-5b-001",
        "expected_head_revision": head_rev,
        "expected_head_digest": head_dig,
        "prepare_review": prepare_review,
    }


def test_jwt_cross_payer_and_grant_lifecycle_enforced(env):
    client, engine, _state = env

    # Root FastAPI mounts /api/v1/py12 cleanly
    root_client = TestClient(root_app)
    assert root_client.get(f"/api/v1/py12/disputes/{DISPUTE_1}/assessments").status_code == 401

    # Missing, tampered, or expired JWT rejected with 401
    assert client.post(f"/disputes/{DISPUTE_1}/assessments", json=_body(), headers={"Idempotency-Key": "k-unauth"}).status_code == 401
    assert client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(),
        headers={"Idempotency-Key": "k-bad", "Authorization": f"Bearer {_token('assessor-1', key='wrong-key-secret-value-at-least-32b!!')}"},
    ).status_code == 401
    assert client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(),
        headers={"Idempotency-Key": "k-exp", "Authorization": f"Bearer {_token('assessor-1', exp_offset=-60)}"},
    ).status_code == 401

    # Expired, revoked, and GRANT_ADMIN roles cannot execute assessments (403)
    for denied in ("expired-user", "revoked-user", "grant-admin-1", "other-payer-user"):
        r = client.post(f"/disputes/{DISPUTE_1}/assessments", json=_body(), headers={"Idempotency-Key": f"k-{denied}", **_auth(denied)})
        assert r.status_code == 403

    # Cross-payer detail and listing reads are both concealed (404).
    assert client.get(f"/assessments/{UUID(int=12345)}", headers=_auth("assessor-1")).status_code == 404
    assert client.get(f"/disputes/{DISPUTE_2}/assessments", headers=_auth("assessor-1")).status_code == 404


def test_fail_closed_without_release_and_full_governed_persist_idempotency_cas_and_review(env):
    client, engine, state = env

    # 1. Default empty registry (runtime=None) fails closed with UNKNOWN and zero authorizations
    res_empty = client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(),
        headers={"Idempotency-Key": "k-empty-1", **_auth("assessor-1")},
    )
    assert res_empty.status_code == 201, res_empty.text
    empty_data = res_empty.json()
    assert empty_data["selection_status"] == "UNKNOWN"
    assert empty_data["evaluation_status"] == "UNKNOWN"
    assert empty_data["assessment"]["applied_rule_references"] == []
    assert empty_data["is_payment_authorization"] is False
    assert empty_data["is_settlement_authorization"] is False

    # 2. Configure trusted runtime provider with approved + released bundle -> revision 2 calculated accurately
    def trusted_runtime(_session, _actor, scope, identifier, evaluation_at, _checked_at, body):
        reg, gov = _governed_bundle_and_policy(scope, evaluation_at)
        req = FinancialAssessmentRequest(
            dispute_id=str(DISPUTE_1),
            assessment_id=identifier,
            correlation_id=body.correlation_id,
            assessment_timestamp=evaluation_at,
            payer_entity_reference=str(ORG_PAYER_1),
            financials={
                "currency": "USD",
                "billed_amount": "500.00",
                "allowed_amount": "300.00",
                "disputed_amount": "300.00",
                "initial_payment": {"entry_id": "P-1", "amount": "200.00", "currency": "USD", "kind": "payment", "source_reference": str(DOC_SHARED)},
            },
            scenarios=[s.model_dump(mode="python") for s in body.scenarios],
        )
        return FinancialRuntime(request=req, context=TrustedFinancialContext(scope=scope, evaluation_at=evaluation_at), governance=gov, registry=reg)

    state["runtime"] = trusted_runtime

    # CAS mismatch (stale expected_head_revision=0 after empty assessment created head revision=1) -> 409
    stale = client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(head_rev=0, head_dig=None),
        headers={"Idempotency-Key": "k-stale-head", **_auth("assessor-1")},
    )
    assert stale.status_code == 409

    # Valid CAS revision 1 -> creates revision 2 with governed Admin (50) + IDRE share (175) + Op (40) + Legal (60) = 325.00
    created = client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(head_rev=1, head_dig=empty_data["digest"]),
        headers={"Idempotency-Key": "k-gov-1", **_auth("assessor-1")},
    )
    assert created.status_code == 201
    gov_view = created.json()
    assert gov_view["selection_status"] == "SELECTED"
    assert gov_view["revision"] == 2
    assert gov_view["bundle_id"] == "TX-API"
    assert gov_view["assessment"]["scenarios"][0]["costs"] == "325.00"
    assert gov_view["assessment"]["scenarios"][0]["lifetime_exposure"] == "775.00"

    # Idempotent replay returns identical digest and response; conflicting retry with same key returns 409
    replay = client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(head_rev=1, head_dig=empty_data["digest"]),
        headers={"Idempotency-Key": "k-gov-1", **_auth("assessor-1")},
    )
    assert replay.status_code == 201 and replay.json()["digest"] == gov_view["digest"]
    conflict_retry = client.post(
        f"/disputes/{DISPUTE_1}/assessments",
        json=_body(head_rev=2, head_dig=gov_view["digest"]),
        headers={"Idempotency-Key": "k-gov-1", **_auth("assessor-1")},
    )
    assert conflict_retry.status_code == 409

    # GET assessment & list assessments
    assert client.get(f"/assessments/{gov_view['assessment_id']}", headers=_auth("assessor-1")).status_code == 200
    listed = client.get(f"/disputes/{DISPUTE_1}/assessments", headers=_auth("reviewer-1")).json()
    assert [item["revision"] for item in listed] == [2, 1]

    # Private evidence or denied evidence provider blocks reads cleanly (403)
    prev_ev = state["evidence"]
    state["evidence"] = lambda *_args: False
    assert client.get(f"/assessments/{gov_view['assessment_id']}", headers=_auth("assessor-1")).status_code == 403
    state["evidence"] = prev_ev

    # Create human review on current assessment
    rev_create = client.post(
        f"/assessments/{gov_view['assessment_id']}/reviews",
        json={"expected_assessment_digest": gov_view["digest"]},
        headers={"Idempotency-Key": "k-rev-create", **_auth("assessor-1")},
    )
    assert rev_create.status_code == 201, rev_create.text
    review = rev_create.json()
    assert review["state"] == "PENDING" and review["revision"] == 0

    # Maker-checker / role check: assessor cannot start review (403)
    self_start = client.post(
        f"/reviews/{review['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": review["package_digest"],
            "assessment_digest": gov_view["digest"],
            "action": "START",
            "rationale": "Self start attempt",
            "evidence_references": [str(DOC_SHARED)],
        },
        headers={"Idempotency-Key": "k-rev-self", **_auth("assessor-1")},
    )
    assert self_start.status_code == 403

    # Reviewer cannot reference PRIVATE evidence document (403)
    priv_start = client.post(
        f"/reviews/{review['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": review["package_digest"],
            "assessment_digest": gov_view["digest"],
            "action": "START",
            "rationale": "Uses private document",
            "evidence_references": [str(DOC_PRIVATE)],
        },
        headers={"Idempotency-Key": "k-rev-priv", **_auth("reviewer-1")},
    )
    assert priv_start.status_code == 403

    # Reviewer transitions PENDING -> IN_REVIEW -> COMPLETED without mutating assessment totals
    r1 = client.post(
        f"/reviews/{review['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": review["package_digest"],
            "assessment_digest": gov_view["digest"],
            "action": "START",
            "rationale": "Independent reviewer starting financial check",
            "evidence_references": [str(DOC_SHARED)],
        },
        headers={"Idempotency-Key": "k-rev-start", **_auth("reviewer-1")},
    )
    assert r1.status_code == 200 and r1.json()["state"] == "IN_REVIEW"

    r2 = client.post(
        f"/reviews/{review['review_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": r1.json()["package_digest"],
            "assessment_digest": gov_view["digest"],
            "action": "COMPLETE",
            "disposition": "ACKNOWLEDGED",
            "rationale": "Verified historical payments and governed TX fee schedule",
            "evidence_references": [str(DOC_SHARED)],
            "reviewed_scenario_ids": ["idr-1"],
        },
        headers={"Idempotency-Key": "k-rev-complete", **_auth("reviewer-1")},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["state"] == "COMPLETED"
    assert r2.json()["is_payment_authorization"] is False
    assert client.get(f"/reviews/{review['review_id']}", headers=_auth("supervisor-1")).json()["revision"] == 2

    # Verify all persisted tables & audit rows populated cleanly
    with Session(engine) as verify_sess:
        assert len(verify_sess.scalars(select(PY12Assessment)).all()) == 2
        assert len(verify_sess.scalars(select(PY12EvaluationSnapshotRecord)).all()) == 2
        assert len(verify_sess.scalars(select(PY12RuleBundleRecord)).all()) == 1
        assert len(verify_sess.scalars(select(PY12FinancialReleaseRecord)).all()) == 1
        assert len(verify_sess.scalars(select(PY12UpstreamPin)).all()) >= 2
        assert len(verify_sess.scalars(select(PY12ScopeMember)).all()) == 2
        assert len(verify_sess.scalars(select(PY12Review)).all()) == 1
        assert len(verify_sess.scalars(select(PY12ReviewRevision)).all()) == 3
        assert len(verify_sess.scalars(select(PY12AuditEvent).where(PY12AuditEvent.assessment_id.is_not(None))).all()) == 5
        assert verify_sess.scalar(select(PY12AuditEvent).where(PY12AuditEvent.operation=='grant.database_create')) is not None
        assert len(verify_sess.scalars(select(PY12Idempotency)).all()) == 5
        re_read = verify_sess.get(PY12Assessment, UUID(gov_view["assessment_id"]))
        assert re_read.assessment_digest == gov_view["digest"]
