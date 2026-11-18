"""Fail-closed A02 canonical authorization and remittance readiness tests."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.api import a02_claim_analysis as api
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.source_adapter import (
    CanonicalClaimNotApprovedError,
)
from backend.app.modules.provider_preidr.services import a02_readiness
from backend.app.modules.provider_preidr.services.a02_readiness import (
    CanonicalA02Readiness,
    evaluate_canonical_a02_readiness,
    load_canonical_a02_readiness,
)


CLAIM_ID = uuid4()


def _row(**changes):
    values = {
        "dispute_claim_id": CLAIM_ID,
        "claim_exists": True,
        "line_count": 1,
        "provider_session_valid": True,
        "linked_intake_count": 1,
        "verified_approval_count": 1,
    }
    values.update(changes)
    return values


class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _QueryResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return _Mappings(self._rows)


class _Db:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.rollback_count = 0

    def execute(self, *_args, **_kwargs):
        if self.error is not None:
            raise self.error
        return _QueryResult(self.rows)

    def rollback(self):
        self.rollback_count += 1


def _with_accepted_snapshot(monkeypatch, *, active=True, excluded=()):
    monkeypatch.setattr(
        a02_readiness,
        "accepted_canonical_remittance_claim_ids",
        lambda *_args: {CLAIM_ID} if active else set(),
    )
    monkeypatch.setattr(
        api,
        "accepted_remittance_snapshot",
        lambda *_args, **_kwargs: {
            "active_adjudications": ([{"adjudication_id": "ADJ-1"}] if active else []),
            "excluded_evidence": list(excluded),
        },
        raising=False,
    )


def test_exact_a01_approval_audit_and_accepted_remittance_are_required(monkeypatch):
    _with_accepted_snapshot(monkeypatch)
    db = _Db(rows=[_row()])
    readiness = load_canonical_a02_readiness(db, [CLAIM_ID])[CLAIM_ID]
    assert readiness == CanonicalA02Readiness(True, None, "ACCEPTED")
    api._verify_canonical_approval(db, CLAIM_ID)


@pytest.mark.parametrize(
    "changes",
    [
        {"linked_intake_count": 0, "verified_approval_count": 0},
        {"linked_intake_count": 1, "verified_approval_count": 0},
        {"linked_intake_count": 2, "verified_approval_count": 1},
    ],
)
def test_unlinked_or_unverified_canonical_claim_fails_closed(changes):
    result = evaluate_canonical_a02_readiness(
        row=_row(**changes), accepted_remittance=True
    )
    assert not result.eligible
    assert result.remittance_status == "APPROVAL_REQUIRED"


def test_missing_approval_table_or_query_failure_is_not_approval(monkeypatch):
    _with_accepted_snapshot(monkeypatch)
    db = _Db(error=RuntimeError('relation "claim_approval_decision" does not exist'))
    result = load_canonical_a02_readiness(db, [CLAIM_ID])[CLAIM_ID]
    assert not result.eligible
    assert result.remittance_status == "UNVERIFIED"
    assert db.rollback_count == 1
    monkeypatch.setattr(api, "load_canonical_a02_readiness", lambda *_: {CLAIM_ID: result})
    with pytest.raises(CanonicalClaimNotApprovedError, match="could not be verified"):
        api._verify_canonical_approval(db, CLAIM_ID)


def test_canonical_claim_without_service_lines_is_rejected_even_when_provenance_exists():
    result = evaluate_canonical_a02_readiness(
        row=_row(line_count=0), accepted_remittance=True
    )
    assert not result.eligible
    assert result.remittance_status == "NO_LINES"


def test_canonical_claim_without_provider_dispute_owner_is_rejected():
    result = evaluate_canonical_a02_readiness(
        row=_row(provider_session_valid=False), accepted_remittance=True
    )
    assert not result.eligible
    assert result.remittance_status == "NO_PROVIDER_SESSION"


@pytest.mark.parametrize(
    "status",
    ["MISSING", "AMBIGUOUS", "REJECTED", "PENDING_REVIEW", "EXCLUDED", "INVALID"],
)
def test_nonaccepted_remittance_status_cannot_be_replaced_by_populated_amounts(status):
    # Stored canonical financial fields are deliberately not inputs to this gate.
    result = evaluate_canonical_a02_readiness(
        row=_row(allowed_amount="100.00", paid_amount="80.00", adjustment_count=1),
        accepted_remittance=False,
    )
    assert not result.eligible, status
    assert result.remittance_status == "MISSING_ACCEPTED_REMITTANCE"


def test_snapshot_construction_exception_fails_closed(monkeypatch):
    readiness = CanonicalA02Readiness(True, None, "ACCEPTED")
    monkeypatch.setattr(api, "load_canonical_a02_readiness", lambda *_: {CLAIM_ID: readiness})

    def _raise(*_args, **_kwargs):
        raise RuntimeError("snapshot unavailable")

    monkeypatch.setattr(api, "accepted_remittance_snapshot", _raise, raising=False)
    db = SimpleNamespace(rollback=lambda: None)
    with pytest.raises(CanonicalClaimNotApprovedError, match="could not be verified"):
        api._verify_canonical_approval(db, CLAIM_ID)


def test_excluded_or_empty_snapshot_is_not_accepted(monkeypatch):
    readiness = CanonicalA02Readiness(True, None, "ACCEPTED")
    monkeypatch.setattr(api, "load_canonical_a02_readiness", lambda *_: {CLAIM_ID: readiness})
    monkeypatch.setattr(
        api,
        "accepted_remittance_snapshot",
        lambda *_args, **_kwargs: {
            "active_adjudications": [],
            "excluded_evidence": [{"reason": "REMITTANCE_REJECTED"}],
        },
        raising=False,
    )
    with pytest.raises(CanonicalClaimNotApprovedError, match="REMITTANCE_REJECTED"):
        api._verify_canonical_approval(SimpleNamespace(), CLAIM_ID)


def test_accepted_snapshot_positive_readiness_does_not_require_amount_columns():
    result = evaluate_canonical_a02_readiness(
        row=_row(allowed_amount=None, paid_amount=None, adjustment_count=0),
        accepted_remittance=True,
    )
    assert result == CanonicalA02Readiness(True, None, "ACCEPTED")
