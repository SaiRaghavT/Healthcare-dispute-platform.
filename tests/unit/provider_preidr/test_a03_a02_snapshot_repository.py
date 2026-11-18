
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import (
    a02_snapshot_repository as repository,
)
from backend.app.modules.provider_preidr.models.analysis import (
    ClaimAnalysis,
)

def make_analysis_row(analysis_id=None, lines=None):
    """Build a lightweight representation of a persisted A02 analysis."""

    analysis_id = analysis_id or uuid4()

    return SimpleNamespace(
        analysis_id=analysis_id,
        analysis_version=2,
        is_latest=True,
        analysis_status="COMPLETED",
        source_snapshot={
            "claim": {
                "payer_organization_id": "payer-123",
            }
        },
        source_snapshot_canonical=(
            '{"claim":{"payer_organization_id":"payer-123"}}'
        ),
        source_snapshot_hash="a" * 64,
        currency="USD",
        currency_consistent=True,
        header_billed_amount=None,
        header_allowed_amount=None,
        header_paid_amount=None,
        line_total_billed_amount=None,
        line_total_allowed_amount=None,
        line_total_paid_amount=None,
        effective_billed_amount=None,
        effective_billed_source=None,
        effective_allowed_amount=None,
        effective_allowed_source=None,
        effective_paid_amount=None,
        effective_paid_source=None,
        total_disallowed_amount=None,
        total_disputed_amount=None,
        payment_ratio_billed=None,
        payment_ratio_allowed=None,
        data_completeness="COMPLETE",
        consistency_status="CONSISTENT",
        remittance_status=None,
        is_remittance_reconciled=False,
        remittance_total_adjustments=None,
        remittance_unreconciled_delta=None,
        analysis_details={},
        created_at=None,
        lines=lines or [],
    )


def make_line(line_number, analysis_id):
    """Build a lightweight persisted A02 line-analysis record."""

    return SimpleNamespace(
        line_analysis_id=uuid4(),
        analysis_id=analysis_id,
        line_number=line_number,
        currency="USD",
        billed_amount=None,
        allowed_amount=None,
        paid_amount=None,
        disallowed_amount=None,
        disputed_amount=None,
        payment_ratio_billed=None,
        payment_ratio_allowed=None,
        line_details={},
    )


def make_db_session(analysis_row):
    """Create a mocked SQLAlchemy session."""

    db = MagicMock()
    db.scalars.return_value.one_or_none.return_value = analysis_row
    return db


def test_retrieves_requested_a02_analysis(monkeypatch):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)

    db = make_db_session(row)
    captured = {}

    def fake_model_validate(data):
        captured.update(data)
        return data

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        fake_model_validate,
    )

    result = repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    assert result["analysis_id"] == analysis_id
    assert captured["analysis_id"] == analysis_id
    db.scalars.assert_called_once()


def test_preserves_original_source_snapshot_and_hash(monkeypatch):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)

    db = make_db_session(row)
    captured = {}

    def fake_model_validate(data):
        captured.update(data)
        return data

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        fake_model_validate,
    )

    repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    assert captured["source_snapshot"] is row.source_snapshot
    assert (
        captured["source_snapshot_canonical"]
        == row.source_snapshot_canonical
    )
    assert (
        captured["source_snapshot_hash"]
        == row.source_snapshot_hash
    )


def test_loads_and_orders_persisted_analysis_lines(monkeypatch):
    analysis_id = uuid4()

    row = make_analysis_row(
        analysis_id=analysis_id,
        lines=[
            make_line(3, analysis_id),
            make_line(1, analysis_id),
            make_line(2, analysis_id),
        ],
    )

    db = make_db_session(row)
    captured = {}

    def fake_model_validate(data):
        captured.update(data)
        return data

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        fake_model_validate,
    )

    repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    assert [
        line["line_number"]
        for line in captured["lines"]
    ] == [1, 2, 3]


def test_returns_none_when_analysis_does_not_exist():
    db = make_db_session(None)

    result = repository.get_a02_analysis_snapshot(
        db,
        analysis_id=uuid4(),
    )

    assert result is None
    db.scalars.assert_called_once()


def test_raises_retrieval_error_when_snapshot_validation_fails(
    monkeypatch,
):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)

    db = make_db_session(row)

    def reject_snapshot(data):
        raise ValueError("Invalid snapshot")

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        reject_snapshot,
    )

    with pytest.raises(
        repository.A02AnalysisSnapshotRetrievalError
    ):
        repository.get_a02_analysis_snapshot(
            db,
            analysis_id=analysis_id,
        )


def test_rejects_non_uuid_analysis_id():
    db = make_db_session(None)

    with pytest.raises(
        ValueError,
        match="analysis_id must be a UUID",
    ):
        repository.get_a02_analysis_snapshot(
            db,
            analysis_id="not-a-uuid",
        )

    db.scalars.assert_not_called()


def test_query_filters_by_exact_analysis_id(monkeypatch):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)
    db = make_db_session(row)

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        lambda data: data,
    )

    repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    statement = db.scalars.call_args.args[0]

    assert len(statement._where_criteria) == 1

    criterion = statement._where_criteria[0]

    assert criterion.left.compare(
    ClaimAnalysis.__table__.c.analysis_id
)
    assert criterion.right.value == analysis_id


def test_query_eagerly_loads_analysis_lines(monkeypatch):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)
    db = make_db_session(row)

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        lambda data: data,
    )

    repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    statement = db.scalars.call_args.args[0]

    matching_options = [
        context
        for option in statement._with_options
        for context in option.context
        if context.strategy == (("lazy", "selectin"),)
        and "lines" in str(context.path)
    ]

    assert matching_options, (
        "ClaimAnalysis.lines must be eagerly loaded using selectinload."
    )


def test_repository_performs_no_database_writes(monkeypatch):
    analysis_id = uuid4()
    row = make_analysis_row(analysis_id=analysis_id)
    db = make_db_session(row)

    monkeypatch.setattr(
        repository.A02AnalysisSnapshot,
        "model_validate",
        lambda data: data,
    )

    repository.get_a02_analysis_snapshot(
        db,
        analysis_id=analysis_id,
    )

    db.add.assert_not_called()
    db.add_all.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()
    db.delete.assert_not_called()
    db.merge.assert_not_called()
    db.execute.assert_not_called()

