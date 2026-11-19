"""Agent A02 persistence, constraints, concurrency, and migration tests.

PostgreSQL cases require suite-specific pre-provisioned disposable databases
approved by the test isolation guard. Tests never use the application database
or create/drop database instances.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import math
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models import (
    ClaimAnalysis,
    ClaimIntake,
    ClaimIntakeLine,
    ClaimLineAnalysis,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimAdjustmentItem,
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyInput
from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaimLine
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationInput,
    SegmentLineInput,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    MissingSourceLineError,
    SourceClaimNotFoundError,
    StaleSourceConflictError,
    _is_idempotent_analysis,
    _map_remittance_fields,
    acquire_locked_canonical_source,
    acquire_locked_staged_source,
    canonicalize_snapshot,
    execute_with_deadlock_retry,
    persist_claim_analysis,
)
from tests.support.postgres_isolation import create_verified_test_engine
from tests.support.a02_db_bootstrap import bootstrap_legacy_app_user
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.anomaly_detector import (
    PaymentAnomalyDetector,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import (
    persist_claim_intake,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.claim_segmenter import segment_claim
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import (
    check_claim_consistency,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence import (
    NormalizedClaim,
    persist_dispute_claim,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_reconciler import (
    reconcile_claim_remittance,
)


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------

def _get_migration_module():
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[3]
        / "backend"
        / "migrations"
        / "versions"
        / "20261110_0001_a02_phase3_persistence.py"
    )
    spec = importlib.util.spec_from_file_location("a02_phase3_mig", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bootstrap_minimal_a01_tables(conn: Connection) -> None:
    """Create minimal A01 parent tables & unique constraints required by A02 in an isolated DB."""
    conn.execute(
        text(
            """
            CREATE TABLE public.organization (
                organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                organization_name VARCHAR NOT NULL,
                organization_type VARCHAR NOT NULL,
                CONSTRAINT uq_organization_id_type UNIQUE (organization_id, organization_type)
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


def _alembic_cfg_for_connection(conn: Connection) -> AlembicConfig:
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.attributes["connection"] = conn
    return cfg


def _seed_isolated_staged_claim(db: Session, *, billed: Decimal = Decimal("500.00")) -> UUID:
    intake = ClaimIntake(
        source_system="TEST_EHR",
        source_claim_id=f"CLM-{uuid4().hex[:8]}",
        claim_type="PROFESSIONAL",
        claim_status="DENIED",
        billed_amount=billed,
        allowed_amount=Decimal("300.00"),
        paid_amount=Decimal("100.00"),
        currency="USD",
        intake_status="RECEIVED",
        raw_source={"claim": "staged"},
    )
    db.add(intake)
    db.flush()
    db.add(
        ClaimIntakeLine(
            intake_id=intake.intake_id,
            line_number=1,
            service_code_system="CPT",
            service_code="99213",
            units=Decimal("1"),
            source_net_amount=billed,
            currency="USD",
        )
    )
    db.commit()
    return intake.intake_id


def _seed_isolated_canonical_claim(
    db: Session,
    *,
    billed: Decimal = Decimal("500.00"),
    allowed: Decimal = Decimal("300.00"),
    paid: Decimal = Decimal("100.00"),
    adj_amount: Decimal = Decimal("400.00"),
) -> tuple[UUID, UUID, UUID, UUID]:
    org_id = uuid4()
    dispute_id = uuid4()
    dispute_claim_id = uuid4()
    line_item_id = uuid4()
    adj_id = uuid4()

    db.execute(
        text(
            "INSERT INTO public.organization (organization_id, organization_name, organization_type) "
            "VALUES (:oid, 'Test Org', 'PROVIDER')"
        ),
        {"oid": org_id},
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_case (dispute_id, organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
            "VALUES (:did, :oid, :ref, 'IDR', 'PROVIDER', 'Test Case', 'PROVIDER')"
        ),
        {"did": dispute_id, "oid": org_id, "ref": f"REF-{uuid4().hex[:8]}"},
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_claim (dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
            "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', :billed, :allowed, :paid, 'USD', 'DEMO')"
        ),
        {
            "dcid": dispute_claim_id,
            "did": dispute_id,
            "cnum": f"CLM-{uuid4().hex[:8]}",
            "billed": billed,
            "allowed": allowed,
            "paid": paid,
        },
    )
    db.execute(
        text(
            "INSERT INTO public.dispute_line_item (line_item_id, dispute_claim_id, dispute_id, line_number, service_code_system, service_code, place_of_service, units, billed_amount, allowed_amount, paid_amount, currency) "
            "VALUES (:lid, :dcid, :did, 1, 'CPT', '99213', '11', 1, :billed, :allowed, :paid, 'USD')"
        ),
        {"lid": line_item_id, "dcid": dispute_claim_id, "did": dispute_id, "billed": billed, "allowed": allowed, "paid": paid},
    )
    db.execute(
        text(
            "INSERT INTO public.claim_adjustment (adjustment_id, dispute_claim_id, dispute_id, group_code, reason_code, adjustment_amount) "
            "VALUES (:aid, :dcid, :did, 'CO', '45', :adj)"
        ),
        {"aid": adj_id, "dcid": dispute_claim_id, "did": dispute_id, "adj": adj_amount},
    )
    db.commit()
    return dispute_id, dispute_claim_id, line_item_id, adj_id


def _run_phase1_and_phase2(
    db: Session,
    *,
    claim_id_str: str,
    billed: Decimal = Decimal("500.00"),
    allowed: Decimal = Decimal("300.00"),
    paid: Decimal = Decimal("100.00"),
    adjustments: list[ClaimAdjustmentItem] | None = None,
):
    fin_in = ClaimFinancialInput(
        claim_id=claim_id_str,
        billed_amount=billed,
        allowed_amount=allowed,
        paid_amount=paid,
        currency="USD",
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=billed,
                allowed_amount=allowed,
                paid_amount=paid,
                currency="USD",
                service_code="99213",
                service_date=date(2026, 1, 15),
                units=Decimal("1"),
            )
        ],
    )
    fin_out = calculate_claim_financials(fin_in)
    cons_out = check_claim_consistency(fin_in)
    rem_out = reconcile_claim_remittance(
        claim_id=claim_id_str,
        billed_amount=fin_out.billed_amount_effective,
        paid_amount=fin_out.paid_amount_effective,
        adjustments=adjustments if adjustments is not None else [],
    )
    seg_out = segment_claim(
        ClaimSegmentationInput(
            claim_id=claim_id_str,
            billed_amount=billed,
            lines=[
                SegmentLineInput(
                    line_number=1,
                    service_code="99213",
                    place_of_service="11",
                    billed_amount=billed,
                )
            ],
        )
    )
    detector = PaymentAnomalyDetector()
    anom_out = detector.detect_anomaly(
        db,
        AnomalyInput(
            claim_id=claim_id_str,
            service_code="99213",
            payer_id="PAYER_TEST",
            place_of_service="11",
            billed_amount=billed,
            allowed_amount=allowed,
            paid_amount=paid,
        ),
    )
    return fin_out, cons_out, rem_out, seg_out, anom_out


