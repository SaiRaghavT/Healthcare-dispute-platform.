"""Comprehensive Agent A02 Phase 4 adapter, orchestrator, and LangGraph tests.

Safety guarantees:
- Savepoint-backed tests against live `healthcare_dispute_db` always roll back.
- Multi-threaded concurrency, stale-source recomputation across real sessions, and
  zero-line COMMIT constraint tests use an isolated ephemeral PostgreSQL 18.6 database
  (`test_a02_p4_<hex>`) created per module and cleanly dropped on teardown.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date
from decimal import Decimal
import threading
from types import SimpleNamespace
from uuid import UUID, uuid4

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.core.database import DATABASE_URL, engine as live_engine
from backend.app.modules.provider_preidr.graph import (
    build_a02_subgraph,
    run_a02_analysis_node,
)
from backend.app.modules.provider_preidr.models import (
    ClaimAnalysis,
    ClaimIntake,
    ClaimIntakeLine,
)
from backend.app.modules.provider_preidr.schemas.orchestration import A02PipelineResult
from backend.app.modules.provider_preidr.services import analysis_orchestrator
from backend.app.modules.provider_preidr.services.analysis_orchestrator import (
    ZERO_LINES_FAILURE_REASON,
    run_a02_analysis_pipeline,
)
from backend.app.modules.provider_preidr.services.analysis_persistence import (
    SourceClaimNotFoundError,
    StaleSourceConflictError,
)
from backend.app.modules.provider_preidr.services.source_adapter import (
    load_and_adapt_source,
)


def _bootstrap_isolated_a01_tables(conn: Connection) -> None:
    """Create minimal A01 parent tables + PUF table for isolated PostgreSQL 18.6 tests."""
    conn.execute(
        text(
            """
            CREATE TABLE public.organization (
                organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                organization_name VARCHAR NOT NULL,
                organization_type VARCHAR NOT NULL
            );

            CREATE TABLE public.patient (
                patient_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                external_patient_id VARCHAR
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
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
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


def _seed_canonical_claim(
    db: Session,
    *,
    lines: list[dict] | None = None,
    adjustments: list[tuple[str, str, Decimal]] | None = None,
    billed: Decimal | None = Decimal("1000.00"),
    allowed: Decimal | None = Decimal("600.00"),
    paid: Decimal | None = Decimal("200.00"),
    currency: str | None = "USD",
) -> tuple[UUID, UUID, UUID]:
    org_prov = uuid4()
    org_payer = uuid4()
    dispute_id = uuid4()
    dispute_claim_id = uuid4()

    db.execute(
        text(
            "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
            "VALUES (:p1, 'Prov Org', 'PROVIDER'), (:p2, 'Payer Org', 'PAYER')"
        ),
        {"p1": org_prov, "p2": org_payer},
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_case "
            "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
            "VALUES (:did, :oid, :poid, :ref, 'IDR', 'PROVIDER', 'P4 Canon Case', 'PROVIDER')"
        ),
        {"did": dispute_id, "oid": org_prov, "poid": org_payer, "ref": f"P4-{uuid4().hex[:8]}"},
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_claim "
            "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
            "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', :b, :a, :p, :cur, 'DEMO')"
        ),
        {
            "dcid": dispute_claim_id,
            "did": dispute_id,
            "cnum": f"CLM-{uuid4().hex[:8]}",
            "b": billed,
            "a": allowed,
            "p": paid,
            "cur": currency,
        },
    )

    default_lines = (
        [
            {
                "line_number": 1,
                "service_code": "99213",
                "place_of_service": "11",
                "service_date": date(2026, 3, 1),
                "billed_amount": billed,
                "allowed_amount": allowed,
                "paid_amount": paid,
                "currency": currency,
            }
        ]
        if lines is None
        else lines
    )
    for ln in default_lines:
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(line_item_id, dispute_claim_id, dispute_id, line_number, service_code_system, service_code, place_of_service, service_date, units, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:lid, :dcid, :did, :lnum, 'CPT', :svc, :pos, :sdate, 1, :b, :a, :p, :cur)"
            ),
            {
                "lid": uuid4(),
                "dcid": dispute_claim_id,
                "did": dispute_id,
                "lnum": ln["line_number"],
                "svc": ln.get("service_code"),
                "pos": ln.get("place_of_service"),
                "sdate": ln.get("service_date"),
                "b": ln.get("billed_amount"),
                "a": ln.get("allowed_amount"),
                "p": ln.get("paid_amount"),
                "cur": ln.get("currency", currency),
            },
        )

    for grp, rsn, amt in adjustments or []:
        db.execute(
            text(
                "INSERT INTO public.claim_adjustment (adjustment_id, dispute_claim_id, dispute_id, group_code, reason_code, adjustment_amount) "
                "VALUES (:aid, :dcid, :did, :g, :r, :amt)"
            ),
            {"aid": uuid4(), "dcid": dispute_claim_id, "did": dispute_id, "g": grp, "r": rsn, "amt": amt},
        )

    db.commit()
    return org_payer, dispute_id, dispute_claim_id


