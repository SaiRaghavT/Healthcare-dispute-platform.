"""Regression coverage for retaining the intended dispute across A01 requests."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from sqlalchemy import inspect
from sqlalchemy.orm.attributes import set_committed_value

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import persist_claim_intake
from backend.app.modules.provider_preidr.models import ClaimIntake


def test_intended_dispute_survives_intake_persistence_and_a_fresh_load():
    dispute = uuid4()
    source = {"resourceType": "Claim", "id": "handoff-test"}
    claim = SimpleNamespace(source_system="TEST", source_claim_id="handoff-test", raw_source=source, lines=[])
    db = MagicMock()
    intake = persist_claim_intake(
        db, claim, SimpleNamespace(), {}, {}, "PENDING_REVIEW", target_dispute_id=dispute,
    )
    reloaded = ClaimIntake(raw_source=deepcopy(intake.raw_source))
    assert reloaded.target_dispute_id == dispute
    assert source == {"resourceType": "Claim", "id": "handoff-test"}
    db.commit.assert_called_once()


def test_dispute_reassignment_tracks_json_changes_without_a_transient_cache():
    old, new = uuid4(), uuid4()
    intake = ClaimIntake(raw_source={"target_dispute_id": str(old)})
    set_committed_value(intake, "raw_source", deepcopy(intake.raw_source))
    intake.target_dispute_id = new
    assert inspect(intake).attrs.raw_source.history.has_changes()
    assert ClaimIntake(raw_source=deepcopy(intake.raw_source)).target_dispute_id == new
    intake.target_dispute_id = None
    assert "target_dispute_id" not in intake.raw_source
