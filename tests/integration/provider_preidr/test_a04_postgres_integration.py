"""Live PostgreSQL integration tests for Agent A04: CARC/RARC Intelligence.

Executes strictly against the approved disposable PostgreSQL test container.
Never connects to or alters healthcare_dispute_db on localhost:5432.
"""

from decimal import Decimal
import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence import (
    CarcRarcAssessmentRepository,
    CarcRarcIntelligenceAgent,
    CarcRarcInterpretationRequest,
    compute_carc_rarc_input_hash,
)
from backend.app.modules.provider_preidr.models.carc_rarc_assessment import (
    CarcRarcAssessmentRecord,
)

DISPOSABLE_PG_URL = os.getenv(
    "PROVIDER_PREIDR_TEST_DATABASE_URL_A04",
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


def test_01_a04_migration_schema_conformance(pg_engine):
    """Verify that Alembic migration 20261122_0022 created table carc_rarc_assessments."""
    with pg_engine.connect() as conn:
        inspector = inspect(conn)
        tables = set(inspector.get_table_names(schema="public"))
        assert "carc_rarc_assessments" in tables

        columns = {col["name"]: col for col in inspector.get_columns("carc_rarc_assessments", schema="public")}
        required_cols = {
            "assessment_id",
            "provider_organization_id",
            "claim_id",
            "input_hash",
            "claim_version",
            "is_downcoded",
            "overall_denial_category",
            "primary_disallowance_reason",
            "carc_codes",
            "rarc_codes",
            "claim_level_codes",
            "line_level_codes",
            "clinical_rebuttal",
            "recommended_dispute_arguments",
            "rule_or_model_version",
            "llm_enhanced",
            "confidence",
            "source_artifacts",
            "raw_input",
            "created_at",
        }
        assert required_cols.issubset(set(columns.keys()))


def test_02_live_save_and_retrieve_assessment(db_session):
    """Test persisting a live CARC/RARC assessment in PostgreSQL and retrieving it."""
    repo = CarcRarcAssessmentRepository(db_session=db_session)
    agent = CarcRarcIntelligenceAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
        carc_codes=["CO-150", "CO-45"],
        rarc_codes=["MA01"],
        procedure_code="99285",
        billed_amount=Decimal("12500.00"),
        allowed_amount=Decimal("1800.00"),
        paid_amount=Decimal("1200.00"),
        clinical_summary="Trauma resuscitation operative note.",
    )

    output = agent.interpret(req, db=db_session, persist=True)
    assert output.assessment_id is not None
    assert output.is_downcoded is True

    # Retrieve from PostgreSQL by ID
    saved = repo.get_by_id(org_id, output.assessment_id, db=db_session)
    assert saved is not None
    assert saved.assessment_id == output.assessment_id
    assert saved.claim_id == claim_id
    assert saved.provider_organization_id == org_id
    assert saved.result.overall_denial_category == "IMPROPER_DOWNCODING"
    assert saved.result.primary_disallowance_reason is not None
    assert saved.result.rule_or_model_version == "CMS_X12_835_2026_V1"

    # Verify physical row in database
    row = db_session.execute(
        select(CarcRarcAssessmentRecord).where(
            CarcRarcAssessmentRecord.assessment_id == output.assessment_id
        )
    ).scalar_one()
    assert row.is_downcoded is True
    assert row.claim_id == claim_id


def test_03_live_deduplication_on_identical_input(db_session):
    """Replaying identical inputs must not duplicate records in PostgreSQL."""
    repo = CarcRarcAssessmentRepository(db_session=db_session)
    agent = CarcRarcIntelligenceAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
        carc_codes=["CO-50"],
        procedure_code="99214",
    )

    out1 = agent.interpret(req, db=db_session, persist=True)
    out2 = agent.interpret(req, db=db_session, persist=True)

    # Count rows in PostgreSQL for this claim
    rows = db_session.execute(
        select(CarcRarcAssessmentRecord).where(
            CarcRarcAssessmentRecord.provider_organization_id == org_id,
            CarcRarcAssessmentRecord.claim_id == claim_id,
        )
    ).scalars().all()

    assert len(rows) == 1
    assert rows[0].assessment_id == out1.assessment_id


def test_04_live_historical_versions_on_claim_evolution(db_session):
    """Multiple different assessments for the same claim create distinct historical records."""
    repo = CarcRarcAssessmentRepository(db_session=db_session)
    agent = CarcRarcIntelligenceAgent(repository=repo)

    org_id = uuid4()
    claim_id = uuid4()

    req_v1 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
        carc_codes=["CO-16"],
    )
    agent.interpret(req_v1, db=db_session, persist=True)

    req_v2 = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
        carc_codes=["CO-16", "CO-150"],
    )
    agent.interpret(req_v2, db=db_session, persist=True)

    hist = repo.list_for_claim(org_id, claim_id, db=db_session)
    assert len(hist) == 2

    latest = repo.get_latest_for_claim(org_id, claim_id, db=db_session)
    assert latest is not None
    assert latest.result.is_downcoded is True


def test_05_live_tenant_isolation_in_database(db_session):
    """Tenant B cannot read Tenant A's records directly in PostgreSQL."""
    repo = CarcRarcAssessmentRepository(db_session=db_session)
    agent = CarcRarcIntelligenceAgent(repository=repo)

    org_a = uuid4()
    org_b = uuid4()
    claim_id = uuid4()

    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_a,
        carc_codes=["CO-45"],
    )
    out = agent.interpret(req, db=db_session, persist=True)

    # Query with Org B credentials yields None
    assert repo.get_by_id(org_b, out.assessment_id, db=db_session) is None
    assert repo.get_latest_for_claim(org_b, claim_id, db=db_session) is None
    assert len(repo.list_for_claim(org_b, claim_id, db=db_session)) == 0