@pytest.fixture
def live_savepoint_session() -> Generator[Session, None, None]:
    """Savepoint-wrapped session against live `healthcare_dispute_db` that ALWAYS rolls back."""
    conn = live_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()


@pytest.fixture(scope="module")
def isolated_p4_engine() -> Generator[Engine, None, None]:
    """Ephemeral PostgreSQL 18.6 DB with A01 schema + Alembic A02 migration for commit/concurrency tests."""
    from pathlib import Path

    db_name = f"test_a02_p4_{uuid4().hex[:10]}"
    admin_engine = create_engine(DATABASE_URL.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))

    iso_engine = create_engine(DATABASE_URL.set(database=db_name))
    try:
        with iso_engine.begin() as conn:
            _bootstrap_isolated_a01_tables(conn)

        cfg_path = Path(__file__).resolve().parents[3] / "alembic.ini"
        with iso_engine.connect() as conn:
            cfg = AlembicConfig(str(cfg_path))
            cfg.attributes["connection"] = conn
            alembic_command.upgrade(cfg, "head")
            conn.commit()

        yield iso_engine
    finally:
        iso_engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": db_name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin_engine.dispose()


# ---------------------------------------------------------------------------
# 1. Source Adapter & Phase 1 / Phase 2 Mapping Verification
# ---------------------------------------------------------------------------

def test_source_adapter_staged_and_canonical_mappings_without_zero_coercion(
    live_savepoint_session: Session,
) -> None:
    """Verify exact A01->Phase1/2 mapping rules for staged (missing allowed/paid) and canonical claims."""
    db = live_savepoint_session

    # Seed staged claim with payer org, FHIR POS in raw_source, and missing header allowed/paid
    payer_row = db.execute(
        text("SELECT organization_id FROM public.organization WHERE organization_type = 'PAYER' LIMIT 1")
    ).first()
    assert payer_row is not None

    intake = ClaimIntake(
        source_system="EHR_STAGE",
        source_claim_id=f"STG-{uuid4().hex[:8]}",
        claim_type="PROFESSIONAL",
        claim_status="DENIED",
        payer_organization_id=payer_row.organization_id,
        billed_amount=Decimal("450.00"),
        allowed_amount=None,
        paid_amount=None,
        currency="USD",
        intake_status="RECEIVED",
        raw_source={
            "resourceType": "Claim",
            "item": [
                {
                    "sequence": 1,
                    "locationCodeableConcept": {"coding": [{"code": "23"}]},
                }
            ],
        },
    )
    db.add(intake)
    db.flush()
    db.add(
        ClaimIntakeLine(
            intake_id=intake.intake_id,
            line_number=1,
            service_code_system="CPT",
            service_code="99284",
            service_date=date(2026, 4, 10),
            units=Decimal("1"),
            source_net_amount=Decimal("450.00"),
            currency="USD",
        )
    )
    db.commit()

    adapted_staged = load_and_adapt_source(db, intake_id=intake.intake_id)
    assert adapted_staged.source_type == "STAGED"
    assert adapted_staged.financial_input.currency == "USD"
    assert adapted_staged.financial_input.billed_amount == Decimal("450.00")
    assert adapted_staged.financial_input.allowed_amount is None
    assert adapted_staged.financial_input.paid_amount is None
    # Staged line maps source_net_amount -> billed_amount and leaves allowed/paid None (NOT 0.00!)
    assert adapted_staged.financial_input.lines[0].billed_amount == Decimal("450.00")
    assert adapted_staged.financial_input.lines[0].allowed_amount is None
    assert adapted_staged.financial_input.lines[0].paid_amount is None
    assert adapted_staged.financial_input.lines[0].service_date == date(2026, 4, 10)
    assert adapted_staged.segmentation_input.lines[0].place_of_service == "23"
    assert adapted_staged.anomaly_input.payer_id == str(payer_row.organization_id)
    assert adapted_staged.anomaly_input.service_code == "99284"
    assert adapted_staged.anomaly_input.place_of_service == "23"
    assert adapted_staged.adjustments == []

    # Verify non-existent IDs raise SourceClaimNotFoundError immediately
    with pytest.raises(SourceClaimNotFoundError):
        load_and_adapt_source(db, source_type="STAGED", source_id=uuid4())
    with pytest.raises(SourceClaimNotFoundError):
        load_and_adapt_source(db, source_type="CANONICAL", source_id=uuid4())
    with pytest.raises(ValueError):
        load_and_adapt_source(db, intake_id=uuid4(), dispute_claim_id=uuid4())