@pytest.fixture
def isolated_savepoint_session(isolated_pg_engine: Engine) -> Generator[Session, None, None]:
    """Savepoint session on the explicitly approved disposable test database."""
    conn = isolated_pg_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        session.execute(
            text("INSERT INTO public.organization (organization_id, organization_name, organization_type) VALUES (:id, 'Test provider', 'PROVIDER')"),
            {"id": uuid4()},
        )
        session.execute(
            text("INSERT INTO public.organization (organization_id, organization_name, organization_type) VALUES (:id, 'Test payer', 'PAYER')"),
            {"id": uuid4()},
        )
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()


@pytest.fixture(scope="module")
def isolated_pg_engine() -> Generator[Engine, None, None]:
    """Use a pre-provisioned disposable DB approved by the fail-closed guard."""
    from tests.support.postgres_isolation import test_schema_mode

    mode = test_schema_mode()
    suite = "a02_api" if mode == "existing-rollback" else "a02_persistence"
    iso_engine = create_verified_test_engine(suite)

    try:
        if mode != "existing-rollback":
            with iso_engine.begin() as conn:
                _bootstrap_minimal_a01_tables(conn)
                bootstrap_legacy_app_user(conn)

            with iso_engine.connect() as conn:
                cfg = _alembic_cfg_for_connection(conn)
                alembic_command.upgrade(cfg, "head")
                conn.commit()

        yield iso_engine
    finally:
        iso_engine.dispose()


# ---------------------------------------------------------------------------
# 1. Pure Unit Tests: RFC 8785, Remittance Mapping, Deadlock Retry, Validation
# ---------------------------------------------------------------------------

def test_unchanged_snapshot_and_result_are_idempotent_but_changed_evidence_or_result_is_not():
    intake_id = uuid4()

    def analysis(*, analysis_id, version, snapshot_hash="same-hash", disputed="10.00", details=None):
        return ClaimAnalysis(
            analysis_id=analysis_id,
            intake_id=intake_id,
            dispute_claim_id=None,
            dispute_id=None,
            analysis_version=version,
            is_latest=True,
            analysis_status="COMPLETED",
            source_snapshot={"snapshot_schema_version": "1.0"},
            source_snapshot_canonical="{}",
            source_snapshot_hash=snapshot_hash,
            currency="USD",
            currency_consistent=True,
            total_disputed_amount=Decimal(disputed),
            analysis_details=details or {},
        )

    prior = analysis(
        analysis_id=uuid4(), version=1,
        details={"orchestration": {"deadlock_retries": 1}, "financial_warnings": []},
    )
    retry = analysis(
        analysis_id=uuid4(), version=2,
        details={"orchestration": {"deadlock_retries": 0}, "financial_warnings": []},
    )
    assert _is_idempotent_analysis(prior, retry, []) is True
    prior.payment_ratio_billed = Decimal("0.200000")
    prior.payment_ratio_allowed = Decimal("0.333300")
    retry.payment_ratio_billed = Decimal("0.2000")
    retry.payment_ratio_allowed = Decimal("0.3333")
    assert _is_idempotent_analysis(prior, retry, []) is True
    retry.payment_ratio_allowed = Decimal("0.333301")
    assert _is_idempotent_analysis(prior, retry, []) is False
    assert _is_idempotent_analysis(
        prior, analysis(analysis_id=uuid4(), version=2, disputed="11.00"), []
    ) is False
    assert _is_idempotent_analysis(
        prior, analysis(analysis_id=uuid4(), version=2, snapshot_hash="changed-hash"), []
    ) is False

    line = {
        "intake_line_id": uuid4(), "line_item_id": None, "line_number": 1,
        "currency": "USD", "billed_amount": Decimal("10.00"),
        "allowed_amount": None, "paid_amount": None,
        "disallowed_amount": None, "disputed_amount": None,
        "payment_ratio_billed": None, "payment_ratio_allowed": None,
        "line_details": {"warnings": []},
    }
    prior_with_line = analysis(analysis_id=uuid4(), version=1)
    prior_with_line.lines = [ClaimLineAnalysis(**line)]
    same_line_retry = analysis(analysis_id=uuid4(), version=2)
    assert _is_idempotent_analysis(prior_with_line, same_line_retry, [line]) is True
    changed_line = {**line, "billed_amount": Decimal("11.00")}
    assert _is_idempotent_analysis(prior_with_line, same_line_retry, [changed_line]) is False

    prior_with_line.analysis_details = {"anomaly": {"line_results": [{
        "cohort_reproducibility": {"cohort_selection_timestamp": "2026-01-01T00:00:00Z", "cohort_fingerprint": "same"}
    }]}}
    same_line_retry.analysis_details = {"anomaly": {"line_results": [{
        "cohort_reproducibility": {"cohort_selection_timestamp": "2026-01-02T00:00:00Z", "cohort_fingerprint": "same"}
    }]}}
    assert _is_idempotent_analysis(prior_with_line, same_line_retry, [line]) is True
    same_line_retry.analysis_details["anomaly"]["line_results"][0]["cohort_reproducibility"]["cohort_fingerprint"] = "changed"
    assert _is_idempotent_analysis(prior_with_line, same_line_retry, [line]) is False

