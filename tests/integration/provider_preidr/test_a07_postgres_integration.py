"""Live PostgreSQL integration tests for Agent A07: Batching Intelligence.

Executes strictly against the approved disposable PostgreSQL test cluster.
Never touches or migrates healthcare_dispute_db.
"""

from datetime import date, datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.assessment_repository import (
    BatchAssessmentRepository,
    compute_batch_input_hash,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchAssessmentResult,
    BatchCandidateClaim,
    BatchCandidateClaimLine,
    BatchingEligibilityStatus,
    BatchingRuleVersion,
    HumanReviewStatus,
    ProposedBatch,
    SimilarityPathway,
)
from backend.app.modules.provider_preidr.models.batch_assessment import BatchAssessmentRecord


@pytest.fixture(scope="module")
def disposable_engine():
    """Load engine pointing strictly to disposable test target."""
    env_file = Path(r"C:\Users\i-nandhini.annikalla\.gemini\antigravity\brain\b35a657c-8d3f-4da4-93ec-5e8a3048a14d\scratch\test_env.json")
    if not env_file.exists():
        pytest.skip("No disposable test environment configuration found")
    data = json.loads(env_file.read_text(encoding="utf-8"))
    db_url = data.get("PROVIDER_PREIDR_TEST_DATABASE_URL_A06")
    if not db_url:
        pytest.skip("PROVIDER_PREIDR_TEST_DATABASE_URL_A06 not configured")

    engine = create_engine(db_url)
    with engine.connect() as conn:
        identity = conn.execute(text("SELECT current_database(), inet_server_port()")).one()
        # Fail closed if target is not the disposable cluster on port 55433
        if identity[0] != "provider_preidr_a06_test" or identity[1] != 55433:
            raise RuntimeError(f"Unsafe database target detected: {identity}")
    yield engine
    engine.dispose()


def test_01_a07_migration_applied(disposable_engine):
    """Verify that Alembic migration 20261121_0021 created a07_batch_assessment."""
    with disposable_engine.connect() as conn:
        inspector = inspect(conn)
        tables = set(inspector.get_table_names(schema="public"))
        assert "a07_batch_assessment" in tables

        columns = {col["name"] for col in inspector.get_columns("a07_batch_assessment", schema="public")}
        required = {
            "assessment_id", "tenant_id", "generation_run_id", "input_hash",
            "governing_framework", "claims_evaluated", "lines_evaluated",
            "proposed_batches", "incompatible_claims", "unassigned_line_items",
            "llm_metadata", "calculation_trace", "human_review_status",
            "reviewer_decision", "reviewer_notes", "created_at",
        }
        assert required.issubset(columns)


def test_02_assessment_persistence_and_retrieval(disposable_engine):
    """Verify persisting and retrieving a real assessment via SQLAlchemy."""
    test_tenant = f"tenant-{uuid4().hex[:8]}"
    assessment_id = str(uuid4())

    sample_batch = ProposedBatch(
        proposed_batch_id=f"batch-{uuid4().hex[:8]}",
        group_index=1,
        claim_ids=["claim-pg-1"],
        line_item_ids=["line-pg-1"],
        qualified_line_item_count=1,
        provider_npi="1992837465",
        payer_id="PAYER-DISPOSABLE",
        similarity_pathway=SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE,
        earliest_service_date=date(2026, 11, 10),
        latest_service_date=date(2026, 11, 10),
        service_date_interval_business_days=1,
        status=BatchingEligibilityStatus.ELIGIBLE,
        governing_rule_id="RULE-BATCHING-2026-UPDATED",
        rule_version="CMS_2026_UPDATED",
    )

    assessment = BatchAssessmentResult(
        assessment_id=assessment_id,
        tenant_id=test_tenant,
        generation_run_id=f"run-{uuid4().hex[:8]}",
        created_at=datetime.now(timezone.utc),
        governing_framework=BatchingRuleVersion.CMS_2026_UPDATED,
        total_claims_evaluated=1,
        total_lines_evaluated=1,
        proposed_batches=[sample_batch],
        incompatible_claims=[],
        unassigned_line_items=[],
        llm_metadata={"used_ai": False, "note": "Disposable test verification"},
        calculation_trace=["Step 1: Test verified trace"],
    )

    with Session(disposable_engine) as session:
        repo = BatchAssessmentRepository(db_session=session)
        saved = repo.save_assessment(assessment)
        assert saved.assessment_id == assessment_id

        # Retrieve
        retrieved = repo.get_assessment(test_tenant, assessment_id)
        assert retrieved is not None
        assert retrieved.assessment_id == assessment_id
        assert retrieved.total_claims_evaluated == 1
        assert len(retrieved.proposed_batches) == 1
        assert retrieved.proposed_batches[0].provider_npi == "1992837465"