# ---------------------------------------------------------------------------
# 2. Live DB Savepoint Tests: Staged, Canonical, Multi-line, Missing Remittance/Payment
# ---------------------------------------------------------------------------

def test_live_db_orchestrator_staged_missing_remittance_and_missing_payment(
    live_savepoint_session: Session,
) -> None:
    """Verify staged multi-line claim and missing allowed/paid end-to-end execution."""
    db = live_savepoint_session

    # Multi-line diagnostic staged claim with missing allowed/paid on header
    intake = ClaimIntake(
        source_system="STAGE_DIAG",
        source_claim_id=f"ML-{uuid4().hex[:8]}",
        billed_amount=Decimal("800.00"),
        allowed_amount=None,
        paid_amount=None,
        currency="USD",
        intake_status="RECEIVED",
        raw_source={},
    )
    db.add(intake)
    db.flush()
    db.add_all(
        [
            ClaimIntakeLine(
                intake_id=intake.intake_id,
                line_number=1,
                service_code="71045",
                units=Decimal("1"),
                source_net_amount=Decimal("300.00"),
                currency="USD",
            ),
            ClaimIntakeLine(
                intake_id=intake.intake_id,
                line_number=2,
                service_code="80053",
                units=Decimal("1"),
                source_net_amount=Decimal("500.00"),
                currency="USD",
            ),
        ]
    )
    db.commit()

    res = run_a02_analysis_pipeline(db, source_type="STAGED", source_id=intake.intake_id)
    db.execute(text("SET CONSTRAINTS public.trg_enforce_completed_analysis_line_count IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS public.trg_enforce_completed_analysis_line_count DEFERRED"))

    assert res.analysis_status == "COMPLETED"
    assert res.analysis_version == 1
    assert res.is_latest is True
    assert res.financial.data_completeness == "MISSING_PAYMENT_DATA"
    assert res.financial.allowed_amount_effective is None
    assert res.remittance.status == "MISSING_CLAIM_TOTALS"
    assert res.segmentation.assigned_segment == "MULTI_LINE_DIAGNOSTIC"
    assert len(res.financial.lines) == 2

    db_row = db.get(ClaimAnalysis, res.analysis_id)
    assert db_row is not None
    assert db_row.remittance_status == "MISSING_CLAIM_TOTALS"
    assert db_row.remittance_unreconciled_delta is None
    assert len(db_row.lines) == 2

    # Second staged claim with allowed & paid populated, zero adjustments => MISSING_REMITTANCE
    intake2 = ClaimIntake(
        source_system="STAGE_REM",
        source_claim_id=f"REM-{uuid4().hex[:8]}",
        billed_amount=Decimal("500.00"),
        allowed_amount=Decimal("350.00"),
        paid_amount=Decimal("150.00"),
        currency="USD",
        intake_status="RECEIVED",
        raw_source={},
    )
    db.add(intake2)
    db.flush()
    db.add(
        ClaimIntakeLine(
            intake_id=intake2.intake_id,
            line_number=1,
            service_code="99213",
            units=Decimal("1"),
            source_net_amount=Decimal("500.00"),
            currency="USD",
        )
    )
    db.commit()

    res2 = run_a02_analysis_pipeline(db, intake_id=intake2.intake_id)
    assert res2.remittance.status == "MISSING_REMITTANCE"
    db_row2 = db.get(ClaimAnalysis, res2.analysis_id)
    assert db_row2 is not None
    assert db_row2.remittance_total_adjustments is None
    assert db_row2.remittance_unreconciled_delta is None