def test_canonicalize_snapshot_rfc8785_determinism_and_special_value_rejection() -> None:
    payload_a = {
        "snapshot_schema_version": "1.0",
        "z_key": Decimal("123.45"),
        "a_key": {"nested_b": UUID("11111111-1111-4111-8111-111111111111"), "nested_a": date(2026, 5, 1)},
        "float_int": 10.0,
    }
    payload_b = {
        "float_int": 10,
        "a_key": {"nested_a": "2026-05-01", "nested_b": "11111111-1111-4111-8111-111111111111"},
        "z_key": "123.45",
        "snapshot_schema_version": "1.0",
    }
    _, canon_a, hash_a = canonicalize_snapshot(payload_a)
    _, canon_b, hash_b = canonicalize_snapshot(payload_b)
    assert canon_a == canon_b
    assert hash_a == hash_b
    assert hashlib.sha256(canon_a.encode("utf-8")).hexdigest() == hash_a

    with pytest.raises(ValueError, match="snapshot_schema_version"):
        canonicalize_snapshot({"snapshot_schema_version": "2.0"})

    for bad_num in (float("nan"), float("inf"), float("-inf"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError, match="Non-finite"):
            canonicalize_snapshot({"snapshot_schema_version": "1.0", "val": bad_num})


def test_remittance_mapping_handles_missing_remittance_and_missing_claim_totals() -> None:
    rem_missing = reconcile_claim_remittance("c1", Decimal("500.00"), Decimal("100.00"), [])
    assert rem_missing.status == "MISSING_REMITTANCE"
    status, rec, adj, delta = _map_remittance_fields(rem_missing)
    assert (status, rec, adj, delta) == ("MISSING_REMITTANCE", False, None, None)

    rem_no_totals = reconcile_claim_remittance(
        "c2",
        None,
        None,
        [ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("25.00"))],
    )
    assert rem_no_totals.status == "MISSING_CLAIM_TOTALS"
    status2, rec2, adj2, delta2 = _map_remittance_fields(rem_no_totals)
    assert (status2, rec2, adj2, delta2) == ("MISSING_CLAIM_TOTALS", False, Decimal("25.00"), None)


def test_execute_with_deadlock_retry_retries_40P01_and_40001_and_fails_fast_on_non_transient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _: None)

    attempts = {"count": 0}

    def op_deadlock_then_ok() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise DBAPIError("SELECT 1", {}, SimpleNamespace(pgcode="40P01"))
        return "ok"

    assert execute_with_deadlock_retry(op_deadlock_then_ok, max_retries=3) == "ok"
    assert attempts["count"] == 3

    attempts_ser = {"count": 0}

    def op_ser_exhausted() -> None:
        attempts_ser["count"] += 1
        raise DBAPIError("SELECT 1", {}, SimpleNamespace(pgcode="40001"))

    with pytest.raises(DBAPIError):
        execute_with_deadlock_retry(op_ser_exhausted, max_retries=2)
    assert attempts_ser["count"] == 3

    attempts_chk = {"count": 0}

    def op_check_violation() -> None:
        attempts_chk["count"] += 1
        raise DBAPIError("INSERT ...", {}, SimpleNamespace(pgcode="23514"))

    with pytest.raises(DBAPIError):
        execute_with_deadlock_retry(op_check_violation, max_retries=3)
    assert attempts_chk["count"] == 1


def test_persist_claim_analysis_argument_validation() -> None:
    fake_db = MagicMock(spec=Session)
    with pytest.raises(ValueError, match="Exactly one"):
        persist_claim_analysis(fake_db, analysis_status="FAILED")
    with pytest.raises(ValueError, match="Exactly one"):
        persist_claim_analysis(
            fake_db, intake_id=uuid4(), dispute_claim_id=uuid4(), analysis_status="FAILED"
        )
    with pytest.raises(ValueError, match="COMPLETED analysis requires"):
        persist_claim_analysis(fake_db, intake_id=uuid4(), analysis_status="COMPLETED")


# ---------------------------------------------------------------------------
# 2. Savepoint Integration Tests on Live `healthcare_dispute_db`
# ---------------------------------------------------------------------------

