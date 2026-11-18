from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis import (
    analysis_persistence as persistence,
)
from backend.app.modules.provider_preidr.api import a02_claim_analysis as api
from backend.app.modules.provider_preidr.agents.a02_claim_analysis import (
    analysis_orchestrator,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimConsistencyResult,
    ClaimFinancialAnalysis,
    LineAggregateSummary,
    RemittanceReconciliationResult,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyDetectionResult
from backend.app.modules.provider_preidr.schemas.segmentation import ClaimSegmentationResult
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditContext,
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
)


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalar_one(self):
        return self.value


class _PersistSession:
    def __init__(self, *, fail_audit=False):
        self.events = []
        self.results = iter([_Result(None), _Result(None), _Result(0)])
        self.fail_audit = fail_audit

    def execute(self, _statement):
        self.events.append("execute")
        return next(self.results)

    def add(self, value):
        self.events.append(("add", value))

    def flush(self):
        self.events.append("flush")

    def commit(self):
        self.events.append("commit")

    def rollback(self):
        self.events.append("rollback")

    def refresh(self, _value):
        self.events.append("refresh")


def _context(resource_type, resource_id):
    return BusinessAuditContext(
        user_id=uuid4(),
        organization_id=uuid4(),
        resource_type=resource_type,
        resource_id=resource_id,
        request_id="audit-test-1",
    )


@pytest.mark.parametrize(
    "source_type,resource_type,source_kwarg",
    [
        ("STAGED", BusinessAuditResourceType.STAGED_CLAIM, "intake_id"),
        ("CANONICAL", BusinessAuditResourceType.DISPUTE_CLAIM, "dispute_claim_id"),
    ],
)
@pytest.mark.parametrize(
    "analysis_status,expected_outcome",
    [
        ("COMPLETED", BusinessAuditOutcome.SUCCESS),
        ("FAILED", BusinessAuditOutcome.FAILURE),
    ],
)
def test_persisted_analysis_and_matching_audit_share_one_transaction(
    monkeypatch, source_type, resource_type, source_kwarg,
    analysis_status, expected_outcome,
):
    claim_id = uuid4()
    context = _context(resource_type, claim_id)
    db = _PersistSession()
    locked = persistence.LockedClaimSource(
        target_type=source_type,
        claim_id=claim_id,
        dispute_id=None,
        line_id_by_number={},
        snapshot={"source": "test"},
        canonical_text='{"source":"test"}',
        snapshot_hash="a" * 64,
    )
    monkeypatch.setattr(persistence, "acquire_locked_staged_source", lambda *_: locked)
    monkeypatch.setattr(persistence, "acquire_locked_canonical_source", lambda *_: locked)
    monkeypatch.setattr(persistence, "_build_analysis_details", lambda *_args: {})

    completed_args = {}
    if analysis_status == "COMPLETED":
        completed_args = {
            "financial": SimpleNamespace(
                currency="USD",
                total_billed_header=None,
                total_allowed_header=None,
                total_paid_header=None,
                total_billed_lines=None,
                total_allowed_lines=None,
                total_paid_lines=None,
                billed_amount_effective=None,
                billed_amount_source="UNAVAILABLE",
                allowed_amount_effective=None,
                allowed_amount_source="UNAVAILABLE",
                paid_amount_effective=None,
                paid_amount_source="UNAVAILABLE",
                total_disallowed_calculated=None,
                total_disputed_calculated=None,
                payment_ratio_billed=None,
                payment_ratio_allowed=None,
                data_completeness="INCOMPLETE",
                lines=[],
            ),
            "consistency": SimpleNamespace(
                currency_consistent=True, status="DATA_INCOMPLETE"
            ),
            "remittance": SimpleNamespace(
                status="MISSING_REMITTANCE",
                is_reconciled=False,
                total_adjustments=None,
                unreconciled_delta=None,
            ),
            "segmentation": SimpleNamespace(
                assigned_segment="UNKNOWN", confidence=0.0, model_version="test"
            ),
            "anomaly": SimpleNamespace(
                is_anomaly=False,
                evaluation_status="NOT_EVALUATED",
                anomaly_score=None,
                severity="INSUFFICIENT_DATA",
                detection_method="RULE_BASED",
                cohort_key="test",
                cohort_size=0,
                model_version="test",
            ),
        }

    def record(db_arg, **kwargs):
        assert db_arg is db
        db.events.append(("audit", kwargs))
        if db.fail_audit:
            raise RuntimeError("flush failed")

    monkeypatch.setattr(persistence, "record_business_audit_event", record)

    analysis = persistence.persist_claim_analysis(
        db,
        **{source_kwarg: claim_id},
        analysis_status=analysis_status,
        **completed_args,
        business_audit_context=context,
    )

    assert analysis.analysis_status == analysis_status
    audit_index = next(i for i, event in enumerate(db.events) if isinstance(event, tuple) and event[0] == "audit")
    commit_index = db.events.index("commit")
    assert audit_index < commit_index
    audit = db.events[audit_index][1]
    assert audit["event_type"] == BusinessAuditEventType.A02_ANALYSIS_EXECUTED
    assert audit["resource_type"] == resource_type
    assert audit["resource_id"] == claim_id
    assert audit["outcome"] == expected_outcome
    assert ("failure_code" in audit["metadata"]) is (analysis_status == "FAILED")
    if analysis_status == "FAILED":
        assert audit["metadata"]["failure_code"] == "ANALYSIS_PERSISTED_FAILED"
    assert context.audit_committed is True


