"""PostgreSQL API integration tests for A02 execution and retrieval.

These require a pre-provisioned disposable database explicitly approved by the
test isolation guard; they never create or drop a database themselves.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date
from decimal import Decimal
import hashlib
import secrets
from pathlib import Path
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.database import get_db
from backend.app.core.human_auth import create_access_token
from backend.app.main import app
from backend.app.modules.provider_preidr.models import ClaimIntake, ClaimIntakeLine
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceTransactionRecord,
)
from tests.support.a02_db_bootstrap import bootstrap_legacy_app_user
from tests.support.postgres_isolation import create_verified_test_engine, test_schema_mode
from tests.support.a02_existing_schema import existing_schema_scope, validate_selection

_API_TEST_USER_ID: UUID | None = None


def _bootstrap_isolated_a01_tables(conn: Connection) -> None:
    conn.execute(
        text(
            """
            CREATE TABLE public.organization (
                organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                organization_name VARCHAR NOT NULL,
                organization_type VARCHAR NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT true,
                address JSONB NOT NULL DEFAULT '{}'::jsonb,
                CONSTRAINT uq_organization_id_type UNIQUE (organization_id, organization_type)
            );

            CREATE TABLE public.patient (
                patient_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                external_patient_id VARCHAR,
                is_active BOOLEAN NOT NULL DEFAULT true
            );

            CREATE TABLE public.dispute_case (
                dispute_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                organization_id UUID NOT NULL REFERENCES public.organization(organization_id),
                opposing_organization_id UUID,
                dispute_reference VARCHAR NOT NULL UNIQUE,
                dispute_type VARCHAR NOT NULL,
                workflow_side VARCHAR NOT NULL,
                title VARCHAR NOT NULL,
                status VARCHAR NOT NULL DEFAULT 'DRAFT',
                organization_type VARCHAR NOT NULL
            );

            CREATE TABLE public.dispute_claim (
                dispute_claim_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                dispute_id UUID NOT NULL REFERENCES public.dispute_case(dispute_id),
                claim_number VARCHAR NOT NULL,
                claim_type VARCHAR,
                claim_status VARCHAR,
                patient_reference VARCHAR,
                payer_claim_identifier VARCHAR,
                claim_received_date DATE,
                claim_created_date DATE,
                billed_amount NUMERIC,
                allowed_amount NUMERIC,
                paid_amount NUMERIC,
                currency CHAR(3) DEFAULT 'USD',
                fhir_claim_id VARCHAR,
                source_system VARCHAR DEFAULT 'DEMO',
                raw_source JSONB DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ DEFAULT now(),
                patient_id UUID REFERENCES public.patient(patient_id),
                CONSTRAINT uq_claim_id_dispute UNIQUE (dispute_claim_id, dispute_id)
            );

            CREATE TABLE public.dispute_line_item (
                line_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                dispute_claim_id UUID NOT NULL,
                line_number INT NOT NULL,
                service_code_system VARCHAR,
                service_code VARCHAR,
                service_description TEXT,
                modifiers TEXT[],
                place_of_service VARCHAR,
                service_date DATE,
                units NUMERIC DEFAULT 1,
                billed_amount NUMERIC,
                allowed_amount NUMERIC,
                paid_amount NUMERIC,
                disputed_amount NUMERIC,
                currency CHAR(3) DEFAULT 'USD',
                fhir_item_sequence INT,
                source_system VARCHAR DEFAULT 'DEMO',
                raw_source JSONB DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ DEFAULT now(),
                dispute_id UUID NOT NULL,
                CONSTRAINT fk_line_item_claim_dispute
                    FOREIGN KEY (dispute_claim_id, dispute_id)
                    REFERENCES public.dispute_claim(dispute_claim_id, dispute_id),
                CONSTRAINT uq_line_item_dispute_claim_line UNIQUE (dispute_claim_id, line_number)
            );

            CREATE TABLE public.claim_intake (
                intake_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                source_system VARCHAR NOT NULL,
                source_claim_id VARCHAR NOT NULL,
                claim_type VARCHAR,
                claim_status VARCHAR,
                claim_created_date DATE,
                claim_received_date TIMESTAMPTZ NOT NULL DEFAULT now(),
                patient_id UUID REFERENCES public.patient(patient_id),
                provider_organization_id UUID REFERENCES public.organization(organization_id),
                payer_organization_id UUID REFERENCES public.organization(organization_id),
                target_dispute_id UUID REFERENCES public.dispute_case(dispute_id),
                date_of_service DATE,
                billed_amount NUMERIC,
                allowed_amount NUMERIC,
                paid_amount NUMERIC,
                currency VARCHAR,
                intake_status VARCHAR NOT NULL DEFAULT 'RECEIVED',
                validation_result JSONB,
                duplicate_result JSONB,
                raw_source JSONB NOT NULL DEFAULT '{}'::jsonb,
                linked_dispute_claim_id UUID,
                linked_dispute_id UUID,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_claim_intake_id_provider UNIQUE (intake_id, provider_organization_id)
            );

            CREATE TABLE public.claim_intake_line (
                intake_line_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                intake_id UUID NOT NULL REFERENCES public.claim_intake(intake_id) ON DELETE CASCADE,
                line_number INT NOT NULL,
                service_code_system VARCHAR,
                service_code VARCHAR,
                description TEXT,
                service_date DATE,
                units NUMERIC,
                source_net_amount NUMERIC,
                currency VARCHAR,
                linked_dispute_line_item_id UUID REFERENCES public.dispute_line_item(line_item_id),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_claim_intake_line_number UNIQUE (intake_id, line_number)
            );

            CREATE TABLE public.claim_adjustment (
                adjustment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                dispute_claim_id UUID NOT NULL,
                dispute_id UUID NOT NULL,
                group_code VARCHAR NOT NULL,
                reason_code VARCHAR NOT NULL,
                adjustment_amount NUMERIC NOT NULL CHECK (adjustment_amount >= 0),
                source_system VARCHAR DEFAULT 'CLAIM_ADJUDICATION',
                source_reference VARCHAR,
                created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT fk_claim_adjustment_claim
                    FOREIGN KEY (dispute_claim_id, dispute_id)
                    REFERENCES public.dispute_claim(dispute_claim_id, dispute_id)
            );

            CREATE TABLE public.puf_benchmark_record (
                record_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                dataset_type VARCHAR NOT NULL,
                dimensions JSONB NOT NULL DEFAULT '{}'::jsonb,
                metrics JSONB NOT NULL DEFAULT '{}'::jsonb
            );
            """
        )
    )


@pytest.fixture(scope="module")
def isolated_api_engine(request: pytest.FixtureRequest) -> Generator[Engine, None, None]:
    """Use only a pre-provisioned, explicitly approved disposable database."""
    mode = test_schema_mode()
    if mode == "existing-rollback":
        validate_selection(
            [item.nodeid for item in request.session.items],
            worker=hasattr(request.config, "workerinput"),
            workers=request.config.getoption("numprocesses", default=0),
            dist=request.config.getoption("dist", default="no"),
        )
    iso_engine = create_verified_test_engine("a02_api")
    try:
        if mode == "existing-rollback":
            yield iso_engine
            return
        with iso_engine.begin() as conn:
            _bootstrap_isolated_a01_tables(conn)
            bootstrap_legacy_app_user(conn)

        cfg_path = Path(__file__).resolve().parents[3] / "alembic.ini"
        with iso_engine.connect() as conn:
            cfg = AlembicConfig(str(cfg_path))
            cfg.attributes["connection"] = conn
            alembic_command.upgrade(cfg, "head")
            conn.commit()

        yield iso_engine
    finally:
        iso_engine.dispose()


@pytest.fixture()
def a02_session_factory(isolated_api_engine, monkeypatch, record_property):
    if test_schema_mode() != "existing-rollback":
        yield lambda: Session(bind=isolated_api_engine)
        return
    with existing_schema_scope(isolated_api_engine, monkeypatch, record_property) as scope:
        # Also lets api_client serialize requests without patching production code.
        factory = scope.session
        yield factory


@pytest.fixture()
def api_client(
    isolated_api_engine: Engine, monkeypatch: pytest.MonkeyPatch, a02_session_factory
) -> Generator[TestClient, None, None]:
    with monkeypatch.context() as monkeypatch:
        def _override_get_db() -> Generator[Session, None, None]:
            db = a02_session_factory()
            try:
                yield db
            finally:
                db.close()

        global _API_TEST_USER_ID
        app.dependency_overrides[get_db] = _override_get_db
        from backend.app.modules.provider_preidr.api import a02_claim_analysis as a02_api
        monkeypatch.setattr(
            a02_api,
            "get_session_factory",
            (lambda: a02_session_factory) if test_schema_mode() == "existing-rollback"
            else (lambda: sessionmaker(bind=isolated_api_engine, expire_on_commit=False)),
        )
        if test_schema_mode() == "existing-rollback":
            from backend.app.modules.provider_preidr.api import a03_underpayment as a03_api
            monkeypatch.setattr(a03_api, "get_session_factory", lambda: a02_session_factory)
        try:
            _API_TEST_USER_ID = uuid4()
            token_family_id = uuid4()
            with a02_session_factory() as auth_db:
                auth_db.execute(
                    text(
                        "INSERT INTO public.app_user "
                        "(user_id,email,full_name,email_normalized,display_name,is_active) "
                        "VALUES (:uid,:email,'A02 Integration User',:email,'A02 Integration User',true)"
                    ),
                    {"uid": _API_TEST_USER_ID, "email": f"a02-{_API_TEST_USER_ID}@example.test"},
                )
                provider_role_id = auth_db.execute(
                    text("SELECT role_id FROM public.app_role WHERE code='PROVIDER'")
                ).scalar_one()
                auth_db.execute(
                    text("INSERT INTO public.app_user_role (user_id,role_id) VALUES (:uid,:rid)"),
                    {"uid": _API_TEST_USER_ID, "rid": provider_role_id},
                )
                refresh_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
                csrf_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
                auth_db.execute(
                    text("""INSERT INTO public.app_user_session
                        (session_id,token_family_id,user_id,refresh_token_hash,csrf_token_hash,expires_at)
                        VALUES (:sid,:fid,:uid,:refresh,:csrf,:expires)"""),
                    {"sid": uuid4(), "fid": token_family_id, "uid": _API_TEST_USER_ID,
                     "refresh": refresh_hash, "csrf": csrf_hash,
                     "expires": datetime.now(timezone.utc) + timedelta(hours=1)},
                )
                auth_db.commit()
            access_token, _ = create_access_token(_API_TEST_USER_ID, token_family_id)
            with TestClient(app) as client:
                if test_schema_mode() == "existing-rollback":
                    a02_session_factory.__self__.guard_client(client, monkeypatch)
                client.headers.update({"Authorization": f"Bearer {access_token}"})
                yield client
        finally:
            app.dependency_overrides.clear()
            _API_TEST_USER_ID = None


def _attach_api_test_provider_membership(db: Session, provider_id: UUID) -> None:
    if _API_TEST_USER_ID is None:
        raise AssertionError("The PostgreSQL API test user must be initialized first.")
    role_id = db.execute(
        text("SELECT role_id FROM public.role WHERE role_name='PROVIDER_ADMIN'")
    ).scalar_one_or_none()
    if role_id is None:
        role_id = db.execute(
            text("""INSERT INTO public.role (role_name,organization_type)
                VALUES ('PROVIDER_ADMIN','PROVIDER') RETURNING role_id""")
        ).scalar_one()
    db.execute(
        text("""INSERT INTO public.user_organization
            (user_id,organization_id,role_id,organization_type)
            VALUES (:uid,:oid,:rid,'PROVIDER')"""),
        {"uid": _API_TEST_USER_ID, "oid": provider_id, "rid": role_id},
    )


def _seed_accepted_remittance_for_canonical_claim(
    db: Session, dispute_claim_id: UUID, *, with_payment_evidence: bool = False,
) -> None:
    """Seed a test-only accepted 835 provenance and exact canonical match."""
    artifact_id, batch_id, transaction_id = uuid4(), uuid4(), uuid4()
    record_id, decision_id = uuid4(), uuid4()
    digest = hashlib.sha256(f"test-835-{uuid4()}".encode()).hexdigest()
    received_at = datetime.now(timezone.utc).isoformat()
    ingested_at = datetime.now(timezone.utc).isoformat()
    target = {
        "source_type": "CANONICAL",
        "dispute_claim_id": str(dispute_claim_id),
    }
    control = f"T-{transaction_id.hex[:12]}"

    def money(amount, scope, segment):
        return {"amount": amount, "currency": "USD", "basis": "REPORTED",
                "source_ref": {"artifact_id": str(artifact_id), "scope": scope,
                               "segment_id": segment, "segment_ordinal": 10,
                               "transaction_control_number": control, "raw_value": amount}}

    financial_evidence = {}
    if with_payment_evidence:
        financial_evidence = {
            "payer_paid_amount": money("100.00", "CLAIM", "CLP"),
            "payer_reported_allowed_amount": money("150.00", "CLAIM", "AMT"),
            "service_lines": [{
                "service_line_adjudication_id": str(uuid4()),
                "service_identifier": {"procedure_code": "99213", "qualifier": "HC", "modifiers": []},
                "dates": [{"qualifier": "472", "value": "2026-11-01",
                           "source_ref": {"artifact_id": str(artifact_id), "scope": "SERVICE_LINE",
                                          "segment_id": "DTM", "segment_ordinal": 9,
                                          "transaction_control_number": control}}],
                "payer_reported_allowed_amount": money("150.00", "SERVICE_LINE", "AMT"),
                "payer_paid_amount": money("100.00", "SERVICE_LINE", "SVC"),
                "source_refs": [],
            }],
        }
    contract = {
        "contract_version": "1.0",
        "provenance": {
            "source_format": "X12_835_5010",
            "source_file_id": str(uuid4()),
            "artifact": {
                "artifact_id": str(artifact_id),
                "storage_key": f"protected/{artifact_id}",
                "content_sha256": digest,
                "access_policy_id": "test-access",
                "retention_policy_id": "test-retention",
            },
            "source_received_at": received_at,
            "ingested_at": ingested_at,
            "parser_name": "a02-test-parser",
            "parser_version": "1",
            "implementation_guide": "005010X221A1",
            "ruleset_name": "a02-test-rules",
            "ruleset_version": "1",
        },
        "ingestion": {"disposition": "ACCEPTED"},
        "validation": {"status": "VALID", "issues": []},
    }
    db.add(
        RemittanceArtifactRecord(
            artifact_id=artifact_id,
            storage_key=f"protected/{artifact_id}",
            content_sha256=digest,
            access_policy_id="test-access",
            retention_policy_id="test-retention",
            uploaded_by_client_id="a02-test-client",
        )
    )
    db.flush()
    db.add(
        RemittanceBatchRecord(
            batch_id=batch_id,
            artifact_id=artifact_id,
            sender_id="a02-test-payer",
            idempotency_key=f"a02-test-{uuid4()}",
            source_file_sha256=digest,
            artifact_metadata={"test_fixture": True},
            contract_payload=contract,
        )
    )
    db.flush()
    db.add(
        RemittanceTransactionRecord(
            transaction_id=transaction_id,
            batch_id=batch_id,
            group_control_number="1",
            transaction_control_number=f"T-{transaction_id.hex[:12]}",
            evidence_payload={
                "transaction_control_number": f"T-{transaction_id.hex[:12]}",
                "payment_amount": "100.00" if with_payment_evidence else None,
                "provider_adjustments": [],
            },
        )
    )
    db.flush()
    db.add(
        RemittanceAdjudicationRecord(
            record_id=record_id,
            batch_id=batch_id,
            transaction_id=transaction_id,
            adjudication_id=f"A-{record_id.hex}",
            evidence_payload={
                **financial_evidence,
                "lineage": {
                    "event_type": "ORIGINAL",
                    "chain_state": "ACTIVE",
                    "predecessor_event_ids": [],
                }
            },
        )
    )
    db.flush()
    db.add(
        RemittanceMatchDecisionRecord(
            decision_id=decision_id,
            adjudication_record_id=record_id,
            decision_number=1,
            status="MATCHED",
            ruleset_version="a02-test-v1",
            actor_client_id="a02-test-client",
            decision_payload={"accepted_target": target, "result": {"target": target}},
        )
    )
    db.flush()


def _seed_staged_claim(db: Session, *, billed: Decimal = Decimal("500.00")) -> UUID:
    if _API_TEST_USER_ID is None:
        raise AssertionError("The PostgreSQL API test user must be initialized first.")
    provider_id = uuid4()
    payer_id = uuid4()
    db.execute(
        text(
            "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
            "VALUES (:pid, 'API Payer', 'PAYER'), (:provider, 'API Provider', 'PROVIDER')"
        ),
        {"pid": payer_id, "provider": provider_id},
    )
    _attach_api_test_provider_membership(db, provider_id)
    intake = ClaimIntake(
        source_system="EHR_API_TEST",
        source_claim_id=f"STG-API-{uuid4().hex[:8]}",
        claim_type="PROFESSIONAL",
        claim_status="DENIED",
        provider_organization_id=provider_id,
        payer_organization_id=payer_id,
        billed_amount=billed,
        allowed_amount=None,
        paid_amount=None,
        currency="USD",
        intake_status="VALIDATED",
        raw_source={"item": [{"sequence": 1, "locationCodeableConcept": {"coding": [{"code": "23"}]}}]},
    )
    db.add(intake)
    db.flush()
    db.add(
        ClaimIntakeLine(
            intake_id=intake.intake_id,
            line_number=1,
            service_code="99284",
            service_date=date(2026, 2, 10),
            units=Decimal("1"),
            source_net_amount=billed,
            currency="USD",
        )
    )
    db.commit()
    return intake.intake_id


def _update_staged_billed_amount(engine: Engine, intake_id: UUID, amount: Decimal) -> None:
    with Session(bind=engine) as db:
        db.execute(
            text("UPDATE public.claim_intake SET billed_amount = :amount WHERE intake_id = :iid"),
            {"amount": amount, "iid": intake_id},
        )
        db.execute(
            text("UPDATE public.claim_intake_line SET source_net_amount = :amount WHERE intake_id = :iid"),
            {"amount": amount, "iid": intake_id},
        )
        db.commit()


def _update_canonical_billed_amount(
    engine: Engine, dispute_claim_id: UUID, amount: Decimal, paid: Decimal = Decimal("200.00")
) -> None:
    with Session(bind=engine) as db:
        db.execute(
            text("UPDATE public.dispute_claim SET billed_amount = :amount WHERE dispute_claim_id = :cid"),
            {"amount": amount, "cid": dispute_claim_id},
        )
        db.execute(
            text("UPDATE public.dispute_line_item SET billed_amount = :amount WHERE dispute_claim_id = :cid"),
            {"amount": amount, "cid": dispute_claim_id},
        )
        db.execute(
            text("UPDATE public.claim_adjustment SET adjustment_amount = :amount WHERE dispute_claim_id = :cid"),
            {"amount": amount - paid, "cid": dispute_claim_id},
        )
        db.commit()


def _seed_canonical_approval_audit(
    db: Session, *, intake_id: UUID, provider_id: UUID, dispute_claim_id: UUID
) -> None:
    """Seed the exact approval audit and accepted remittance fixture required by A02."""
    approval_id = db.execute(
        text("SELECT approval_id FROM public.claim_approval_decision WHERE intake_id=:iid"),
        {"iid": intake_id},
    ).scalar_one()
    db.execute(
        text("""INSERT INTO public.app_auth_audit_event
            (user_id,organization_id,event_type,resource_type,resource_id,outcome,details)
            VALUES (:user_id,:provider,'A01_CLAIM_APPROVAL_DECIDED','STAGED_CLAIM',
                    :intake,'SUCCESS',jsonb_build_object(
                        'approval_id',:approval_id,'decision','APPROVED',
                        'canonical_claim_id',:claim_id))"""),
        {
            "user_id": _API_TEST_USER_ID,
            "provider": provider_id,
            "intake": intake_id,
            "approval_id": str(approval_id),
            "claim_id": str(dispute_claim_id),
        },
    )
    _seed_accepted_remittance_for_canonical_claim(db, dispute_claim_id)


def _seed_canonical_claim(
    db: Session,
    *,
    billed: Decimal = Decimal("1000.00"),
    allowed: Decimal = Decimal("600.00"),
    paid: Decimal = Decimal("200.00"),
) -> tuple[UUID, UUID]:
    if _API_TEST_USER_ID is None:
        raise AssertionError("The PostgreSQL API test user must be initialized first.")
    prov_id = uuid4()
    payer_id = uuid4()
    dispute_id = uuid4()
    dispute_claim_id = uuid4()
    db.execute(
        text(
            "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
            "VALUES (:p1, 'API Prov', 'PROVIDER'), (:p2, 'API Payer', 'PAYER')"
        ),
        {"p1": prov_id, "p2": payer_id},
    )
    _attach_api_test_provider_membership(db, prov_id)
    db.execute(
        text(
            "INSERT INTO public.dispute_case "
            "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
            "VALUES (:did, :oid, :poid, :ref, 'IDR', 'PROVIDER', 'API Canon Case', 'PROVIDER')"
        ),
        {"did": dispute_id, "oid": prov_id, "poid": payer_id, "ref": f"API-{uuid4().hex[:8]}"},
    )
    intake_id = uuid4()
    db.execute(
        text("""INSERT INTO public.claim_intake
            (intake_id,source_system,source_claim_id,provider_organization_id,intake_status,
             linked_dispute_claim_id,linked_dispute_id)
            VALUES (:iid,'A02 API integration',:source,:provider,'APPROVED',:dcid,:did)"""),
        {"iid": intake_id, "source": f"APPROVED-{uuid4().hex[:10]}",
         "provider": prov_id, "dcid": dispute_claim_id, "did": dispute_id},
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_claim "
            "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
            "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', :b, :a, :p, 'USD', 'DEMO')"
        ),
        {
            "dcid": dispute_claim_id,
            "did": dispute_id,
            "cnum": f"CLM-API-{uuid4().hex[:8]}",
            "b": billed,
            "a": allowed,
            "p": paid,
        },
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_line_item "
            "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, disputed_amount, currency) "
            "VALUES (:dcid, :did, 1, '99213', '11', :b, :a, :p, :d, 'USD')"
        ),
        {
            "dcid": dispute_claim_id,
            "did": dispute_id,
            "b": billed,
            "a": allowed,
            "p": paid,
            "d": allowed - paid,
        },
    )
    db.execute(
        text("""INSERT INTO public.claim_approval_decision
            (intake_id,canonical_dispute_claim_id,canonical_dispute_id,
             provider_organization_id,approver_user_id,decision)
            VALUES (:iid,:dcid,:did,:provider,:approver,'APPROVED')"""),
        {"iid": intake_id, "dcid": dispute_claim_id, "did": dispute_id,
         "provider": prov_id, "approver": _API_TEST_USER_ID},
    )
    approval_id = db.execute(
        text("""SELECT approval_id FROM public.claim_approval_decision
            WHERE intake_id=:iid AND decision='APPROVED'"""),
        {"iid": intake_id},
    ).scalar_one()
    db.execute(
        text("""INSERT INTO public.app_auth_audit_event
            (user_id,organization_id,event_type,resource_type,resource_id,outcome,details)
            VALUES (:user_id,:provider,'A01_CLAIM_APPROVAL_DECIDED','STAGED_CLAIM',
                    :intake,'SUCCESS',jsonb_build_object(
                        'approval_id',:approval_id,'decision','APPROVED',
                        'canonical_claim_id',:claim_id))"""),
        {
            "user_id": _API_TEST_USER_ID,
            "provider": prov_id,
            "intake": intake_id,
            "approval_id": str(approval_id),
            "claim_id": str(dispute_claim_id),
        },
    )
    db.execute(
        text(
            "INSERT INTO public.claim_adjustment (dispute_claim_id, dispute_id, group_code, reason_code, adjustment_amount) "
            "VALUES (:dcid, :did, 'CO', '45', :adj)"
        ),
        {"dcid": dispute_claim_id, "did": dispute_id, "adj": billed - paid},
    )
    _seed_accepted_remittance_for_canonical_claim(db, dispute_claim_id)
    db.commit()
    return dispute_claim_id, dispute_id


def test_retrieve_analysis_by_id_and_not_found_404(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    with Session(bind=isolated_api_engine) as db:
        dispute_claim_id, dispute_id = _seed_canonical_claim(db)

    exec_resp = api_client.post(f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis")
    assert exec_resp.status_code == 200, exec_resp.text
    created = exec_resp.json()
    analysis_id = created["analysis_id"]

    get_resp = api_client.get(f"/api/v1/provider-preidr/analysis/{analysis_id}")
    assert get_resp.status_code == 200, get_resp.text
    body = get_resp.json()

    assert body["analysis_id"] == analysis_id
    assert body["source_type"] == "CANONICAL"
    assert body["source_id"] == str(dispute_claim_id)
    assert body["intake_id"] is None
    assert body["dispute_claim_id"] == str(dispute_claim_id)
    assert body["dispute_id"] == str(dispute_id)
    assert body["analysis_version"] == 1
    assert body["is_latest"] is True
    assert body["analysis_status"] == "COMPLETED"
    assert body["source_snapshot_hash"] == created["source_snapshot_hash"]
    assert body["currency_consistent"] is True
    assert body["created_at"]
    assert body["financial"] == created["financial"]
    assert body["consistency"] == created["consistency"]
    assert body["remittance"] == created["remittance"]
    assert body["segmentation"] == created["segmentation"]
    assert body["anomaly"] == created["anomaly"]
    assert body["warnings"] == created["warnings"]
    assert body["details"] == created["details"]

    missing_resp = api_client.get(f"/api/v1/provider-preidr/analysis/{uuid4()}")
    assert missing_resp.status_code == 404
    assert missing_resp.json()["detail"] == "Claim analysis resource not found."


def test_retrieve_latest_staged_and_canonical_analysis_returns_null_when_empty(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    with Session(bind=isolated_api_engine) as db:
        intake_id = _seed_staged_claim(db)
        dispute_claim_id, _ = _seed_canonical_claim(db)

    # Missing latest analysis is an empty resource lookup, not an HTTP error.
    r_missing_staged = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/latest"
    )
    assert r_missing_staged.status_code == 200
    assert r_missing_staged.json() is None

    r_missing_canon = api_client.get(
        f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/latest"
    )
    assert r_missing_canon.status_code == 200
    assert r_missing_canon.json() is None

    # Run staged twice -> v1 and v2
    v1_stg = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis").json()
    _update_staged_billed_amount(isolated_api_engine, intake_id, Decimal("501.00"))
    v2_stg = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis").json()
    assert v2_stg["analysis_version"] == 2

    latest_stg_resp = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/latest"
    )
    assert latest_stg_resp.status_code == 200
    latest_stg = latest_stg_resp.json()
    assert latest_stg["analysis_id"] == v2_stg["analysis_id"]
    assert latest_stg["analysis_id"] != v1_stg["analysis_id"]
    assert latest_stg["analysis_version"] == 2
    assert latest_stg["is_latest"] is True
    assert latest_stg["source_type"] == "STAGED"
    assert latest_stg["intake_id"] == str(intake_id)
    assert latest_stg["dispute_claim_id"] is None

    # Run canonical twice -> v1 and v2
    v1_can = api_client.post(
        f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis"
    ).json()
    _update_canonical_billed_amount(
        isolated_api_engine, dispute_claim_id, Decimal("1001.00")
    )
    v2_can = api_client.post(
        f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis"
    ).json()

    latest_can_resp = api_client.get(
        f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/latest"
    )
    assert latest_can_resp.status_code == 200
    latest_can = latest_can_resp.json()
    assert latest_can["analysis_id"] == v2_can["analysis_id"]
    assert latest_can["analysis_id"] != v1_can["analysis_id"]
    assert latest_can["analysis_version"] == 2
    assert latest_can["is_latest"] is True
    assert latest_can["source_type"] == "CANONICAL"
    assert latest_can["dispute_claim_id"] == str(dispute_claim_id)
    assert latest_can["intake_id"] is None


def test_analysis_history_ordering_pagination_and_source_isolation(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    with Session(bind=isolated_api_engine) as db:
        intake_id = _seed_staged_claim(db)
        dispute_claim_id, _ = _seed_canonical_claim(db)
        empty_intake_id = _seed_staged_claim(db)
        empty_dispute_claim_id, _ = _seed_canonical_claim(db)

    # Missing/empty history returns 200 with empty collection
    empty_stg_resp = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{empty_intake_id}/analysis/history"
    )
    assert empty_stg_resp.status_code == 200
    assert empty_stg_resp.json() == {
        "source_type": "STAGED",
        "source_id": str(empty_intake_id),
        "items": [],
        "total": 0,
        "limit": 50,
        "offset": 0,
    }

    empty_can_resp = api_client.get(
        f"/api/v1/provider-preidr/dispute-claims/{empty_dispute_claim_id}/analysis/history"
    )
    assert empty_can_resp.status_code == 200
    assert empty_can_resp.json() == {
        "source_type": "CANONICAL",
        "source_id": str(empty_dispute_claim_id),
        "items": [],
        "total": 0,
        "limit": 50,
        "offset": 0,
    }

    # Create versions only when source evidence changes.
    staged_ids = []
    for index in range(3):
        if index:
            _update_staged_billed_amount(
                isolated_api_engine, intake_id, Decimal("500.00") + Decimal(index)
            )
        staged_ids.append(api_client.post(
            f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis"
        ).json()["analysis_id"])
    canonical_ids = []
    for index in range(2):
        if index:
            _update_canonical_billed_amount(
                isolated_api_engine, dispute_claim_id,
                Decimal("1000.00") + Decimal(index),
            )
        canonical_ids.append(api_client.post(
            f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis"
        ).json()["analysis_id"])

    # Full staged history: descending order [3, 2, 1], isolated from canonical
    stg_hist = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/history"
    )
    assert stg_hist.status_code == 200
    stg_body = stg_hist.json()
    assert stg_body["total"] == 3
    assert [item["analysis_version"] for item in stg_body["items"]] == [3, 2, 1]
    assert [item["analysis_id"] for item in stg_body["items"]] == list(reversed(staged_ids))
    assert [item["is_latest"] for item in stg_body["items"]] == [True, False, False]
    assert all(item["source_type"] == "STAGED" for item in stg_body["items"])
    assert all(item["intake_id"] == str(intake_id) for item in stg_body["items"])
    assert all(item["dispute_claim_id"] is None for item in stg_body["items"])
    assert set(item["analysis_id"] for item in stg_body["items"]).isdisjoint(canonical_ids)

    # Full canonical history: descending order [2, 1], isolated from staged
    can_hist = api_client.get(
        f"/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/history"
    )
    assert can_hist.status_code == 200
    can_body = can_hist.json()
    assert can_body["total"] == 2
    assert [item["analysis_version"] for item in can_body["items"]] == [2, 1]
    assert [item["analysis_id"] for item in can_body["items"]] == list(reversed(canonical_ids))
    assert [item["is_latest"] for item in can_body["items"]] == [True, False]
    assert all(item["source_type"] == "CANONICAL" for item in can_body["items"])
    assert all(item["dispute_claim_id"] == str(dispute_claim_id) for item in can_body["items"])
    assert all(item["intake_id"] is None for item in can_body["items"])
    assert set(item["analysis_id"] for item in can_body["items"]).isdisjoint(staged_ids)

    # Pagination on staged history: limit=1, offset=1 -> version 2 only
    page_resp = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/history",
        params={"limit": 1, "offset": 1},
    )
    assert page_resp.status_code == 200
    page_body = page_resp.json()
    assert page_body["total"] == 3
    assert page_body["limit"] == 1
    assert page_body["offset"] == 1
    assert len(page_body["items"]) == 1
    assert page_body["items"][0]["analysis_version"] == 2
    assert page_body["items"][0]["analysis_id"] == staged_ids[1]


def test_a01_approval_to_a02_postgres_snapshot_and_a03_exact_handoff(
    isolated_api_engine: Engine,
    api_client: TestClient,
    a02_session_factory,
    record_property,
) -> None:
    """Exercise the persisted A01 approval gate through A02 and A03 snapshot loading."""
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a02_snapshot_repository import (
        get_a02_analysis_snapshot,
    )
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.detection_engine import (
        _validate_analysis_snapshot,
    )

    provider_id, payer_id, patient_id, dispute_id = uuid4(), uuid4(), uuid4(), uuid4()
    dispute_reference = f"A02-FLOW-{uuid4().hex[:10]}"
    with a02_session_factory() as db:
        db.execute(
            text("""INSERT INTO public.organization
                (organization_id,organization_name,organization_type,address)
                VALUES (:provider,'A02 Flow Provider','PROVIDER',
                        '{"source_record_id":"ORG-A02-FLOW-PROV"}'::jsonb),
                       (:payer,'A02 Flow Payer','PAYER',
                        '{"source_record_id":"ORG-A02-FLOW-PAYER"}'::jsonb)"""),
            {"provider": provider_id, "payer": payer_id},
        )
        db.execute(
            text("INSERT INTO public.patient (patient_id,external_patient_id) VALUES (:id,'PAT-A02-FLOW')"),
            {"id": patient_id},
        )
        _attach_api_test_provider_membership(db, provider_id)
        db.execute(
            text("""INSERT INTO public.dispute_case
                (dispute_id,organization_id,opposing_organization_id,dispute_reference,
                 dispute_type,workflow_side,title,organization_type)
                VALUES (:did,:provider,:payer,:reference,'IDR','PROVIDER','A02 Flow','PROVIDER')"""),
            {"did": dispute_id, "provider": provider_id, "payer": payer_id,
             "reference": dispute_reference},
        )
        db.commit()

    intake_payload = {
        "source_system": "A02_POSTGRES_FLOW",
        "claim": {
            "resourceType": "Claim", "id": f"A02-FLOW-{uuid4().hex[:8]}",
            "status": "active", "type": {"coding": [{"code": "professional"}]},
            "use": "claim", "created": "2026-11-01",
            "patient": {"reference": "Patient/PAT-A02-FLOW"},
            "provider": {"reference": "Organization/ORG-A02-FLOW-PROV"},
            "insurer": {"reference": "Organization/ORG-A02-FLOW-PAYER"},
            "total": {"value": 250.0, "currency": "USD"},
            "item": [{
                "sequence": 1,
                "productOrService": {"coding": [{"system": "http://www.ama-assn.org/go/cpt", "code": "99213"}]},
                "servicedDate": "2026-11-01",
                "locationCodeableConcept": {"coding": [{"code": "11"}]},
                "quantity": {"value": 1},
                "net": {"value": 250.0, "currency": "USD"},
            }],
        },
    }
    intake_response = api_client.post(
        f"/api/v1/provider-preidr/disputes/{dispute_id}/claims",
        json=intake_payload,
    )
    assert intake_response.status_code == 200, intake_response.text
    assert intake_response.json()["status"] == "PENDING_REVIEW"
    intake_id = UUID(intake_response.json()["intake_id"])

    queue = api_client.get("/api/v1/provider-preidr/claim-approvals")
    assert queue.status_code == 200, queue.text
    assert any(item["intake_id"] == str(intake_id) for item in queue.json()["items"])
    assert api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/approval-history"
    ).json() == []

    approval = api_client.post(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/approval",
        json={"decision": "APPROVED", "comments": "PostgreSQL integration approval"},
    )
    assert approval.status_code == 200, approval.text
    decision = approval.json()["decision"]
    canonical_id = UUID(decision["canonical_dispute_claim_id"])
    assert approval.json()["intake_status"] == "APPROVED"
    assert decision["canonical_dispute_id"] == str(dispute_id)
    duplicate = api_client.post(
        f"/api/v1/provider-preidr/claim-intakes/{intake_id}/approval",
        json={"decision": "APPROVED"},
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["decision"]["approval_id"] == decision["approval_id"]
    with a02_session_factory() as db:
        assert db.execute(
            text("SELECT COUNT(*) FROM public.dispute_claim WHERE dispute_claim_id=:id"),
            {"id": canonical_id},
        ).scalar_one() == 1
        assert db.execute(
            text("SELECT COUNT(*) FROM public.claim_approval_decision WHERE intake_id=:id AND decision='APPROVED'"),
            {"id": intake_id},
        ).scalar_one() == 1

    canonical = api_client.get(
        f"/api/v1/provider-preidr/disputes/{dispute_id}/claims/{canonical_id}"
    )
    assert canonical.status_code == 200, canonical.text
    assert canonical.json()["dispute_claim_id"] == str(canonical_id)
    assert len(canonical.json()["lines"]) == 1
    with a02_session_factory() as db:
        _seed_accepted_remittance_for_canonical_claim(db, canonical_id, with_payment_evidence=True)
        db.commit()

    execution = api_client.post(
        f"/api/v1/provider-preidr/dispute-claims/{canonical_id}/analysis"
    )
    assert execution.status_code == 200, execution.text
    result = execution.json()
    assert result["source_type"] == "CANONICAL"
    assert result["source_id"] == str(canonical_id)
    assert result["analysis_version"] == 1
    persisted = api_client.get(f"/api/v1/provider-preidr/analysis/{result['analysis_id']}")
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["source_snapshot_hash"] == result["source_snapshot_hash"]
    history = api_client.get(
        f"/api/v1/provider-preidr/dispute-claims/{canonical_id}/analysis/history"
    )
    assert history.status_code == 200 and history.json()["total"] == 1

    with a02_session_factory() as db:
        stored = db.execute(
            text("""SELECT a.dispute_claim_id,a.analysis_version,a.source_snapshot_hash,
                         a.effective_billed_amount,a.source_snapshot,
                         l.line_number,l.line_details
                  FROM public.claim_analysis a
                  JOIN public.claim_line_analysis l USING (analysis_id)
                  WHERE a.analysis_id=:id"""),
            {"id": UUID(result["analysis_id"])},
        ).one()
        assert stored.dispute_claim_id == canonical_id
        assert stored.analysis_version == 1
        assert stored.source_snapshot_hash == result["source_snapshot_hash"]
        assert stored.effective_billed_amount == Decimal("250.00")
        assert stored.line_number == 1
        snapshot = get_a02_analysis_snapshot(db, analysis_id=UUID(result["analysis_id"]))
        assert snapshot is not None
        assert snapshot.analysis_id == UUID(result["analysis_id"])
        assert snapshot.analysis_version == 1
        assert snapshot.source_snapshot_hash == stored.source_snapshot_hash
        assert snapshot.effective_billed_amount == stored.effective_billed_amount
        assert snapshot.source_snapshot == stored.source_snapshot

    verified = _validate_analysis_snapshot(snapshot)
    assert verified[0] == snapshot.analysis_id
    assert verified[1] == snapshot.analysis_version
    with pytest.raises(ValueError, match="source_snapshot_hash does not match"):
        _validate_analysis_snapshot(
            snapshot.model_copy(update={"source_snapshot_hash": "0" * 64})
        )
    with pytest.raises(ValueError, match="analysis_version is invalid"):
        _validate_analysis_snapshot(snapshot.model_copy(update={"analysis_version": 0}))

    # Explicitly execute A03 against the persisted A02 result, then verify its
    # retrieval, provenance and replay. Missing contracts must yield insufficient
    # evidence, never an invented contractual underpayment or IDR eligibility.
    assessment = api_client.post(
        f"/api/v1/provider-preidr/analysis/{result['analysis_id']}/underpayment",
        params={"include_puf_references": "false"},
    )
    assert assessment.status_code == 200, assessment.text
    assessed = assessment.json()
    assert assessed["analysis_id"] == result["analysis_id"]
    assert assessed["analysis_version"] == result["analysis_version"]
    assert assessed["source_snapshot_hash"] == result["source_snapshot_hash"]
    assert assessed["federal_idr_eligibility_assessed"] is False
    assert assessed["assessment_status"] == "INSUFFICIENT_DATA"
    assessment_id = assessed["assessment_id"]
    for path in (
        f"underpayment/{assessment_id}",
        f"analysis/{result['analysis_id']}/underpayment/latest",
    ):
        response = api_client.get(f"/api/v1/provider-preidr/{path}")
        assert response.status_code == 200, response.text
        assert response.json()["assessment_id"] == assessment_id
    replay = api_client.post(
        f"/api/v1/provider-preidr/analysis/{result['analysis_id']}/underpayment",
        params={"include_puf_references": "false"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["assessment_id"] == assessment_id
    assessment_history = api_client.get(
        f"/api/v1/provider-preidr/analysis/{result['analysis_id']}/underpayment/history"
    )
    assert assessment_history.status_code == 200, assessment_history.text
    assert assessment_history.json()["total"] == 1
    with a02_session_factory() as db:
        count = db.execute(text("""SELECT count(*) FROM public.app_auth_audit_event
            WHERE event_type='A03_UNDERPAYMENT_ASSESSMENT_EXECUTED'
              AND resource_id=:id AND outcome='SUCCESS'"""),
            {"id": UUID(result["analysis_id"])}).scalar_one()
        assert count == 2

    # A verified synthetic payer-wide contract changes A03's evidence context,
    # while the exact A02 analysis and source hash remain immutable.
    from backend.app.modules.provider_preidr.models.underpayment import ContractualBenchmarkRecord
    benchmark_id = uuid4()
    with a02_session_factory() as db:
        db.add(ContractualBenchmarkRecord(
            benchmark_id=benchmark_id, benchmark_version=1,
            source_type="PAYER_CONTRACT", verification_status="VERIFIED",
            source_document_id=uuid4(), source_document_hash="a" * 64,
            payer_identifier=str(payer_id), provider_identifier=None,
            service_code="99213", modifiers=[], effective_from=date(2026, 1, 1),
            effective_to=date(2026, 12, 31), currency="USD",
            expected_allowed_amount=Decimal("200.00"),
            expected_amount_basis="PER_SERVICE_LINE",
        ))
        db.commit()
    contractual = api_client.post(
        f"/api/v1/provider-preidr/analysis/{result['analysis_id']}/underpayment",
        params={"include_puf_references": "false"},
    )
    assert contractual.status_code == 200, contractual.text
    underpayment = contractual.json()
    assert underpayment["assessment_status"] == "COMPLETED", {
        "limitations": underpayment.get("limitations"),
        "finding_explanations": [item["explanation"] for item in underpayment["findings"]],
    }
    assert underpayment["assessment_version"] == 2
    assert underpayment["source_snapshot_hash"] == result["source_snapshot_hash"]
    assert Decimal(underpayment["total_potential_underpayment"]) == Decimal("50.00")
    assert underpayment["findings"][0]["benchmark_id"] == str(benchmark_id)
    assert underpayment["federal_idr_eligibility_assessed"] is False
    record_property("a03_contractual_underpayment_verified", "true")

    # Exercise the actual deferred PostgreSQL trigger, not a simulated driver:
    # a valid completed parent without child lines must fail its logical commit.
    from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
    with a02_session_factory() as db:
        original = db.get(ClaimAnalysis, UUID(result["analysis_id"]))
        values = {column.key: getattr(original, column.key)
                  for column in ClaimAnalysis.__table__.columns
                  if column.key not in {"analysis_id", "analysis_version", "is_latest", "created_at"}}
        db.add(ClaimAnalysis(**values, analysis_version=999, is_latest=False))
        with pytest.raises(IntegrityError, match="at least one claim_line_analysis"):
            db.commit()
        db.rollback()
        assert db.execute(text("SELECT count(*) FROM public.claim_analysis WHERE dispute_claim_id=:id"),
                          {"id": canonical_id}).scalar_one() == 1
    record_property("deferred_line_count_rejection_verified", "true")

    # A03 must reject an unsuccessful A02 analysis and persist its sanitized
    # failure audit through the same contained factory, without an engine escape.
    with a02_session_factory() as db:
        failed = ClaimAnalysis(**{**values, "analysis_status": "FAILED"},
                               analysis_version=998, is_latest=False)
        db.add(failed)
        db.commit()
        failed_id = failed.analysis_id
    refused = api_client.post(
        f"/api/v1/provider-preidr/analysis/{failed_id}/underpayment",
        params={"include_puf_references": "false"},
    )
    assert refused.status_code == 400, refused.text
    with a02_session_factory() as db:
        failure_code = db.execute(text("""SELECT details->>'failure_code'
            FROM public.app_auth_audit_event
            WHERE event_type='A03_UNDERPAYMENT_ASSESSMENT_EXECUTED'
              AND resource_id=:id AND outcome='FAILURE'"""), {"id": failed_id}).scalar_one()
        assert failure_code == "SNAPSHOT_INVALID"
    record_property("a03_failure_audit_contained", "true")


def test_existing_execution_endpoints_and_openapi_registration(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    openapi_paths = api_client.get("/openapi.json").json()["paths"]
    expected_paths = {
        "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis",
        "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis",
        "/api/v1/provider-preidr/analysis/{analysis_id}",
        "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/latest",
        "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/latest",
        "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/history",
        "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/history",
    }
    assert expected_paths.issubset(openapi_paths.keys())

    # 404 on nonexistent source targets for existing POST execution endpoints
    assert (
        api_client.post(f"/api/v1/provider-preidr/claim-intakes/{uuid4()}/analysis").status_code
        == 404
    )
    assert (
        api_client.post(f"/api/v1/provider-preidr/dispute-claims/{uuid4()}/analysis").status_code
        == 404
    )

    with Session(bind=isolated_api_engine) as db:
        intake_id = _seed_staged_claim(db)

    post_resp = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis")
    assert post_resp.status_code == 200, post_resp.text
    executed = post_resp.json()
    retrieved = api_client.get(
        f"/api/v1/provider-preidr/analysis/{executed['analysis_id']}"
    ).json()
    assert retrieved["analysis_id"] == executed["analysis_id"]
    assert retrieved["financial"] == executed["financial"]
    assert retrieved["segmentation"] == executed["segmentation"]


def test_api_anomaly_score_null_when_not_evaluated_vs_numeric_when_evaluated(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    with Session(bind=isolated_api_engine) as db:
        intake_id = _seed_staged_claim(db, billed=Decimal("250.00"))
        # Seed 20 canonical cohort claims for CPT 99213 with $56 paid so canonical claim evaluates to NORMAL (~0.0)
        prov_id = uuid4()
        payer_id = uuid4()
        dispute_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
                "VALUES (:p1, 'Cohort Prov', 'PROVIDER'), (:p2, 'Cohort Payer', 'PAYER')"
            ),
            {"p1": prov_id, "p2": payer_id},
        )
        _attach_api_test_provider_membership(db, prov_id)
        db.execute(
            text(
                "INSERT INTO public.dispute_case "
                "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
                "VALUES (:did, :oid, :poid, :ref, 'IDR', 'PROVIDER', 'Cohort Case', 'PROVIDER')"
            ),
            {"did": dispute_id, "oid": prov_id, "poid": payer_id, "ref": f"COH-{uuid4().hex[:8]}"},
        )
        for idx in range(20):
            cid = uuid4()
            db.execute(
                text(
                    "INSERT INTO public.dispute_claim "
                    "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                    "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', 250.00, 100.00, 56.00, 'USD', 'DEMO')"
                ),
                {"dcid": cid, "did": dispute_id, "cnum": f"COH-CLM-{idx}-{uuid4().hex[:4]}"},
            )
            db.execute(
                text(
                    "INSERT INTO public.dispute_line_item "
                    "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                    "VALUES (:dcid, :did, 1, '99214', '11', 250.00, 100.00, 56.00, 'USD')"
                ),
                {"dcid": cid, "did": dispute_id},
            )
        target_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', 250.00, 100.00, 56.00, 'USD', 'DEMO')"
            ),
            {"dcid": target_cid, "did": dispute_id, "cnum": f"NORM-CLM-{uuid4().hex[:4]}"},
        )
        approved_intake_id = uuid4()
        db.execute(
            text("""INSERT INTO public.claim_intake
                (intake_id,source_system,source_claim_id,provider_organization_id,intake_status,
                 linked_dispute_claim_id,linked_dispute_id)
                VALUES (:iid,'API test','approved-target',:provider,'APPROVED',:dcid,:did)"""),
            {"iid": approved_intake_id, "provider": prov_id,
             "dcid": target_cid, "did": dispute_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '99214', '11', 250.00, 100.00, 56.00, 'USD')"
            ),
            {"dcid": target_cid, "did": dispute_id},
        )
        db.execute(
            text("""INSERT INTO public.claim_approval_decision
                (intake_id,canonical_dispute_claim_id,canonical_dispute_id,
                 provider_organization_id,approver_user_id,decision)
                VALUES (:iid,:dcid,:did,:provider,:approver,'APPROVED')"""),
            {"iid": approved_intake_id, "dcid": target_cid, "did": dispute_id,
             "provider": prov_id, "approver": _API_TEST_USER_ID},
        )
        _seed_canonical_approval_audit(
            db,
            intake_id=approved_intake_id,
            provider_id=prov_id,
            dispute_claim_id=target_cid,
        )
        db.commit()

    # 1. Missing paid -> anomaly_score is null in BOTH SQL and API JSON, evaluation_status is NOT_EVALUATED
    staged_res = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis")
    assert staged_res.status_code == 200, staged_res.text
    staged_body = staged_res.json()
    assert staged_body["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert staged_body["anomaly"]["anomaly_decision"] == "NOT_EVALUATED"
    assert staged_body["anomaly"]["anomaly_score"] is None

    # 2. Evaluated normal claim -> evaluation_status is EVALUATED, anomaly_decision is NO_ANOMALY_DETECTED, score is float 0.0 in BOTH SQL and API
    canon_res = api_client.post(f"/api/v1/provider-preidr/dispute-claims/{target_cid}/analysis")
    assert canon_res.status_code == 200, canon_res.text
    canon_body = canon_res.json()
    assert canon_body["anomaly"]["evaluation_status"] == "EVALUATED"
    assert canon_body["anomaly"]["anomaly_decision"] == "NO_ANOMALY_DETECTED"
    assert canon_body["anomaly"]["anomaly_score"] == 0.0

    # 3. Verify SQL columns directly AND verify PostgreSQL CHECK enforces separation
    from sqlalchemy.exc import IntegrityError

    with Session(bind=isolated_api_engine) as db:
        staged_sql = db.execute(
            text("SELECT anomaly_score, anomaly_severity FROM public.claim_analysis WHERE analysis_id = :id"),
            {"id": UUID(staged_body["analysis_id"])},
        ).one()
        assert staged_sql.anomaly_score is None
        assert staged_sql.anomaly_severity == "INSUFFICIENT_DATA"

        canon_sql = db.execute(
            text("SELECT anomaly_score, anomaly_severity FROM public.claim_analysis WHERE analysis_id = :id"),
            {"id": UUID(canon_body["analysis_id"])},
        ).one()
        assert canon_sql.anomaly_score == 0.0
        assert canon_sql.anomaly_severity == "NORMAL"

        # GET retrieval preserves SQL NULL vs SQL 0.0 faithfully
        staged_get = api_client.get(f"/api/v1/provider-preidr/analysis/{staged_body['analysis_id']}").json()
        canon_get = api_client.get(f"/api/v1/provider-preidr/analysis/{canon_body['analysis_id']}").json()
        assert staged_get["anomaly"]["anomaly_score"] is None
        assert canon_get["anomaly"]["anomaly_score"] == 0.0

        import hashlib

        empty_hash = hashlib.sha256(b"{}").hexdigest()

        # PostgreSQL chk_claim_analysis_completed_fields rejects evaluated NORMAL with NULL score
        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    "INSERT INTO public.claim_analysis ("
                    "intake_id, analysis_version, is_latest, analysis_status, "
                    "source_snapshot, source_snapshot_canonical, source_snapshot_hash, "
                    "data_completeness, consistency_status, remittance_status, "
                    "assigned_segment, segmentation_confidence, is_anomaly, anomaly_score, anomaly_severity, detection_method"
                    ") VALUES ("
                    ":iid, 99, false, 'COMPLETED', '{}'::jsonb, '{}', :h, "
                    "'COMPLETE', 'DATA_INCOMPLETE', 'MISSING_REMITTANCE', "
                    "'ROUTINE_OUTPATIENT', 0.9, false, NULL, 'NORMAL', 'CMS_PUF_BENCHMARK')"
                ),
                {"iid": intake_id, "h": empty_hash},
            )
            db.flush()
        db.rollback()

        # An identical rerun returns the existing immutable result with SQL NULL preserved.
        rerun_res = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis")
        assert rerun_res.status_code == 200
        rerun_body = rerun_res.json()
        assert rerun_body["analysis_id"] == staged_body["analysis_id"]
        assert rerun_body["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
        assert rerun_body["anomaly"]["anomaly_score"] is None
        rerun_sql = db.execute(
            text("SELECT anomaly_score, anomaly_severity FROM public.claim_analysis WHERE analysis_id = :id"),
            {"id": UUID(rerun_body["analysis_id"])},
        ).one()
        assert rerun_sql.anomaly_score is None
        assert rerun_sql.anomaly_severity == "INSUFFICIENT_DATA"


def test_api_backward_compatibility_hydrates_legacy_v8_snapshot(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    cfg_path = Path(__file__).resolve().parents[3] / "alembic.ini"

    with Session(bind=isolated_api_engine) as db:
        intake_id = _seed_staged_claim(db, billed=Decimal("250.00"))

    post_resp = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis")
    assert post_resp.status_code == 200, post_resp.text
    analysis_id = post_resp.json()["analysis_id"]

    legacy_anomaly = {
        "claim_id": "LEGACY-V8",
        "is_anomaly": False,
        "anomaly_score": 0.0,
        "severity": "INSUFFICIENT_DATA",
        "detection_method": "CMS_PUF_BENCHMARK",
        "cohort_key": "CMS_PUF:99213",
        "cohort_size": 107,
        "model_version": "a02-anomaly-mad-v1.1",
        "features_evaluated": {
            "billed_amount": 250.0,
            "allowed_amount": None,
            "paid_amount": None,
            "paid_to_billed_ratio": None,
            "paid_to_allowed_ratio": None,
            "contractual_reduction_ratio": None,
        },
        "contributing_factors": [],
        "puf_benchmark_comparison": None,
        "warnings": [],
    }
    legacy_segmentation = {
        "claim_id": "LEGACY-V8",
        "assigned_segment": "ROUTINE_OUTPATIENT",
        "confidence": 0.9,
        "matched_rules": ["ROUTINE_OUTPATIENT: Routine office visit code (99213) or non-emergency outpatient POS (None)."],
        "segment_rationale": "Claim identified as routine outpatient care (code: 99213, POS: None).",
        "line_count": 1,
        "primary_service_code": "99213",
        "primary_place_of_service": None,
        "model_version": "a02-segment-rule-v1.1",
    }
    from backend.app.modules.provider_preidr.models import ClaimAnalysis, ClaimLineAnalysis

    # Simulate the legacy v8 payload shape in an isolated row without downgrading
    # through the intentionally irreversible A01 approval-history migration.
    legacy_id = uuid4()
    with Session(bind=isolated_api_engine) as db:
            src = db.get(ClaimAnalysis, UUID(analysis_id))
            assert src is not None
            clone_kwargs = {
                col.name: getattr(src, col.name)
                for col in ClaimAnalysis.__table__.columns
                if col.name not in ("analysis_id", "created_at")
            }
            clone_kwargs["analysis_id"] = legacy_id
            clone_kwargs["analysis_version"] = 8
            clone_kwargs["is_latest"] = False
            clone_kwargs["anomaly_score"] = 0.0
            new_details = dict(clone_kwargs["analysis_details"])
            new_details["anomaly"] = legacy_anomaly
            new_details["segmentation"] = legacy_segmentation
            clone_kwargs["analysis_details"] = new_details
            cloned_header = ClaimAnalysis(**clone_kwargs)
            for src_line in src.lines:
                line_kwargs = {
                    col.name: getattr(src_line, col.name)
                    for col in ClaimLineAnalysis.__table__.columns
                    if col.name not in ("line_analysis_id", "analysis_id", "created_at")
                }
                line_kwargs["analysis_id"] = legacy_id
                cloned_header.lines.append(ClaimLineAnalysis(**line_kwargs))
            db.add(cloned_header)
            db.commit()
    resp = api_client.get(f"/api/v1/provider-preidr/analysis/{legacy_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert body["anomaly"]["anomaly_decision"] == "NOT_EVALUATED"
    assert body["anomaly"]["anomaly_score"] is None
    assert body["anomaly"]["payment_data_available"] is False
    assert body["segmentation"]["pos_status"] == "MISSING"
    assert "POS: None" not in body["segmentation"]["segment_rationale"]
    assert all("POS (None)" not in r for r in body["segmentation"]["matched_rules"])


def test_acceptance_e2e_a01_intake_to_a02_analysis_and_anomaly_scenarios(
    isolated_api_engine: Engine,
    api_client: TestClient,
) -> None:
    import json

    with Session(bind=isolated_api_engine) as db:
        prov_id = uuid4()
        payer_id = uuid4()
        patient_id = uuid4()
        dispute_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.organization (organization_id, organization_name, organization_type, is_active, address) "
                "VALUES (:p1, 'Acceptance Hospital', 'PROVIDER', true, '{\"source_record_id\": \"ORG-ACC-PROV\"}'::jsonb), "
                "(:p2, 'Acceptance Health Plan', 'PAYER', true, '{\"source_record_id\": \"ORG-ACC-PAY\"}'::jsonb)"
            ),
            {"p1": prov_id, "p2": payer_id},
        )
        _attach_api_test_provider_membership(db, prov_id)
        db.execute(
            text(
                "INSERT INTO public.patient (patient_id, external_patient_id, is_active) "
                "VALUES (:pat, 'PAT-ACC-1', true)"
            ),
            {"pat": patient_id},
        )
        # Seed 107 CMS PUF QPA_OFFERS records for CPT 99213 (median initial payment = $55.85)
        for idx in range(107):
            puf_init = 55.85 if idx == 53 else (30.00 + idx * 0.5)
            puf_qpa = "^" if idx < 24 else 73.96
            db.execute(
                text(
                    "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                    "VALUES ('QPA_OFFERS', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
                ),
                {
                    "dims": json.dumps({
                        "Service Code": "99213",
                        "Place of Service Code": "11",
                        "Year of Service": "2025",
                    }),
                    "mets": json.dumps({
                        "QPA": puf_qpa,
                        "Initial Payment Amount": f"{puf_init:.2f}",
                        "Prevailing Offer": "319.20",
                    }),
                },
            )

        # Seed Scenario 2 canonical claim with actual underpayment ($15.00 vs $55.85 CMS PUF median)
        underpaid_canon_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_case "
                "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
                "VALUES (:did, :oid, :poid, :ref, 'IDR', 'PROVIDER', 'Acceptance Paid Scenario', 'PROVIDER')"
            ),
            {"did": dispute_id, "oid": prov_id, "poid": payer_id, "ref": f"ACC-CANON-{uuid4().hex[:6]}"},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', 250.00, 75.00, 15.00, 'USD', 'EHR')"
            ),
            {"dcid": underpaid_canon_id, "did": dispute_id, "cnum": "ACC-PAID-LOW-001"},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '99213', '11', 250.00, 75.00, 15.00, 'USD')"
            ),
            {"dcid": underpaid_canon_id, "did": dispute_id},
        )
        approved_underpaid_intake_id = uuid4()
        db.execute(
            text("""INSERT INTO public.claim_intake
                (intake_id,source_system,source_claim_id,provider_organization_id,intake_status,
                 linked_dispute_claim_id,linked_dispute_id)
                VALUES (:iid,'Acceptance test','ACC-PAID-LOW-001',:provider,'APPROVED',:dcid,:did)"""),
            {"iid": approved_underpaid_intake_id, "provider": prov_id,
             "dcid": underpaid_canon_id, "did": dispute_id},
        )
        db.execute(
            text("""INSERT INTO public.claim_approval_decision
                (intake_id,canonical_dispute_claim_id,canonical_dispute_id,
                 provider_organization_id,approver_user_id,decision)
                VALUES (:iid,:dcid,:did,:provider,:approver,'APPROVED')"""),
            {"iid": approved_underpaid_intake_id, "dcid": underpaid_canon_id,
             "did": dispute_id, "provider": prov_id, "approver": _API_TEST_USER_ID},
        )
        _seed_canonical_approval_audit(
            db,
            intake_id=approved_underpaid_intake_id,
            provider_id=prov_id,
            dispute_claim_id=underpaid_canon_id,
        )
        db.commit()

    # Scenario 1: Staged FHIR intake via POST /claims/intake -> POST analysis -> GET analysis
    intake_payload = {
        "source_system": "EHR_ACCEPTANCE",
        "claim": {
            "resourceType": "Claim",
            "id": "ACCEPTANCE-AUDIT-B-001",
            "status": "active",
            "type": {"coding": [{"code": "professional"}]},
            "use": "claim",
            "created": "2026-11-01",
            "patient": {"reference": "Patient/PAT-ACC-1"},
            "provider": {"reference": "Organization/ORG-ACC-PROV"},
            "insurer": {"reference": "Organization/ORG-ACC-PAY"},
            "total": {"value": 250.0, "currency": "USD"},
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {
                        "coding": [
                            {
                                "system": "http://www.ama-assn.org/go/cpt",
                                "code": "99213",
                                "display": "Office outpatient visit 20-29 min",
                            }
                        ]
                    },
                    "servicedDate": "2026-11-01",
                    "locationCodeableConcept": {
                        "coding": [
                            {
                                "system": "https://www.cms.gov/Medicare/Coding/place-of-service-codes",
                                "code": "11",
                                "display": "Office",
                            }
                        ]
                    },
                    "quantity": {"value": 1},
                    "net": {"value": 250.0, "currency": "USD"},
                }
            ],
        },
    }
    intake_resp = api_client.post("/api/v1/provider-preidr/claims/intake", json=intake_payload)
    assert intake_resp.status_code == 201
    intake_body = intake_resp.json()
    assert Decimal(str(intake_body["normalized_claim"]["billed_amount"])) == Decimal("250.00")
    assert intake_body["normalized_claim"]["currency"] == "USD"
    assert intake_body["normalized_claim"]["lines"][0]["place_of_service"] == "11"
    assert intake_body["normalized_claim"]["lines"][0]["place_of_service_status"] == "VALID"
    intake_id = intake_body["intake"]["intake_id"]

    analysis_post = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis")
    assert analysis_post.status_code == 200, analysis_post.text
    analysis_id = analysis_post.json()["analysis_id"]

    analysis_get = api_client.get(f"/api/v1/provider-preidr/analysis/{analysis_id}")
    assert analysis_get.status_code == 200
    a1 = analysis_get.json()
    assert a1["financial"]["total_billed_header"] == "250.00"
    assert a1["financial"]["billed_amount_effective"] == "250.00"
    assert a1["financial"]["billed_amount_source"] == "HEADER"
    assert a1["financial"]["allowed_amount_effective"] is None
    assert a1["financial"]["paid_amount_effective"] is None
    assert a1["consistency"]["billed_consistency"]["status"] == "PERFECT_MATCH"
    assert a1["remittance"]["status"] == "MISSING_CLAIM_TOTALS"
    assert a1["remittance"]["is_reconciled"] is False
    assert a1["segmentation"]["assigned_segment"] == "OTHER"
    assert a1["segmentation"]["primary_place_of_service"] == "11"
    assert a1["segmentation"]["pos_status"] == "VALID"
    assert a1["segmentation"]["confidence"] == 0.0
    assert a1["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert a1["anomaly"]["anomaly_decision"] == "NOT_EVALUATED"
    assert a1["anomaly"]["anomaly_score"] is None
    assert a1["anomaly"]["payment_data_available"] is False
    assert a1["anomaly"]["external_benchmark_available"] is True
    assert a1["anomaly"]["external_benchmark_sample_count"] == 107

    # Scenario 2: Canonical claim with supplied underpayment ($15.00) -> evaluates anomaly score
    paid_post = api_client.post(f"/api/v1/provider-preidr/dispute-claims/{underpaid_canon_id}/analysis")
    assert paid_post.status_code == 200
    a2 = paid_post.json()
    assert a2["anomaly"]["evaluation_status"] == "EVALUATED"
    assert a2["anomaly"]["anomaly_decision"] == "ANOMALY_DETECTED"
    assert a2["anomaly"]["is_anomaly"] is True
    assert a2["anomaly"]["anomaly_score"] is not None and a2["anomaly"]["anomaly_score"] > 0.5
    assert a2["anomaly"]["payment_data_available"] is True

    # Verify A01 persisted columns (250.00 USD) and A02 SQL anomaly_score (NULL vs > 0.5)
    with Session(bind=isolated_api_engine) as db:
        intake_row = db.execute(
            text("SELECT billed_amount, currency FROM public.claim_intake WHERE intake_id = :iid"),
            {"iid": UUID(intake_id)},
        ).one()
        assert intake_row.billed_amount == Decimal("250.00")
        assert intake_row.currency == "USD"

        line_row = db.execute(
            text("SELECT source_net_amount, currency FROM public.claim_intake_line WHERE intake_id = :iid"),
            {"iid": UUID(intake_id)},
        ).one()
        assert line_row.source_net_amount == Decimal("250.00")
        assert line_row.currency == "USD"

        a1_sql = db.execute(
            text("SELECT anomaly_score, anomaly_severity FROM public.claim_analysis WHERE analysis_id = :aid"),
            {"aid": UUID(analysis_id)},
        ).one()
        assert a1_sql.anomaly_score is None
        assert a1_sql.anomaly_severity == "INSUFFICIENT_DATA"

        a2_sql = db.execute(
            text("SELECT anomaly_score, anomaly_severity FROM public.claim_analysis WHERE analysis_id = :aid"),
            {"aid": UUID(a2["analysis_id"])},
        ).one()
        assert a2_sql.anomaly_score is not None and a2_sql.anomaly_score > 0.5
        assert a2_sql.anomaly_severity == "HIGH"


def test_staged_claim_a02_eligibility_gate(api_client: TestClient, isolated_api_engine: Engine, a02_session_factory):
    """
    Staged claims with REFERENCE_FAILED or VALIDATION_FAILED must be blocked from
    A02 execution with HTTP 400, while unlinked READY_FOR_REVIEW and DUPLICATE_REVIEW
    staged claims remain eligible without requiring dispute linkage.
    """
    with a02_session_factory() as db:
        payer_id = uuid4()
        provider_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
                "VALUES (:pid, 'Gate Payer', 'PAYER'), (:provider, 'Gate Provider', 'PROVIDER')"
            ),
            {"pid": payer_id, "provider": provider_id},
        )
        _attach_api_test_provider_membership(db, provider_id)
        intake_map: dict[str, UUID] = {}
        blocked_ids: list[tuple[str, UUID]] = []
        allowed_ids: list[tuple[str, UUID]] = []
        for idx, status in enumerate(
            ("REFERENCE_FAILED", "VALIDATION_FAILED", "RECEIVED", "READY_FOR_REVIEW", "DUPLICATE_REVIEW")
        ):
            intake = ClaimIntake(
                source_system="PROVIDER_PORTAL",
                source_claim_id=f"GATE-{status}-{idx}",
                claim_type="PROFESSIONAL",
                claim_status="DENIED",
                provider_organization_id=provider_id,
                payer_organization_id=None if status == "REFERENCE_FAILED" else payer_id,
                billed_amount=None if status in ("RECEIVED", "READY_FOR_REVIEW") else Decimal("250.00"),
                allowed_amount=None,
                paid_amount=None,
                currency="USD",
                intake_status=status,
                raw_source={"item": [{"sequence": 1, "productOrService": {"coding": [{"code": "70551"}]}}]},
            )
            db.add(intake)
            db.flush()
            db.add(
                ClaimIntakeLine(
                    intake_id=intake.intake_id,
                    line_number=1,
                    service_code="70551",
                    service_date=date(2026, 2, 10),
                    units=Decimal("1"),
                    source_net_amount=None if status == "RECEIVED" else Decimal("250.00"),
                    currency="USD",
                )
            )
            intake_map[status] = intake.intake_id
            if status in ("REFERENCE_FAILED", "VALIDATION_FAILED"):
                blocked_ids.append((status, intake.intake_id))
            else:
                allowed_ids.append((status, intake.intake_id))
        db.commit()

    # Check A02 eligibility metadata via GET API list/detail
    list_resp = api_client.get("/api/v1/provider-preidr/claim-intakes?limit=50").json()
    by_id = {item["intake_id"]: item for item in list_resp["items"]}
    for status, iid in blocked_ids:
        assert by_id[str(iid)]["a02_eligible"] is False
        assert by_id[str(iid)]["a02_ineligible_reason"]
        detail = api_client.get(f"/api/v1/provider-preidr/claim-intakes/{iid}").json()
        assert detail["a02_eligible"] is False
        resp = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{iid}/analysis")
        assert resp.status_code == 400
        assert status in resp.json()["detail"]

    for status, iid in allowed_ids:
        assert by_id[str(iid)]["a02_eligible"] is True
        assert by_id[str(iid)]["a02_ineligible_reason"] is None
        resp = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{iid}/analysis")
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["analysis_status"] == "COMPLETED"
        assert "internal_payer_cohort_size" in payload["anomaly"]
        assert "internal_service_code_cohort_size" in payload["anomaly"]
        assert payload["anomaly"]["internal_comparison_used"] is False
        assert payload["anomaly"]["actual_benchmark_source"] == "NONE"

    # Confirm DUPLICATE_REVIEW intake_status was preserved after A02 execution
    dup_detail = api_client.get(
        f"/api/v1/provider-preidr/claim-intakes/{intake_map['DUPLICATE_REVIEW']}"
    ).json()
    assert dup_detail["intake_status"] == "DUPLICATE_REVIEW"

    # An unchanged explicit request reuses the prior immutable analysis.
    ready_iid = intake_map["READY_FOR_REVIEW"]
    v2_resp = api_client.post(f"/api/v1/provider-preidr/claim-intakes/{ready_iid}/analysis")
    assert v2_resp.status_code == 200
    assert v2_resp.json()["analysis_version"] == 1
    hist = api_client.get(f"/api/v1/provider-preidr/claim-intakes/{ready_iid}/analysis/history").json()
    assert hist["total"] == 1
    assert [i["analysis_version"] for i in hist["items"]] == [1]