def test_live_db_end_to_end_staged_and_canonical_with_negative_disallowed_and_a01_regression(
    isolated_savepoint_session: Session,
) -> None:
    """
    Exercise real A01 persistence + Phase 1 + Phase 2 -> Phase 3 persistence inside a live
    `healthcare_dispute_db` savepoint transaction (rolled back cleanly in teardown).
    """
    db = isolated_savepoint_session

    # A01 Regression 1: persist_claim_intake works normally under Script B triggers
    intake_norm = NormalizedClaim(
        source_system="A01_REGRESSION",
        source_claim_id=f"CLM-{uuid4().hex[:8]}",
        claim_type="PROFESSIONAL",
        claim_status="DENIED",
        billed_amount=Decimal("200.00"),
        allowed_amount=Decimal("250.00"),
        paid_amount=Decimal("100.00"),
        currency="USD",
        lines=[
            NormalizedClaimLine(
                line_number=1,
                service_code_system="CPT",
                service_code="99213",
                service_description="Office visit",
                service_date=date(2026, 2, 1),
                units=Decimal("1"),
                source_net_amount=Decimal("200.00"),
                currency="USD",
            )
        ],
        raw_source={"test": "a01_regression"},
    )
    intake = persist_claim_intake(db, intake_norm, intake_status="RECEIVED")
    assert intake.intake_id is not None

    # Phase 1 + Phase 2 -> Phase 3 for staged claim (billed=200 < allowed=250 => signed disallowed = -50.00)
    fin, cons, rem, seg, anom = _run_phase1_and_phase2(
        db,
        claim_id_str=str(intake.intake_id),
        billed=Decimal("200.00"),
        allowed=Decimal("250.00"),
        paid=Decimal("100.00"),
    )
    assert fin.total_disallowed_calculated == Decimal("-50.00")

    analysis_staged = persist_claim_analysis(
        db,
        intake_id=intake.intake_id,
        analysis_status="COMPLETED",
        financial=fin,
        consistency=cons,
        remittance=rem,
        segmentation=seg,
        anomaly=anom,
    )
    db.execute(text("SET CONSTRAINTS public.trg_enforce_completed_analysis_line_count IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS public.trg_enforce_completed_analysis_line_count DEFERRED"))

    assert analysis_staged.intake_id == intake.intake_id
    assert analysis_staged.total_disallowed_amount == Decimal("-50.00")
    assert analysis_staged.remittance_status == "MISSING_REMITTANCE"
    assert analysis_staged.remittance_total_adjustments is None
    assert analysis_staged.remittance_unreconciled_delta is None
    assert analysis_staged.is_latest is True
    assert len(analysis_staged.lines) == 1
    assert analysis_staged.lines[0].disallowed_amount == Decimal("-50.00")

    # A01 Regression 2: updating non-key column on referenced claim_intake_line SUCCEEDS cleanly
    db.execute(
        text("UPDATE public.claim_intake_line SET service_code = '99214' WHERE intake_id = :iid"),
        {"iid": intake.intake_id},
    )

    # A01 Regression 3: persist_dispute_claim works normally and Phase 3 persists canonical dispute claim
    row_org = db.execute(
        text(
            "SELECT organization_id, organization_type FROM public.organization "
            "WHERE organization_type = 'PROVIDER' LIMIT 1"
        )
    ).first()
    assert row_org is not None
    dispute_id = uuid4()
    db.execute(
        text(
            "INSERT INTO public.dispute_case (dispute_id, organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
            "VALUES (:did, :oid, :ref, 'IDR', 'PROVIDER', 'Reg Test Case', :otype)"
        ),
        {
            "did": dispute_id,
            "oid": row_org.organization_id,
            "ref": f"A01REG-{uuid4().hex[:8]}",
            "otype": row_org.organization_type,
        },
    )
    dispute_claim_id = persist_dispute_claim(
        db,
        dispute_id,
        NormalizedClaim(
            source_system="A01_CANON",
            source_claim_id=f"CAN-{uuid4().hex[:8]}",
            claim_type="PROFESSIONAL",
            claim_status="DENIED",
            billed_amount=Decimal("500.00"),
            allowed_amount=Decimal("300.00"),
            paid_amount=Decimal("100.00"),
            currency="USD",
            lines=[
                NormalizedClaimLine(
                    line_number=1,
                    service_code_system="CPT",
                    service_code="99213",
                    service_description="Office visit",
                    service_date=date(2026, 2, 1),
                    units=Decimal("1"),
                    source_net_amount=Decimal("500.00"),
                    currency="USD",
                )
            ],
            raw_source={"test": "canon"},
        ),
        references=SimpleNamespace(
            patient_id=None,
            provider_organization_id=row_org.organization_id,
            payer_organization_id=None,
        ),
    )
    adj_item = ClaimAdjustmentItem(
        group_code="CO", reason_code="45", adjustment_amount=Decimal("400.00")
    )
    db.execute(
        text(
            "INSERT INTO public.claim_adjustment (adjustment_id, dispute_claim_id, dispute_id, group_code, reason_code, adjustment_amount) "
            "VALUES (:aid, :dcid, :did, 'CO', '45', 400.00)"
        ),
        {"aid": uuid4(), "dcid": dispute_claim_id, "did": dispute_id},
    )
    fin_c, cons_c, rem_c, seg_c, anom_c = _run_phase1_and_phase2(
        db,
        claim_id_str=str(dispute_claim_id),
        billed=Decimal("500.00"),
        allowed=Decimal("300.00"),
        paid=Decimal("100.00"),
        adjustments=[adj_item],
    )
    analysis_canon = persist_claim_analysis(
        db,
        dispute_claim_id=dispute_claim_id,
        analysis_status="COMPLETED",
        financial=fin_c,
        consistency=cons_c,
        remittance=rem_c,
        segmentation=seg_c,
        anomaly=anom_c,
    )
    assert analysis_canon.dispute_claim_id == dispute_claim_id
    assert analysis_canon.dispute_id == dispute_id
    assert analysis_canon.remittance_status == "BALANCED"
    assert analysis_canon.is_remittance_reconciled is True


def test_live_db_atomicity_cross_claim_line_and_stale_snapshot_rejections(
    isolated_savepoint_session: Session,
) -> None:
    """Verify MissingSourceLineError atomicity, cross-claim line rejection, and StaleSourceConflictError."""
    db = isolated_savepoint_session
    intake_a = ClaimIntake(
        source_system="TEST",
        source_claim_id=f"A-{uuid4().hex[:8]}",
        billed_amount=Decimal("100.00"),
        allowed_amount=Decimal("80.00"),
        paid_amount=Decimal("50.00"),
        currency="USD",
        intake_status="RECEIVED",
        raw_source={},
    )
    intake_b = ClaimIntake(
        source_system="TEST",
        source_claim_id=f"B-{uuid4().hex[:8]}",
        billed_amount=Decimal("100.00"),
        allowed_amount=Decimal("80.00"),
        paid_amount=Decimal("50.00"),
        currency="USD",
        intake_status="RECEIVED",
        raw_source={},
    )
    db.add_all([intake_a, intake_b])
    db.flush()
    line_a = ClaimIntakeLine(
        intake_id=intake_a.intake_id, line_number=1, units=Decimal("1"), source_net_amount=Decimal("100.00"), currency="USD"
    )
    line_b = ClaimIntakeLine(
        intake_id=intake_b.intake_id, line_number=1, units=Decimal("1"), source_net_amount=Decimal("100.00"), currency="USD"
    )
    db.add_all([line_a, line_b])
    db.commit()

    fin, cons, rem, seg, anom = _run_phase1_and_phase2(
        db, claim_id_str=str(intake_a.intake_id), billed=Decimal("100.00"), allowed=Decimal("80.00"), paid=Decimal("50.00")
    )

    # Stale snapshot hash detection
    with pytest.raises(StaleSourceConflictError):
        persist_claim_analysis(
            db,
            intake_id=intake_a.intake_id,
            analysis_status="COMPLETED",
            financial=fin,
            consistency=cons,
            remittance=rem,
            segmentation=seg,
            anomaly=anom,
            expected_snapshot_hash="0" * 64,
        )

    # Missing source line atomicity: line_number=99 does not exist -> parent must roll back completely
    fin_bad_line = fin.model_copy(
        update={"lines": [fin.lines[0].model_copy(update={"line_number": 99})]}
    )
    with pytest.raises(MissingSourceLineError):
        persist_claim_analysis(
            db,
            intake_id=intake_a.intake_id,
            analysis_status="COMPLETED",
            financial=fin_bad_line,
            consistency=cons,
            remittance=rem,
            segmentation=seg,
            anomaly=anom,
        )
    count_after_fail = db.execute(
        text("SELECT COUNT(*) FROM public.claim_analysis WHERE intake_id = :iid"),
        {"iid": intake_a.intake_id},
    ).scalar_one()
    assert count_after_fail == 0

    # Direct DB cross-claim line rejection via trigger fn_validate_claim_line_analysis_parent
    good = persist_claim_analysis(
        db,
        intake_id=intake_a.intake_id,
        analysis_status="COMPLETED",
        financial=fin,
        consistency=cons,
        remittance=rem,
        segmentation=seg,
        anomaly=anom,
    )
    sp = db.begin_nested()
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text(
                "INSERT INTO public.claim_line_analysis (analysis_id, intake_line_id, line_number, currency, billed_amount) "
                "VALUES (:aid, :lid_b, 2, 'USD', 100.00)"
            ),
            {"aid": good.analysis_id, "lid_b": line_b.intake_line_id},
        )
    assert exc_info.value.orig.pgcode == "23514"
    sp.rollback()