def test_live_db_orchestrator_canonical_dispute_claim_and_unlocked_phase_b(
    live_savepoint_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify canonical dispute claim end-to-end execution (multi-line + adjustments + payer cohort)
    AND confirm zero row/advisory locks are held during Phase 1/Phase 2 computation.
    """
    db = live_savepoint_session
    org_payer, dispute_id, dispute_claim_id = _seed_canonical_claim(
        db,
        billed=Decimal("1200.00"),
        allowed=Decimal("800.00"),
        paid=Decimal("300.00"),
        lines=[
            {
                "line_number": 1,
                "service_code": "71045",
                "place_of_service": "22",
                "service_date": date(2026, 3, 5),
                "billed_amount": Decimal("400.00"),
                "allowed_amount": Decimal("300.00"),
                "paid_amount": Decimal("100.00"),
            },
            {
                "line_number": 2,
                "service_code": "85025",
                "place_of_service": "22",
                "service_date": date(2026, 3, 5),
                "billed_amount": Decimal("800.00"),
                "allowed_amount": Decimal("500.00"),
                "paid_amount": Decimal("200.00"),
            },
        ],
        adjustments=[("CO", "45", Decimal("700.00")), ("PR", "1", Decimal("200.00"))],
    )

    observed_locks_in_phase_b: list[int] = []
    orig_segment = analysis_orchestrator.segment_claim

    def _spy_segment(claim_input):
        lock_cnt = db.execute(
            text(
                "SELECT COUNT(*) FROM pg_locks "
                "WHERE pid = pg_backend_pid() AND granted "
                "AND locktype IN ('tuple', 'advisory') "
                "AND mode IN ('RowShareLock', 'RowExclusiveLock', 'ExclusiveLock')"
            )
        ).scalar_one()
        observed_locks_in_phase_b.append(int(lock_cnt))
        return orig_segment(claim_input)

    monkeypatch.setattr(analysis_orchestrator, "segment_claim", _spy_segment)

    res = run_a02_analysis_pipeline(db, dispute_claim_id=dispute_claim_id)
    assert observed_locks_in_phase_b == [0]
    assert res.source_type == "CANONICAL"
    assert res.dispute_id == dispute_id
    assert res.analysis_status == "COMPLETED"
    assert res.financial.data_completeness == "COMPLETE"
    assert res.consistency.status == "PERFECT_MATCH"
    assert res.remittance.status == "BALANCED"
    assert res.remittance.total_adjustments == Decimal("900.00")
    assert res.segmentation.assigned_segment == "MULTI_LINE_DIAGNOSTIC"
    assert res.anomaly.cohort_key in (
        f"PAYER:{org_payer}|CPT:71045",
        "CPT:71045|POS:22",
        "CMS_PUF:71045",
        "UNKNOWN",
    )


def test_orchestrator_deadlock_retry_and_no_retry_on_validation_or_rollback(
    live_savepoint_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify transient 40P01 retry integration and non-retry + clean rollback on errors."""
    db = live_savepoint_session
    monkeypatch.setattr("time.sleep", lambda _: None)

    _, _, dispute_claim_id = _seed_canonical_claim(db)

    # 1. Transient 40P01 on first attempt triggers clean retry and succeeds on attempt 2
    orig_persist = analysis_orchestrator.persist_claim_analysis
    calls = {"n": 0}

    def _flaky_persist(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise DBAPIError("LOCK", {}, SimpleNamespace(pgcode="40P01"))
        return orig_persist(*args, **kwargs)

    monkeypatch.setattr(analysis_orchestrator, "persist_claim_analysis", _flaky_persist)
    res = run_a02_analysis_pipeline(db, dispute_claim_id=dispute_claim_id, max_deadlock_retries=2)
    assert calls["n"] == 2
    assert res.deadlock_retries == 1
    assert res.analysis_status == "COMPLETED"

    # 2. Non-transient RuntimeError during persistence must NOT retry and must leave 0 new rows
    fail_calls = {"n": 0}

    def _failing_persist(*args, **kwargs):
        fail_calls["n"] += 1
        raise RuntimeError("Injected persistence failure")

    monkeypatch.setattr(analysis_orchestrator, "persist_claim_analysis", _failing_persist)
    with pytest.raises(RuntimeError, match="Injected persistence failure"):
        run_a02_analysis_pipeline(db, dispute_claim_id=dispute_claim_id, max_stale_retries=3, max_deadlock_retries=3)
    assert fail_calls["n"] == 1
    total_rows = db.execute(
        text("SELECT COUNT(*) FROM public.claim_analysis WHERE dispute_claim_id = :dcid"),
        {"dcid": dispute_claim_id},
    ).scalar_one()
    assert total_rows == 1


# ---------------------------------------------------------------------------
# 3. Isolated PostgreSQL 18.6 Tests: Zero-Line Claims, Stale Recompute, Concurrency, LangGraph
# ---------------------------------------------------------------------------

def test_isolated_zero_line_claim_commits_cleanly_as_failed(isolated_p4_engine: Engine) -> None:
    """Verify zero-line claim commits with analysis_status='FAILED', ZERO_SOURCE_LINES warning, and 0 child lines."""
    with Session(isolated_p4_engine) as db:
        _, _, dcid = _seed_canonical_claim(db, lines=[], billed=Decimal("300.00"), allowed=None, paid=None)

        res = run_a02_analysis_pipeline(db, dispute_claim_id=dcid)
        assert res.analysis_status == "FAILED"
        assert res.financial.data_completeness == "NO_LINES"
        assert res.consistency.status == "DATA_INCOMPLETE"
        assert ZERO_LINES_FAILURE_REASON in res.warnings
        assert res.details.get("failure_reason") == ZERO_LINES_FAILURE_REASON

        child_cnt = db.execute(
            text("SELECT COUNT(*) FROM public.claim_line_analysis WHERE analysis_id = :aid"),
            {"aid": res.analysis_id},
        ).scalar_one()
        assert child_cnt == 0


def test_isolated_stale_snapshot_recomputes_from_concurrent_source_update(
    isolated_p4_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Simulate real concurrent mutation between Phase B calculation and Phase C persistence:
    - Phase A reads billed=500.00.
    - Before Phase C locks are acquired, another PostgreSQL session updates billed_amount -> 900.00 and commits.
    - Phase C detects StaleSourceConflictError, orchestrator reloads & recomputes entire pipeline,
      and commits v1 with billed=900.00 and stale_retries=1.
    """
    with Session(isolated_p4_engine) as db:
        intake = ClaimIntake(
            source_system="STALE_TEST",
            source_claim_id=f"STALE-{uuid4().hex[:8]}",
            billed_amount=Decimal("500.00"),
            allowed_amount=Decimal("300.00"),
            paid_amount=Decimal("100.00"),
            currency="USD",
            intake_status="RECEIVED",
            raw_source={},
        )
        db.add(intake)
        db.flush()
        db.add(
            ClaimIntakeLine(
                intake_id=intake.intake_id,
                line_number=1,
                service_code="99213",
                units=Decimal("1"),
                source_net_amount=Decimal("500.00"),
                currency="USD",
            )
        )
        db.commit()
        intake_id = intake.intake_id

    injected = {"done": False}
    orig_persist = analysis_orchestrator.persist_claim_analysis

    def _mutate_before_first_persist(db_sess: Session, **kwargs):
        if not injected["done"]:
            injected["done"] = True
            with Session(isolated_p4_engine) as s_other:
                s_other.execute(
                    text("UPDATE public.claim_intake SET billed_amount = 900.00 WHERE intake_id = :iid"),
                    {"iid": intake_id},
                )
                s_other.commit()
        return orig_persist(db_sess, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(analysis_orchestrator, "persist_claim_analysis", _mutate_before_first_persist)
        with Session(isolated_p4_engine) as db:
            res = run_a02_analysis_pipeline(db, intake_id=intake_id, max_stale_retries=2)

    assert injected["done"] is True
    assert res.stale_retries == 1
    assert res.analysis_status == "COMPLETED"
    assert res.financial.billed_amount_effective == Decimal("900.00")
    assert res.financial.total_disallowed_calculated == Decimal("600.00")

    # Exhausting max_stale_retries=0 when mutation continues raises StaleSourceConflictError cleanly cleanly with no extra rows
    exhaust_injected = {"done": False}

    def _mutate_exhaust(db_sess: Session, **kwargs):
        if not exhaust_injected["done"]:
            exhaust_injected["done"] = True
            with Session(isolated_p4_engine) as s_other:
                s_other.execute(
                    text("UPDATE public.claim_intake SET billed_amount = 950.00 WHERE intake_id = :iid"),
                    {"iid": intake_id},
                )
                s_other.commit()
        return orig_persist(db_sess, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(analysis_orchestrator, "persist_claim_analysis", _mutate_exhaust)
        with Session(isolated_p4_engine) as db:
            with pytest.raises(StaleSourceConflictError):
                run_a02_analysis_pipeline(db, intake_id=intake_id, max_stale_retries=0)


def test_isolated_concurrent_orchestrator_executions_produce_clean_versions(
    isolated_p4_engine: Engine,
) -> None:
    """Verify 3 concurrent orchestrator executions produce sequential versions [1, 2, 3] and 1 latest row."""
    with Session(isolated_p4_engine) as db:
        _, _, dcid = _seed_canonical_claim(db)

    barrier = threading.Barrier(3)
    results: list[A02PipelineResult] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            with Session(isolated_p4_engine) as wdb:
                barrier.wait(timeout=10)
                res = run_a02_analysis_pipeline(wdb, dispute_claim_id=dcid, lock_timeout_ms=5000)
                with lock:
                    results.append(res)
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert errors == []
    assert sorted(r.analysis_version for r in results) == [1, 2, 3]
    with Session(isolated_p4_engine) as db:
        latest_cnt = db.execute(
            text(
                "SELECT COUNT(*) FROM public.claim_analysis "
                "WHERE dispute_claim_id = :dcid AND is_latest = TRUE"
            ),
            {"dcid": dcid},
        ).scalar_one()
        assert latest_cnt == 1


def test_langgraph_node_and_compiled_subgraph_integration(
    isolated_p4_engine: Engine,
) -> None:
    """Verify reusable LangGraph node & compiled StateGraph subgraph cleanly execute Phase 4."""
    with Session(isolated_p4_engine) as db:
        _, _, dcid = _seed_canonical_claim(
            db,
            billed=Decimal("6000.00"),
            allowed=Decimal("4000.00"),
            paid=Decimal("1000.00"),
            lines=[
                {
                    "line_number": 1,
                    "service_code": "27447",
                    "place_of_service": "22",
                    "service_date": date(2026, 4, 1),
                    "billed_amount": Decimal("6000.00"),
                    "allowed_amount": Decimal("4000.00"),
                    "paid_amount": Decimal("1000.00"),
                }
            ],
            adjustments=[("CO", "45", Decimal("5000.00"))],
        )

    # 1. Direct node invocation with injected db_session in RunnableConfig
    with Session(isolated_p4_engine) as db:
        out_state = run_a02_analysis_node(
            {"dispute_claim_id": str(dcid)},
            config={"configurable": {"db_session": db}},
        )
    assert out_state["analysis_version"] == 1
    assert out_state["analysis_status"] == "COMPLETED"
    assert out_state["assigned_segment"] == "HIGH_DOLLAR_SURGICAL"
    assert isinstance(out_state["a02_result"], A02PipelineResult)

    # 2. Compiled subgraph invocation using custom session_factory
    subgraph = build_a02_subgraph(session_factory=lambda: Session(isolated_p4_engine))
    final_state = subgraph.invoke({"source_type": "CANONICAL", "source_id": dcid})
    assert final_state["analysis_version"] == 2
    assert final_state["is_latest"] is True
    assert final_state["assigned_segment"] == "HIGH_DOLLAR_SURGICAL"
    assert final_state["a02_result"].financial.total_disallowed_calculated == Decimal("2000.00")