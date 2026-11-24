"""Live PostgreSQL integration tests for Agent A05: Federal IDR Eligibility Engine.

Executes strictly against the approved disposable PostgreSQL test container.
Never connects to or alters healthcare_dispute_db on localhost:5432.
"""

from decimal import Decimal
import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility import (
    A05EligibilityRequest,
    CoverageType,
    FederalIdrEligibilityAgent,
    IdrEligibilityRepository,
    NetworkStatus,
    ServiceType,
    StatutoryRegime,
    compute_eligibility_input_hash,
)
from backend.app.modules.provider_preidr.models.idr_eligibility_determination import (
    IdrEligibilityDeterminationRecord,
)

DISPOSABLE_PG_URL = os.getenv(
    "PROVIDER_PREIDR_TEST_DATABASE_URL_A05",
    "postgresql+psycopg2://provider_preidr_a02_a03_test:zRcB6lz5t2XRpOVfF8ItSSg46122gbVLckQL5RewH3QcqurcQUGk-2j1rP8e0s05@127.0.0.1:55432/provider_preidr_a02_a03_test",
)


@pytest.fixture(scope="module")
def pg_engine():
    """Verify safe disposable test container identity before running tests."""
    engine = create_engine(DISPOSABLE_PG_URL)
    with engine.connect() as conn:
        identity = conn.execute(text("SELECT current_database(), inet_server_port()")).one()
        # Fail closed: must be disposable target on port 55432
        if identity[0] != "provider_preidr_a02_a03_test" or identity[1] != 55432:
            raise RuntimeError(f"Unsafe target database detected: {identity}")
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(pg_engine):
    with Session(pg_engine) as session:
        yield session
        session.rollback()


def test_01_a05_migration_schema_conformance(pg_engine):
    """Verify that Alembic migration 20261122_0023 created table idr_eligibility_determinations."""
    with pg_engine.connect() as conn:
        inspector = inspect(conn)
        tables = set(inspector.get_table_names(schema="public"))
        assert "idr_eligibility_determinations" in tables

        columns = {col["name"]: col for col in inspector.get_columns("idr_eligibility_determinations", schema="public")}
        required_cols = {
            "determination_id",
            "provider_organization_id",
            "claim_id",
            "input_hash",
            "claim_version",
            "is_eligible",
            "status",
            "statutory_regime",
            "service_type",
            "coverage_type",
            "federal_admin_fee",
            "state_specified_process_name",
            "eligibility_rationale",
            "exclusion_reasons",
            "missing_evidence_required",
            "evaluated_facts",
            "unresolved_facts",
            "estimated_entity_fee_range",
            "rule_version",
            "confidence",
            "raw_input",
            "created_at",
        }
        assert required_cols.issubset(set(columns.keys()))


def test_02_live_save_and_retrieve_determination(db_session):
    """Test persisting a live Federal IDR eligibility determination in PostgreSQL and retrieving it."""
    repo = IdrEligibilityRepository(db_session=db_session)
    agent = FederalIdrEligibilityAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
        state_of_service="TX",
    )

    output = agent.evaluate(req, db=db_session, persist=True)
    assert output.determination_id is not None
    assert output.is_eligible is True
    assert output.status == "ELIGIBLE"

    # Retrieve from PostgreSQL by determination ID
    saved = repo.get_by_id(org_id, output.determination_id, db=db_session)
    assert saved is not None
    assert saved.determination_id == output.determination_id
    assert saved.claim_id == claim_id
    assert saved.provider_organization_id == org_id
    assert saved.result.statutory_regime == StatutoryRegime.FEDERAL_NSA
    assert saved.result.service_type == ServiceType.EMERGENCY
    assert saved.result.federal_admin_fee == Decimal("15.00")
    assert saved.result.rule_version == "45CFR149_2026_V1"

    # Verify physical row in database
    row = db_session.execute(
        select(IdrEligibilityDeterminationRecord).where(
            IdrEligibilityDeterminationRecord.determination_id == output.determination_id
        )
    ).scalar_one()
    assert row.is_eligible is True
    assert row.claim_id == claim_id
    assert row.evaluated_facts["place_of_service"] == "23"


def test_03_live_deduplication_on_identical_eligibility_facts(db_session):
    """Replaying identical statutory facts must not duplicate records in PostgreSQL."""
    repo = IdrEligibilityRepository(db_session=db_session)
    agent = FederalIdrEligibilityAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )

    out1 = agent.evaluate(req, db=db_session, persist=True)
    out2 = agent.evaluate(req, db=db_session, persist=True)

    rows = db_session.execute(
        select(IdrEligibilityDeterminationRecord).where(
            IdrEligibilityDeterminationRecord.provider_organization_id == org_id,
            IdrEligibilityDeterminationRecord.claim_id == claim_id,
        )
    ).scalars().all()

    assert len(rows) == 1
    assert rows[0].determination_id == out1.determination_id


def test_04_live_historical_versions_on_claim_fact_updates(db_session):
    """Updating facts (e.g., executing a balance billing waiver) creates distinct historical records."""
    repo = IdrEligibilityRepository(db_session=db_session)
    agent = FederalIdrEligibilityAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    # Fact set 1: Eligible emergency care
    req_v1 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )
    agent.evaluate(req_v1, db=db_session, persist=True)

    # Fact set 2: Elective care with executed Notice and Consent waiver
    req_v2 = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="22",
        facility_network_status="IN_NETWORK",
        provider_specialty="ORTHOPEDIC_SURGERY",
        notice_and_consent_given=True,
    )
    agent.evaluate(req_v2, db=db_session, persist=True)

    hist = repo.list_for_claim(org_id, claim_id, db=db_session)
    assert len(hist) == 2

    latest = repo.get_latest_for_claim(org_id, claim_id, db=db_session)
    assert latest is not None
    assert latest.result.is_eligible is False
    assert any("Notice" in e and "Consent" in e for e in latest.result.exclusion_reasons)


def test_05_live_tenant_isolation_in_database(db_session):
    """Tenant B cannot access Tenant A's statutory determinations directly in PostgreSQL."""
    repo = IdrEligibilityRepository(db_session=db_session)
    agent = FederalIdrEligibilityAgent(repository=repo)

    org_a = uuid4()
    org_b = uuid4()
    claim_id = uuid4()

    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_a,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )
    out = agent.evaluate(req, db=db_session, persist=True)

    assert repo.get_by_id(org_b, out.determination_id, db=db_session) is None
    assert repo.get_latest_for_claim(org_b, claim_id, db=db_session) is None
    assert len(repo.list_for_claim(org_b, claim_id, db=db_session)) == 0