def test_live_db_snapshot_trigger_nan_checks_and_3vl_remittance_loopholes(
    isolated_savepoint_session: Session,
) -> None:
    """Verify PostgreSQL snapshot validation trigger, NaN CHECKs, and 3VL remittance constraints."""
    db = isolated_savepoint_session
    intake = ClaimIntake(
        source_system="CHK",
        source_claim_id=f"CHK-{uuid4().hex[:8]}",
        billed_amount=Decimal("100.00"),
        currency="USD",
        intake_status="RECEIVED",
        raw_source={},
    )
    db.add(intake)
    db.commit()

    valid_payload = {"snapshot_schema_version": "1.0", "source_type": "STAGED_INTAKE", "claim": {"id": str(intake.intake_id)}}
    _, canon_text, valid_hash = canonicalize_snapshot(valid_payload)

    # 1. Tampered hash rejected by fn_validate_claim_analysis_snapshot
    sp = db.begin_nested()
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text(
                "INSERT INTO public.claim_analysis (intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :bad_hash)"
            ),
            {"iid": intake.intake_id, "snap": canon_text, "canon": canon_text, "bad_hash": "a" * 64},
        )
    assert exc_info.value.orig.pgcode == "23514"
    sp.rollback()

    # 2. Tampered semantic JSONB (same canonical/hash, different JSONB) rejected
    sp = db.begin_nested()
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text(
                "INSERT INTO public.claim_analysis (intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :h)"
            ),
            {
                "iid": intake.intake_id,
                "snap": '{"snapshot_schema_version":"1.0","tampered":true}',
                "canon": canon_text,
                "h": valid_hash,
            },
        )
    assert exc_info.value.orig.pgcode == "23514"
    sp.rollback()

    # 3. 3VL NULL remittance_status loophole (NULL status + non-NULL delta/adjustments must fail CHECK)
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO public.claim_analysis "
                "(intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash, "
                "remittance_status, remittance_unreconciled_delta) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :h, NULL, 12.50)"
            ),
            {"iid": intake.intake_id, "snap": canon_text, "canon": canon_text, "h": valid_hash},
        )
    sp.rollback()

    # 4. UNRECONCILED_GAP with NaN delta rejected (chk_claim_analysis_remittance_integrity)
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO public.claim_analysis "
                "(intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash, "
                "remittance_status, is_remittance_reconciled, remittance_total_adjustments, remittance_unreconciled_delta) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :h, 'UNRECONCILED_GAP', FALSE, 0.00, 'NaN'::numeric)"
            ),
            {"iid": intake.intake_id, "snap": canon_text, "canon": canon_text, "h": valid_hash},
        )
    sp.rollback()

    # 5. total_disallowed_amount = NaN rejected (chk_claim_analysis_disallowed_finite)
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO public.claim_analysis "
                "(intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash, total_disallowed_amount) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :h, 'NaN'::numeric)"
            ),
            {"iid": intake.intake_id, "snap": canon_text, "canon": canon_text, "h": valid_hash},
        )
    sp.rollback()

    # 6. Float NaN score rejected (chk_claim_analysis_score_bounds)
    sp = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO public.claim_analysis "
                "(intake_id, analysis_status, source_snapshot, source_snapshot_canonical, source_snapshot_hash, anomaly_score) "
                "VALUES (:iid, 'FAILED', CAST(:snap AS jsonb), :canon, :h, 'NaN'::float8)"
            ),
            {"iid": intake.intake_id, "snap": canon_text, "canon": canon_text, "h": valid_hash},
        )
    sp.rollback()


# ---------------------------------------------------------------------------
# 3. True COMMIT, Immutability, Deletion Protection & Concurrency (Isolated DB)
# ---------------------------------------------------------------------------