def test_persisted_failed_analysis_rolls_back_if_atomic_audit_write_fails(monkeypatch):
    claim_id = uuid4()
    context = _context(BusinessAuditResourceType.STAGED_CLAIM, claim_id)
    db = _PersistSession(fail_audit=True)
    locked = persistence.LockedClaimSource(
        target_type="STAGED",
        claim_id=claim_id,
        dispute_id=None,
        line_id_by_number={},
        snapshot={"source": "test"},
        canonical_text='{"source":"test"}',
        snapshot_hash="b" * 64,
    )
    monkeypatch.setattr(persistence, "acquire_locked_staged_source", lambda *_: locked)
    monkeypatch.setattr(persistence, "record_business_audit_event", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("audit flush failed")))

    with pytest.raises(RuntimeError, match="audit flush failed"):
        persistence.persist_claim_analysis(
            db,
            intake_id=claim_id,
            analysis_status="FAILED",
            business_audit_context=context,
        )

    assert "commit" not in db.events
    assert db.events[-1] == "rollback"
    assert context.audit_committed is False


def test_idempotent_failed_analysis_records_only_matching_failure(monkeypatch):
    claim_id = uuid4()
    context = _context(BusinessAuditResourceType.STAGED_CLAIM, claim_id)
    previous = SimpleNamespace(
        analysis_id=uuid4(),
        analysis_version=1,
        analysis_status="FAILED",
        source_snapshot_hash="c" * 64,
    )
    db = _PersistSession()
    db.results = iter([_Result(None), _Result(previous), _Result(1)])
    locked = persistence.LockedClaimSource(
        target_type="STAGED",
        claim_id=claim_id,
        dispute_id=None,
        line_id_by_number={},
        snapshot={"source": "test"},
        canonical_text='{"source":"test"}',
        snapshot_hash="c" * 64,
    )
    monkeypatch.setattr(persistence, "acquire_locked_staged_source", lambda *_: locked)
    monkeypatch.setattr(persistence, "_is_idempotent_analysis", lambda *_args: True)
    monkeypatch.setattr(persistence, "_build_analysis_details", lambda *_args: {})
    audits = []
    monkeypatch.setattr(
        persistence,
        "record_business_audit_event",
        lambda _db, **kwargs: audits.append(kwargs),
    )

    returned = persistence.persist_claim_analysis(
        db,
        intake_id=claim_id,
        analysis_status="FAILED",
        business_audit_context=context,
    )

    assert returned is previous
    assert len(audits) == 1
    assert audits[0]["outcome"] == BusinessAuditOutcome.FAILURE
    assert audits[0]["metadata"]["idempotent"] is True
    assert "commit" in db.events
    assert context.audit_committed is True