def test_03_tenant_isolation(disposable_engine):
    """Verify that querying an assessment with a different tenant_id returns None."""
    tenant_a = f"tenant-a-{uuid4().hex[:8]}"
    tenant_b = f"tenant-b-{uuid4().hex[:8]}"
    ass_id = str(uuid4())

    assessment = BatchAssessmentResult(
        assessment_id=ass_id,
        tenant_id=tenant_a,
        generation_run_id="run-iso-1",
        created_at=datetime.now(timezone.utc),
        governing_framework=BatchingRuleVersion.CMS_2026_UPDATED,
        total_claims_evaluated=1,
        total_lines_evaluated=1,
        proposed_batches=[],
        incompatible_claims=[],
        unassigned_line_items=[],
        llm_metadata={},
        calculation_trace=[],
    )

    with Session(disposable_engine) as session:
        repo = BatchAssessmentRepository(db_session=session)
        repo.save_assessment(assessment)

        # Access with correct tenant succeeds
        assert repo.get_assessment(tenant_a, ass_id) is not None

        # Access with incorrect tenant fails (None)
        assert repo.get_assessment(tenant_b, ass_id) is None


def test_04_duplicate_prevention(disposable_engine):
    """Verify that inserting duplicate input_hash on same tenant is idempotent."""
    tenant = f"tenant-dup-{uuid4().hex[:8]}"
    ass_id_1 = str(uuid4())
    ass_id_2 = str(uuid4())

    sample_batch = ProposedBatch(
        proposed_batch_id="batch-dup-1",
        group_index=1,
        claim_ids=["c1"],
        line_item_ids=["l1"],
        qualified_line_item_count=1,
        provider_npi="1992837465",
        payer_id="PAYER-DUP",
        similarity_pathway=SimilarityPathway.SAME_OR_COMPARABLE_SERVICE_CODE,
        earliest_service_date=date(2026, 11, 10),
        latest_service_date=date(2026, 11, 10),
        service_date_interval_business_days=1,
        status=BatchingEligibilityStatus.ELIGIBLE,
        governing_rule_id="RULE-BATCHING-2026-UPDATED",
        rule_version="CMS_2026_UPDATED",
    )

    # Identical content -> identical input hash
    assessment_1 = BatchAssessmentResult(
        assessment_id=ass_id_1,
        tenant_id=tenant,
        generation_run_id="run-dup-1",
        created_at=datetime.now(timezone.utc),
        governing_framework=BatchingRuleVersion.CMS_2026_UPDATED,
        total_claims_evaluated=1,
        total_lines_evaluated=1,
        proposed_batches=[sample_batch],
        incompatible_claims=[],
        unassigned_line_items=[],
        llm_metadata={},
        calculation_trace=[],
    )

    assessment_2 = BatchAssessmentResult(
        assessment_id=ass_id_2,
        tenant_id=tenant,
        generation_run_id="run-dup-1",
        created_at=datetime.now(timezone.utc),
        governing_framework=BatchingRuleVersion.CMS_2026_UPDATED,
        total_claims_evaluated=1,
        total_lines_evaluated=1,
        proposed_batches=[sample_batch],
        incompatible_claims=[],
        unassigned_line_items=[],
        llm_metadata={},
        calculation_trace=[],
    )

    with Session(disposable_engine) as session:
        repo = BatchAssessmentRepository(db_session=session)
        repo.save_assessment(assessment_1)
        # Attempt duplicate insert
        repo.save_assessment(assessment_2)

        # Confirm only one row exists with this input hash
        hash_val = compute_batch_input_hash(assessment_1)
        rows = session.execute(
            select(BatchAssessmentRecord).where(
                BatchAssessmentRecord.tenant_id == tenant,
                BatchAssessmentRecord.input_hash == hash_val,
            )
        ).scalars().all()
        assert len(rows) == 1
        assert str(rows[0].assessment_id) == ass_id_1


def test_05_historical_assessments_remain_available(disposable_engine):
    """Verify that multiple historical assessments can be stored and listed."""
    tenant = f"tenant-hist-{uuid4().hex[:8]}"

    with Session(disposable_engine) as session:
        repo = BatchAssessmentRepository(db_session=session)
        for i in range(3):
            ass = BatchAssessmentResult(
                assessment_id=str(uuid4()),
                tenant_id=tenant,
                generation_run_id=f"run-{i}",
                created_at=datetime.now(timezone.utc),
                governing_framework=BatchingRuleVersion.CMS_2026_UPDATED,
                total_claims_evaluated=i + 1,
                total_lines_evaluated=i + 1,
                proposed_batches=[],
                incompatible_claims=[],
                unassigned_line_items=[],
                llm_metadata={},
                calculation_trace=[f"Run {i}"],
            )
            repo.save_assessment(ass)

        # Direct DB count check
        count = session.execute(
            text("SELECT count(*) FROM public.a07_batch_assessment WHERE tenant_id = :tenant"),
            {"tenant": tenant},
        ).scalar()
        assert count == 3