def test_isolated_db_deferred_line_count_versioning_immutability_and_source_protection(
    isolated_pg_engine: Engine,
) -> None:
    """Test real COMMIT behavior of triggers, versioning, immutability, deletion, TRUNCATE, and Script B."""
    with Session(isolated_pg_engine) as db:
        intake_id = _seed_isolated_staged_claim(db)
        dispute_id, dispute_claim_id, line_item_id, _ = _seed_isolated_canonical_claim(db)

        # 1. COMMIT COMPLETED analysis with 0 child lines MUST fail via DEFERRABLE INITIALLY DEFERRED trigger
        fin, cons, rem, seg, anom = _run_phase1_and_phase2(db, claim_id_str=str(intake_id))
        fin_empty = fin.model_copy(update={"lines": []})
        with pytest.raises(DBAPIError) as exc_info:
            persist_claim_analysis(
                db,
                intake_id=intake_id,
                analysis_status="COMPLETED",
                financial=fin_empty,
                consistency=cons,
                remittance=rem,
                segmentation=seg,
                anomaly=anom,
            )
        assert exc_info.value.orig.pgcode == "23514"

        # 2. COMMIT FAILED analysis with 0 child lines SUCCEEDS (v1), and DELETE is BLOCKED!
        failed_v1 = persist_claim_analysis(db, intake_id=intake_id, analysis_status="FAILED")
        assert failed_v1.analysis_version == 1
        assert failed_v1.is_latest is True

        with pytest.raises(DBAPIError) as exc_del_failed:
            db.execute(
                text("DELETE FROM public.claim_analysis WHERE analysis_id = :aid"),
                {"aid": failed_v1.analysis_id},
            )
            db.commit()
        assert exc_del_failed.value.orig.pgcode == "55000"
        db.rollback()

        # 3. COMPLETED v2 transitions FAILED v1 is_latest TRUE -> FALSE atomically
        completed_v2 = persist_claim_analysis(
            db,
            intake_id=intake_id,
            analysis_status="COMPLETED",
            financial=fin,
            consistency=cons,
            remittance=rem,
            segmentation=seg,
            anomaly=anom,
        )
        assert completed_v2.analysis_version == 2
        assert completed_v2.is_latest is True
        v1_latest = db.execute(
            text("SELECT is_latest FROM public.claim_analysis WHERE analysis_id = :aid"),
            {"aid": failed_v1.analysis_id},
        ).scalar_one()
        assert v1_latest is False

        # 4. Historical immutability: revert is_latest FALSE -> TRUE or mutate payload or duplicate version rejected
        with pytest.raises(DBAPIError) as exc_rev:
            db.execute(
                text("UPDATE public.claim_analysis SET is_latest = TRUE WHERE analysis_id = :aid"),
                {"aid": failed_v1.analysis_id},
            )
            db.commit()
        assert exc_rev.value.orig.pgcode == "55000"
        db.rollback()

        with pytest.raises(DBAPIError) as exc_mut:
            db.execute(
                text("UPDATE public.claim_analysis SET currency = 'EUR' WHERE analysis_id = :aid"),
                {"aid": completed_v2.analysis_id},
            )
            db.commit()
        assert exc_mut.value.orig.pgcode == "55000"
        db.rollback()

        with pytest.raises(DBAPIError) as exc_del_comp:
            db.execute(
                text("DELETE FROM public.claim_analysis WHERE analysis_id = :aid"),
                {"aid": completed_v2.analysis_id},
            )
            db.commit()
        assert exc_del_comp.value.orig.pgcode == "55000"
        db.rollback()

        with pytest.raises(DBAPIError) as exc_child_upd:
            db.execute(
                text("UPDATE public.claim_line_analysis SET currency = 'EUR' WHERE analysis_id = :aid"),
                {"aid": completed_v2.analysis_id},
            )
            db.commit()
        assert exc_child_upd.value.orig.pgcode == "55000"
        db.rollback()

        with pytest.raises(DBAPIError) as exc_trunc_line:
            db.execute(text("TRUNCATE TABLE public.claim_line_analysis"))
            db.commit()
        assert exc_trunc_line.value.orig.pgcode in {"0A000", "55000"}
        db.rollback()

        with pytest.raises(DBAPIError) as exc_trunc_both:
            db.execute(text("TRUNCATE TABLE public.claim_analysis, public.claim_line_analysis"))
            db.commit()
        assert exc_trunc_both.value.orig.pgcode in {"0A000", "55000"}
        db.rollback()
        assert db.execute(text("SELECT COUNT(*) FROM public.claim_analysis")).scalar_one() > 0
        assert db.execute(text("SELECT COUNT(*) FROM public.claim_line_analysis")).scalar_one() > 0

        # Duplicate (intake_id, analysis_version=1) rejected by uq_claim_analysis_version_intake (23505)
        with pytest.raises(IntegrityError) as exc_dup_ver:
            db.execute(
                text(
                    "INSERT INTO public.claim_analysis "
                    "(intake_id, analysis_version, is_latest, analysis_status, "
                    "source_snapshot, source_snapshot_canonical, source_snapshot_hash) "
                    "SELECT intake_id, 1, FALSE, 'FAILED', "
                    "source_snapshot, source_snapshot_canonical, source_snapshot_hash "
                    "FROM public.claim_analysis WHERE analysis_id = :aid"
                ),
                {"aid": failed_v1.analysis_id},
            )
            db.commit()
        assert exc_dup_ver.value.orig.pgcode == "23505"
        db.rollback()

        # 5. Canonical persistence + Script B reassignment block + non-key update OK
        adj_item = ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("400.00"))
        fin_c, cons_c, rem_c, seg_c, anom_c = _run_phase1_and_phase2(
            db, claim_id_str=str(dispute_claim_id), adjustments=[adj_item]
        )
        canon_v1 = persist_claim_analysis(
            db,
            dispute_claim_id=dispute_claim_id,
            analysis_status="COMPLETED",
            financial=fin_c,
            consistency=cons_c,
            remittance=rem_c,
            segmentation=seg_c,
            anomaly=anom_c,
        )
        assert canon_v1.analysis_version == 1

        # Script B blocks PK/FK reassignment on referenced source line
        other_claim_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim (dispute_claim_id, dispute_id, claim_number) "
                "VALUES (:dcid, :did, :cnum)"
            ),
            {"dcid": other_claim_id, "did": dispute_id, "cnum": f"OTHER-{uuid4().hex[:6]}"},
        )
        db.commit()
        with pytest.raises(DBAPIError) as exc_reass:
            db.execute(
                text("UPDATE public.dispute_line_item SET dispute_claim_id = :other WHERE line_item_id = :lid"),
                {"other": other_claim_id, "lid": line_item_id},
            )
            db.commit()
        assert exc_reass.value.orig.pgcode == "55000"
        db.rollback()

        # Non-key update succeeds
        db.execute(
            text("UPDATE public.dispute_line_item SET service_code = '99214' WHERE line_item_id = :lid"),
            {"lid": line_item_id},
        )
        db.commit()