def test_execution_exception_rolls_back_before_separate_failure_audit(monkeypatch):
    order = []
    main_db = SimpleNamespace(rollback=lambda: order.append("analysis_rollback"))
    audit_db = SimpleNamespace(
        commit=lambda: order.append("audit_commit"),
        rollback=lambda: order.append("audit_rollback"),
        close=lambda: order.append("audit_close"),
    )
    context = _context(BusinessAuditResourceType.STAGED_CLAIM, uuid4())
    execution_error = ValueError("private/raw details must not be logged")

    monkeypatch.setattr(
        api,
        "run_a02_analysis_pipeline",
        lambda **_kwargs: (_ for _ in ()).throw(execution_error),
    )
    monkeypatch.setattr(api, "get_session_factory", lambda: lambda: (order.append("audit_session_open") or audit_db))

    def record(_db, **kwargs):
        order.append("audit_add_flush")
        assert kwargs["outcome"] == BusinessAuditOutcome.FAILURE
        assert kwargs["metadata"] == {
            "failure_code": "ANALYSIS_VALIDATION_FAILED",
            "source_type": "STAGED",
        }

    monkeypatch.setattr(api, "record_business_audit_event", record)

    with pytest.raises(ValueError) as caught:
        api._run_execution_with_audit(
            main_db,
            context=context,
            source_type="STAGED",
            intake_id=context.resource_id,
        )

    assert caught.value is execution_error
    assert order == [
        "analysis_rollback",
        "audit_session_open",
        "audit_add_flush",
        "audit_commit",
        "audit_close",
    ]


def test_failure_audit_error_is_propagated_with_execution_error_as_cause(monkeypatch):
    execution_error = RuntimeError("analysis failed")
    audit_error = RuntimeError("audit persistence failed")
    monkeypatch.setattr(api, "run_a02_analysis_pipeline", lambda **_kw: (_ for _ in ()).throw(execution_error))
    monkeypatch.setattr(api, "_record_failed_execution", lambda *_a, **_kw: (_ for _ in ()).throw(audit_error))
    db = SimpleNamespace(rollback=lambda: None)

    with pytest.raises(RuntimeError) as caught:
        api._run_execution_with_audit(
            db,
            context=_context(BusinessAuditResourceType.DISPUTE_CLAIM, uuid4()),
            source_type="CANONICAL",
            dispute_claim_id=uuid4(),
        )

    assert caught.value is audit_error
    assert caught.value.__cause__ is execution_error


