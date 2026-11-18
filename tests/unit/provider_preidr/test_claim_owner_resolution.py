from types import SimpleNamespace
from uuid import UUID

import pytest

from backend.app.modules.provider_preidr.services.A03_underpayment_detection import claim_owner_resolution as owners


INTAKE_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b01")
ANALYSIS_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b02")
CLAIM_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b03")
DISPUTE_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b04")
PROVIDER_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b05")
OTHER_ID = UUID("c67009da-9481-4d31-9d2a-adce347d0b06")


def _staged_record(**changes):
    values = {
        "intake_id": INTAKE_ID,
        "provider_organization_id": PROVIDER_ID,
        "provider_organization_type": "PROVIDER",
        "payer_organization_id": OTHER_ID,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _canonical_record(**changes):
    values = {
        "dispute_claim_id": CLAIM_ID,
        "claim_dispute_id": DISPUTE_ID,
        "case_dispute_id": DISPUTE_ID,
        "organization_id": PROVIDER_ID,
        "workflow_side": "PROVIDER",
        "organization_type": "PROVIDER",
        "owner_organization_type": "PROVIDER",
        "opposing_organization_id": OTHER_ID,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _analysis_record(**changes):
    values = {
        "analysis_id": ANALYSIS_ID,
        "intake_id": INTAKE_ID,
        "dispute_claim_id": None,
        "dispute_id": None,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_staged_claim_resolves_provider_column_not_payer(monkeypatch):
    monkeypatch.setattr(
        owners, "find_staged_claim_ownership", lambda *_args, **_kwargs: _staged_record()
    )
    assert owners.resolve_staged_claim_owner(None, intake_id=INTAKE_ID) == PROVIDER_ID


@pytest.mark.parametrize("record", [None])
def test_missing_staged_claim_is_not_found(monkeypatch, record):
    monkeypatch.setattr(
        owners, "find_staged_claim_ownership", lambda *_args, **_kwargs: record
    )
    with pytest.raises(owners.ClaimOwnerNotFoundError):
        owners.resolve_staged_claim_owner(None, intake_id=INTAKE_ID)


@pytest.mark.parametrize(
    "record",
    [
        _staged_record(provider_organization_id=None),
        _staged_record(provider_organization_id="not-a-uuid"),
        _staged_record(provider_organization_type="PAYER"),
    ],
)
def test_staged_claim_rejects_null_invalid_or_non_provider_ownership(monkeypatch, record):
    monkeypatch.setattr(
        owners, "find_staged_claim_ownership", lambda *_args, **_kwargs: record
    )
    with pytest.raises(owners.ClaimOwnerValidationError):
        owners.resolve_staged_claim_owner(None, intake_id=INTAKE_ID)


def test_canonical_claim_resolves_dispute_case_owner_not_opposing_payer(monkeypatch):
    monkeypatch.setattr(
        owners,
        "find_canonical_claim_ownership",
        lambda *_args, **_kwargs: _canonical_record(),
    )
    assert owners.resolve_canonical_claim_owner(None, dispute_claim_id=CLAIM_ID) == PROVIDER_ID


def test_missing_canonical_claim_is_not_found(monkeypatch):
    monkeypatch.setattr(
        owners,
        "find_canonical_claim_ownership",
        lambda *_args, **_kwargs: None,
    )
    with pytest.raises(owners.ClaimOwnerNotFoundError):
        owners.resolve_canonical_claim_owner(None, dispute_claim_id=CLAIM_ID)


@pytest.mark.parametrize(
    "changes",
    [
        {"case_dispute_id": None},
        {"workflow_side": "PAYER"},
        {"organization_type": "PAYER"},
        {"owner_organization_type": "PAYER"},
        {"organization_id": None},
        {"organization_id": "invalid"},
        {"claim_dispute_id": OTHER_ID},
        {"case_dispute_id": OTHER_ID},
    ],
)
def test_canonical_claim_fails_closed_for_invalid_or_inconsistent_owner(
    monkeypatch, changes
):
    monkeypatch.setattr(
        owners,
        "find_canonical_claim_ownership",
        lambda *_args, **_kwargs: _canonical_record(**changes),
    )
    with pytest.raises(owners.ClaimOwnerValidationError):
        owners.resolve_canonical_claim_owner(None, dispute_claim_id=CLAIM_ID)


def test_analysis_source_staged_resolves_through_claim_intake(monkeypatch):
    monkeypatch.setattr(
        owners, "find_analysis_source", lambda *_args, **_kwargs: _analysis_record()
    )
    monkeypatch.setattr(
        owners,
        "find_staged_claim_ownership",
        lambda *_args, **_kwargs: _staged_record(),
    )
    assert owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID) == PROVIDER_ID


def test_analysis_source_canonical_resolves_through_dispute_claim(monkeypatch):
    monkeypatch.setattr(
        owners,
        "find_analysis_source",
        lambda *_args, **_kwargs: _analysis_record(
            intake_id=None, dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID
        ),
    )
    monkeypatch.setattr(
        owners,
        "find_canonical_claim_ownership",
        lambda *_args, **_kwargs: _canonical_record(),
    )
    assert owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID) == PROVIDER_ID


def test_missing_analysis_is_not_found(monkeypatch):
    monkeypatch.setattr(owners, "find_analysis_source", lambda *_args, **_kwargs: None)
    with pytest.raises(owners.ClaimOwnerNotFoundError):
        owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID)


@pytest.mark.parametrize(
    "source_changes",
    [
        {"intake_id": None},
        {"intake_id": INTAKE_ID, "dispute_claim_id": CLAIM_ID, "dispute_id": DISPUTE_ID},
        {"intake_id": None, "dispute_claim_id": None, "dispute_id": None},
        {"intake_id": None, "dispute_claim_id": CLAIM_ID, "dispute_id": None},
        {"intake_id": None, "dispute_claim_id": CLAIM_ID, "dispute_id": OTHER_ID},
    ],
)
def test_analysis_rejects_missing_ambiguous_or_inconsistent_source_refs(
    monkeypatch, source_changes
):
    monkeypatch.setattr(
        owners,
        "find_analysis_source",
        lambda *_args, **_kwargs: _analysis_record(**source_changes),
    )
    monkeypatch.setattr(
        owners,
        "find_canonical_claim_ownership",
        lambda *_args, **_kwargs: _canonical_record(),
    )
    with pytest.raises(owners.ClaimOwnerValidationError):
        owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID)


def test_analysis_underlying_missing_claim_fails_closed(monkeypatch):
    monkeypatch.setattr(
        owners, "find_analysis_source", lambda *_args, **_kwargs: _analysis_record()
    )
    monkeypatch.setattr(
        owners, "find_staged_claim_ownership", lambda *_args, **_kwargs: None
    )
    with pytest.raises(owners.ClaimOwnerNotFoundError):
        owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID)


def test_analysis_underlying_invalid_claim_owner_fails_closed(monkeypatch):
    monkeypatch.setattr(
        owners, "find_analysis_source", lambda *_args, **_kwargs: _analysis_record()
    )
    monkeypatch.setattr(
        owners,
        "find_staged_claim_ownership",
        lambda *_args, **_kwargs: _staged_record(provider_organization_id=None),
    )
    with pytest.raises(owners.ClaimOwnerValidationError):
        owners.resolve_analysis_owner(None, analysis_id=ANALYSIS_ID)