def test_isolated_db_persists_signed_active_payment_amounts(
    isolated_pg_engine: Engine,
) -> None:
    """Signed remittance-paid values and ratios persist only in the isolated PG schema."""
    with Session(isolated_pg_engine) as db:
        intake_id = _seed_isolated_staged_claim(db)
        financial, consistency, remittance, segmentation, anomaly = _run_phase1_and_phase2(
            db,
            claim_id_str=str(intake_id),
            paid=Decimal("-10.00"),
        )

        assert financial.paid_amount_effective == Decimal("-10.00")
        assert financial.payment_ratio_billed == Decimal("-0.0200")
        persisted = persist_claim_analysis(
            db,
            intake_id=intake_id,
            analysis_status="COMPLETED",
            financial=financial,
            consistency=consistency,
            remittance=remittance,
            segmentation=segmentation,
            anomaly=anomaly,
        )

        row = db.execute(
            text(
                "SELECT header_paid_amount, effective_paid_amount, payment_ratio_billed "
                "FROM public.claim_analysis WHERE analysis_id = :analysis_id"
            ),
            {"analysis_id": persisted.analysis_id},
        ).one()
        line_paid = db.execute(
            text(
                "SELECT paid_amount, payment_ratio_billed FROM public.claim_line_analysis "
                "WHERE analysis_id = :analysis_id AND line_number = 1"
            ),
            {"analysis_id": persisted.analysis_id},
        ).one()

        assert row.header_paid_amount == Decimal("-10.00")
        assert row.effective_paid_amount == Decimal("-10.00")
        assert row.payment_ratio_billed == Decimal("-0.020000")
        assert line_paid.paid_amount == Decimal("-10.00")
        assert line_paid.payment_ratio_billed == Decimal("-0.020000")