def test_pipeline_forwards_business_audit_context_to_atomic_persistence(monkeypatch):
    """The API's audit context reaches persistence with a successful A02 run."""
    claim_id = uuid4()
    context = _context(BusinessAuditResourceType.DISPUTE_CLAIM, claim_id)
    financial_input = SimpleNamespace(claim_id=str(claim_id), currency="USD", lines=[])
    adapted = SimpleNamespace(
        source_type="CANONICAL",
        source_id=claim_id,
        expected_snapshot_hash="a" * 64,
        snapshot={},
        financial_input=financial_input,
        segmentation_input=SimpleNamespace(),
        anomaly_input=SimpleNamespace(
            claim_id=str(claim_id), service_code=None, place_of_service=None,
            payer_id=None, lines=[],
        ),
        adjustments=[],
    )
    financial = ClaimFinancialAnalysis(
        claim_id=str(claim_id),
        data_completeness="NO_LINES",
        line_billed_aggregate=LineAggregateSummary(
            status="UNAVAILABLE", lines_with_values=0, total_lines=0,
        ),
        line_allowed_aggregate=LineAggregateSummary(
            status="UNAVAILABLE", lines_with_values=0, total_lines=0,
        ),
        line_paid_aggregate=LineAggregateSummary(
            status="UNAVAILABLE", lines_with_values=0, total_lines=0,
        ),
    )
    consistency = ClaimConsistencyResult(
        is_consistent=False,
        status="DATA_INCOMPLETE",
        currency_consistent=True,
    )
    remittance = RemittanceReconciliationResult(
        claim_id=str(claim_id),
        status="MISSING_REMITTANCE",
        is_reconciled=False,
    )
    segmentation = ClaimSegmentationResult(
        claim_id=str(claim_id),
        assigned_segment="OTHER",
        confidence=0.0,
        segment_rationale="test fixture",
        line_count=0,
        model_version="test",
    )
    anomaly = AnomalyDetectionResult(
        claim_id=str(claim_id),
        is_anomaly=False,
        severity="INSUFFICIENT_DATA",
        detection_method="INSUFFICIENT_DATA",
        cohort_key="test",
        cohort_size=0,
        model_version="test",
        features_evaluated={},
    )
    persisted = SimpleNamespace(
        analysis_id=uuid4(),
        dispute_id=uuid4(),
        analysis_version=1,
        is_latest=True,
        analysis_status="FAILED",
        source_snapshot_hash="a" * 64,
        analysis_details={"anomaly": {}},
        created_at=datetime.now(timezone.utc),
    )
    persistence_kwargs = {}

    monkeypatch.setattr(
        analysis_orchestrator,
        "resolve_source_target",
        lambda **_kwargs: ("CANONICAL", claim_id),
    )
    monkeypatch.setattr(
        analysis_orchestrator, "load_and_adapt_source", lambda *_args, **_kwargs: adapted
    )
    monkeypatch.setattr(
        analysis_orchestrator,
        "project_accepted_remittance_payments",
        lambda **_kwargs: SimpleNamespace(
            financial_input=financial_input,
            details={
                "currency_consistent": True,
                "claim_payment_status": "NOT_PRESENT",
                "service_line_payment_status": "NOT_PRESENT",
                "calculation_reliability": {
                    "claim_payment": "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
                    "service_line_payment": "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
                },
            },
            warnings=[],
        ),
    )
    monkeypatch.setattr(analysis_orchestrator, "calculate_claim_financials", lambda *_: financial)
    monkeypatch.setattr(analysis_orchestrator, "check_claim_consistency", lambda *_: consistency)
    monkeypatch.setattr(analysis_orchestrator, "reconcile_claim_remittance", lambda **_kwargs: remittance)
    monkeypatch.setattr(analysis_orchestrator, "segment_claim", lambda *_: segmentation)

    class _Detector:
        def detect_anomaly(self, *_args):
            return anomaly

    monkeypatch.setattr(analysis_orchestrator, "PaymentAnomalyDetector", _Detector)

    def persist(_db, **kwargs):
        persistence_kwargs.update(kwargs)
        return persisted

    monkeypatch.setattr(analysis_orchestrator, "persist_claim_analysis", persist)
    monkeypatch.setattr(
        analysis_orchestrator,
        "execute_with_deadlock_retry",
        lambda operation, **_kwargs: operation(),
    )

    result = api._run_execution_with_audit(
        SimpleNamespace(rollback=lambda: None),
        context=context,
        source_type="CANONICAL",
        dispute_claim_id=claim_id,
        idempotency_key="a02-audit-test-key",
    )

    assert result.analysis_id == persisted.analysis_id
    assert persistence_kwargs["business_audit_context"] is context
    assert persistence_kwargs["extra_details"]["idempotency_key"] == "a02-audit-test-key"


@pytest.mark.parametrize(
    "status,outcome",
    [("COMPLETED", BusinessAuditOutcome.SUCCESS), ("FAILED", BusinessAuditOutcome.FAILURE)],
)
@pytest.mark.parametrize(
    "source_type,resource_type",
    [
        ("STAGED", BusinessAuditResourceType.STAGED_CLAIM),
        ("CANONICAL", BusinessAuditResourceType.DISPUTE_CLAIM),
    ],
)
def test_audit_outcome_comes_from_persisted_status_and_source(
    monkeypatch, status, outcome, source_type, resource_type
):
    calls = []
    claim_id = uuid4()
    context = _context(resource_type, claim_id)
    analysis = SimpleNamespace(
        analysis_id=uuid4(), analysis_version=2, analysis_status=status
    )
    monkeypatch.setattr(
        persistence,
        "record_business_audit_event",
        lambda _db, **kwargs: calls.append(kwargs),
    )

    persistence._record_execution_audit(
        object(),
        context,
        analysis=analysis,
        source_type=source_type,
        source_id=claim_id,
        idempotent=True,
    )

    assert len(calls) == 1
    assert calls[0]["outcome"] == outcome
    assert calls[0]["organization_id"] == context.organization_id
    assert calls[0]["resource_id"] == claim_id
    assert calls[0]["metadata"]["idempotent"] is True
    assert ("failure_code" in calls[0]["metadata"]) is (status == "FAILED")