def test_isolated_db_two_session_locking_and_deadlock_retry(
    isolated_pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verify real two-session lock guarantees:
    1. Session A holding `acquire_locked_staged_source()` (`FOR SHARE` on line) blocks Session B source-line reassignment (`55P03`).
    2. Session A holding `acquire_locked_canonical_source()` (`FOR NO KEY UPDATE` on adjustment) blocks Session B `UPDATE` (`55P03`).
    3. Concurrent identical `persist_claim_analysis` calls reuse one immutable version under READ COMMITTED.
    4. Real PostgreSQL 40P01 deadlock between two concurrent sessions is retried cleanly by `execute_with_deadlock_retry`.
    """
    monkeypatch.setattr(time, "sleep", lambda _: None)

    with Session(isolated_pg_engine) as seed_db:
        intake_id = _seed_isolated_staged_claim(seed_db)
        other_intake_id = _seed_isolated_staged_claim(seed_db)
        _, dispute_claim_id, _, adj_id = _seed_isolated_canonical_claim(seed_db)

    # 1. FOR SHARE blocks concurrent UPDATE on claim_intake_line; FOR NO KEY UPDATE blocks adjustment UPDATE
    with Session(isolated_pg_engine) as s_a, Session(isolated_pg_engine) as s_b:
        acquire_locked_staged_source(s_a, intake_id)
        s_b.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(DBAPIError) as exc_lock:
            s_b.execute(
                text("UPDATE public.claim_intake_line SET intake_id = :other WHERE intake_id = :iid"),
                {"other": other_intake_id, "iid": intake_id},
            )
        assert exc_lock.value.orig.pgcode == "55P03"
        s_b.rollback()
        s_a.rollback()

    with Session(isolated_pg_engine) as s_a, Session(isolated_pg_engine) as s_b:
        acquire_locked_canonical_source(s_a, dispute_claim_id)
        s_b.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(DBAPIError) as exc_adj_lock:
            s_b.execute(
                text("UPDATE public.claim_adjustment SET adjustment_amount = 10.00 WHERE adjustment_id = :aid"),
                {"aid": adj_id},
            )
        assert exc_adj_lock.value.orig.pgcode == "55P03"
        s_b.rollback()
        s_a.rollback()

    # 2. READ COMMITTED serialization via Level 1 advisory lock: identical writes reuse v1
    with Session(isolated_pg_engine) as db:
        fin, cons, rem, seg, anom = _run_phase1_and_phase2(db, claim_id_str=str(intake_id))

    errors: list[BaseException] = []
    versions: list[int] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        try:
            with Session(isolated_pg_engine) as wdb:
                barrier.wait(timeout=5)
                row = persist_claim_analysis(
                    wdb,
                    intake_id=intake_id,
                    analysis_status="COMPLETED",
                    financial=fin,
                    consistency=cons,
                    remittance=rem,
                    segmentation=seg,
                    anomaly=anom,
                    lock_timeout_ms=5000,
                )
                versions.append(row.analysis_version)
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert errors == []
    assert sorted(versions) == [1, 1]
    with Session(isolated_pg_engine) as db:
        analysis_rows = db.execute(
            text(
                "SELECT analysis_version, is_latest FROM public.claim_analysis "
                "WHERE intake_id = :iid ORDER BY analysis_version"
            ),
            {"iid": intake_id},
        ).all()
    assert analysis_rows == [(1, True)]

    # 3. True PostgreSQL two-session deadlock (40P01) handled by execute_with_deadlock_retry
    with Session(isolated_pg_engine) as db:
        row_1 = _seed_isolated_staged_claim(db)
        row_2 = _seed_isolated_staged_claim(db)

    lock_r1 = threading.Event()
    lock_r2 = threading.Event()
    dl_attempts = {"b": 0}
    dl_errors: list[BaseException] = []

    def _thread_a() -> None:
        with Session(isolated_pg_engine) as s1:
            s1.execute(text("SELECT 1 FROM public.claim_intake WHERE intake_id = :id FOR UPDATE"), {"id": row_1})
            lock_r1.set()
            assert lock_r2.wait(timeout=5)
            try:
                s1.execute(text("SELECT 1 FROM public.claim_intake WHERE intake_id = :id FOR UPDATE"), {"id": row_2})
                s1.commit()
            except DBAPIError:
                s1.rollback()

    def _thread_b() -> None:
        def _op() -> str:
            dl_attempts["b"] += 1
            with Session(isolated_pg_engine) as s2:
                try:
                    s2.execute(text("SELECT 1 FROM public.claim_intake WHERE intake_id = :id FOR UPDATE"), {"id": row_2})
                    if dl_attempts["b"] == 1:
                        lock_r2.set()
                        assert lock_r1.wait(timeout=5)
                    s2.execute(text("SELECT 1 FROM public.claim_intake WHERE intake_id = :id FOR UPDATE"), {"id": row_1})
                    s2.commit()
                    return "recovered"
                except Exception:
                    s2.rollback()
                    raise

        try:
            res = execute_with_deadlock_retry(_op, max_retries=3)
            assert res == "recovered"
        except BaseException as exc:
            dl_errors.append(exc)

    ta = threading.Thread(target=_thread_a)
    tb = threading.Thread(target=_thread_b)
    ta.start()
    tb.start()
    ta.join(timeout=15)
    tb.join(timeout=15)
    assert dl_errors == []
    assert dl_attempts["b"] >= 1


# ---------------------------------------------------------------------------
# 4. Migration Lifecycle, Ledger OID/XMIN Collision & Script C2 Tests
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def migration_pg_engine() -> Generator[Engine, None, None]:
    from tests.support.postgres_isolation import test_schema_mode

    if test_schema_mode() == "existing-rollback":
        pytest.skip("Migration lifecycle test not applicable in existing-rollback mode")
    engine = create_verified_test_engine("a02_migration_lifecycle")
    try:
        yield engine
    finally:
        engine.dispose()


def test_migration_upgrade_downgrade_ledger_provenance_and_script_c2(
    migration_pg_engine: Engine,
) -> None:
    """
    Verify on a dedicated scratch DB:
    - Script C2 (Topology B) grants & ledger provenance rollback
    - Reversible revisions through 0004 downgrade/re-upgrade while preserving A01 baseline tables
    - A01 approval history refuses downgrade without changing revision or data
    - Pre-existing ledger aborts upgrade (55000 fail-closed)
    - Substituted ledger with mismatched oid/xmin/comment aborts downgrade (55000 fail-closed)
    """
    from tests.support.postgres_isolation import test_schema_mode
    if test_schema_mode() == "existing-rollback":
        pytest.skip("Migration DDL test is prohibited in existing-rollback mode")
    mig = _get_migration_module()
    mig_engine = migration_pg_engine
    try:
        with mig_engine.begin() as conn:
            _bootstrap_minimal_a01_tables(conn)
            bootstrap_legacy_app_user(conn)

        # 1. Pre-existing a02_script00_state_ledger must fail-closed on upgrade
        with mig_engine.begin() as conn:
            conn.execute(text("CREATE TABLE public.a02_script00_state_ledger (id INT PRIMARY KEY)"))
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            with pytest.raises(DBAPIError) as exc_pre:
                alembic_command.upgrade(cfg, "head")
            assert exc_pre.value.orig.pgcode == "55000"
            conn.rollback()
        with mig_engine.begin() as conn:
            conn.execute(text("DROP TABLE public.a02_script00_state_ledger"))

        # 2. Upgrade through the last fully reversible revision before forward-only history migrations.
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.upgrade(cfg, "20261112_0004")
            conn.commit()

        with mig_engine.begin() as conn:
            conn.execute(text(mig.get_script_c2_sql()))
            c2_rows = conn.execute(
                text(
                    "SELECT COUNT(*) FROM information_schema.column_privileges "
                    "WHERE table_schema = 'public' AND grantee = 'role_preidr_engine' "
                    "AND table_name = 'claim_adjustment' AND privilege_type = 'UPDATE'"
                )
            ).scalar_one()
            assert c2_rows == 1

        # Check one reversible downgrade and re-upgrade before the forward-only history revisions.
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.downgrade(cfg, "20261111_0003")
            conn.commit()
        with mig_engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261111_0003"
            assert conn.execute(text("SELECT pg_catalog.to_regclass('public.claim_analysis')")).scalar_one() is not None
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.upgrade(cfg, "20261112_0004")
            conn.commit()

        # Exercise clean reversible downgrade of A02 revisions (A01 tables remain).
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.downgrade(cfg, "base")
            conn.commit()
        with mig_engine.connect() as conn:
            for tbl in ("claim_analysis", "claim_line_analysis", "a02_script00_state_ledger", "a02_c2_privilege_ledger"):
                assert (
                    conn.execute(text("SELECT pg_catalog.to_regclass(:t)"), {"t": f"public.{tbl}"}).scalar_one()
                    is None
                )
            # Pre-existing cluster roles preserved cleanly
            roles = {
                r[0]
                for r in conn.execute(
                    text("SELECT rolname FROM pg_roles WHERE rolname IN ('preidr_admin', 'role_preidr_engine', 'role_analyst', 'role_app_readonly')")
                ).fetchall()
            }
            assert roles == {"preidr_admin", "role_preidr_engine", "role_analyst", "role_app_readonly"}
            # A01 tables intact
            assert (
                conn.execute(text("SELECT pg_catalog.to_regclass('public.claim_intake')")).scalar_one()
                is not None
            )

        # 3. A substituted A02 ledger blocks downgrade fail-closed (55000).
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.upgrade(cfg, "20261112_0004")
            conn.commit()

        with mig_engine.begin() as conn:
            conn.execute(text("DROP TABLE public.a02_script00_state_ledger"))
            conn.execute(
                text(
                    """
                    CREATE TABLE public.a02_script00_state_ledger (
                        object_type TEXT NOT NULL,
                        object_name TEXT NOT NULL,
                        privilege_type TEXT NOT NULL,
                        grantee TEXT NOT NULL,
                        grantor TEXT NOT NULL,
                        ledger_oid OID NOT NULL,
                        ledger_class_xmin TEXT NOT NULL,
                        alembic_revision TEXT NOT NULL,
                        PRIMARY KEY (object_type, object_name, privilege_type, grantee)
                    );
                    """
                )
            )
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            with pytest.raises(DBAPIError) as exc_tamper:
                alembic_command.downgrade(cfg, "base")
            assert exc_tamper.value.orig.pgcode == "55000"
            conn.rollback()

        # Remove only the tampered object in this disposable test database, then
        # upgrade fully and verify the append-only migration refuses downgrade.
        with mig_engine.begin() as conn:
            conn.execute(text("DROP TABLE public.a02_script00_state_ledger"))
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            alembic_command.upgrade(cfg, "head")
            conn.commit()
        with mig_engine.connect() as conn:
            cfg = _alembic_cfg_for_connection(conn)
            with pytest.raises(RuntimeError, match="Refusing to remove approval decisions"):
                alembic_command.downgrade(cfg, "base")
            conn.rollback()
        with mig_engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261118_0017"
            assert conn.execute(text("SELECT pg_catalog.to_regclass('public.claim_approval_decision')")).scalar_one() is None
    finally:
        # The externally provisioned database is disposable; test code never drops it.
        pass
