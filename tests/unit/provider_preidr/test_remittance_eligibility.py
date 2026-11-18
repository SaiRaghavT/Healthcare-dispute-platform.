"""Database-free tests for remittance evidence acceptance policy."""

from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import (
    batch_eligibility,
    evidence_acceptance_status,
    validation_fingerprint,
)
from backend.app.modules.provider_preidr.services.remittance import remittance_eligibility
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    _persisted_source_provenance_is_valid,
)


def payload(status="VALID", disposition="ACCEPTED", issues=()):
    return {"ingestion": {"disposition": disposition},
            "validation": {"status": status, "issues": list(issues)}}


def test_valid_accepted_batch_is_eligible():
    assert batch_eligibility(payload()) == (True, "ELIGIBLE")


def test_rejected_or_duplicate_ingestion_is_never_eligible():
    assert not batch_eligibility(payload(disposition="REJECTED"))[0]
    assert not batch_eligibility(payload(disposition="DUPLICATE"))[0]


def test_partial_and_invalid_are_never_eligible():
    assert not batch_eligibility(payload(status="PARTIAL"))[0]
    assert not batch_eligibility(payload(status="INVALID"))[0]


def test_warning_review_is_snapshot_bound_and_unknown_warning_denied(monkeypatch):
    batch = payload("VALID_WITH_WARNINGS", issues=[{"severity": "WARNING", "code": "UNREVIEWED"}])
    approved = {"decision": "APPROVE", "principal_type": "HUMAN_REVIEWER", "authenticated_client_id": "reviewer", "validation_fingerprint": validation_fingerprint(batch)}
    assert batch_eligibility(batch)[1] == "WARNING_NOT_APPROVED_BY_POLICY"
    assert not batch_eligibility(batch, approved)[0]
    monkeypatch.setattr(remittance_eligibility, "WARNING_APPROVAL_ALLOWLIST", frozenset({"UNREVIEWED"}))
    assert batch_eligibility(batch, approved)[0]
    assert batch_eligibility(batch, {**approved, "validation_fingerprint": "0" * 64, "authenticated_client_id": "reviewer"})[1] == "REVIEW_SNAPSHOT_MISMATCH"
    assert batch_eligibility(batch, {**approved, "authenticated_client_id": "reviewer"})[0]


def test_mixed_warning_set_fails_closed(monkeypatch):
    monkeypatch.setattr(remittance_eligibility, "WARNING_APPROVAL_ALLOWLIST", frozenset({"SAFE"}))
    batch = payload("VALID_WITH_WARNINGS", issues=[
        {"severity": "WARNING", "code": " SAFE "},
        {"severity": "WARNING", "code": "UNKNOWN"},
    ])
    approval = {"decision": "APPROVE", "principal_type": "HUMAN_REVIEWER",
                "authenticated_client_id": "reviewer", "validation_fingerprint": validation_fingerprint(batch)}
    assert batch_eligibility(batch, approval)[1] == "WARNING_NOT_APPROVED_BY_POLICY"


def test_target_identity_includes_source_type():
    from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import target_identity

    same_id = "00000000-0000-4000-8000-000000000001"
    assert target_identity({"source_type": "STAGED", "claim_intake_id": same_id}) != target_identity(
        {"source_type": "CANONICAL", "dispute_claim_id": same_id}
    )


def test_only_valid_active_leaf_lineage_is_eligible():
    from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import active_lineage_is_valid

    chain = {"status": "VALIDATED", "active_leaves": ["adj-1"]}
    assert active_lineage_is_valid(chain, "adj-1", {"chain_state": "ACTIVE"})
    assert not active_lineage_is_valid(chain, "adj-1", {"chain_state": "SUPERSEDED"})
    assert not active_lineage_is_valid({**chain, "status": "CONFLICT"}, "adj-1", {"chain_state": "ACTIVE"})


def test_acceptance_requires_current_match_exact_target_and_active_lineage():
    common = {
        "contract_payload": payload(),
        "match_status": "MATCHED",
        "lineage_chain": {"status": "VALIDATED", "active_leaves": ["adj-1"]},
        "adjudication_id": "adj-1",
        "lineage": {"chain_state": "ACTIVE"},
    }
    target = {"source_type": "STAGED", "claim_intake_id": "intake-1"}
    assert evidence_acceptance_status(**common, target=target) == ("ACCEPTED", None)
    assert evidence_acceptance_status(**common, target=None) == ("EXCLUDED", "MATCH_TARGET_INVALID")
    assert evidence_acceptance_status(
        **{**common, "lineage_chain": {"status": "UNRESOLVED", "active_leaves": []}},
        target=target,
    ) == ("EXCLUDED", "CORRECTION_LINEAGE_NOT_ACTIVE")
    assert evidence_acceptance_status(
        **{**common, "contract_payload": payload(status="PARTIAL")}, target=target
    ) == ("EXCLUDED", "PARTIAL_EVIDENCE")


def test_service_client_cannot_be_recorded_as_human_reviewer():
    import pytest
    from fastapi import HTTPException
    from uuid import uuid4

    from backend.app.modules.provider_preidr.api.remittance import (
        AuthenticatedClient,
        review_remittance_batch,
    )
    from backend.app.modules.provider_preidr.schemas.remittance import RemittanceBatchReview

    with pytest.raises(HTTPException) as exc:
        review_remittance_batch(
            uuid4(),
            RemittanceBatchReview(decision="APPROVE", validation_fingerprint="a" * 64, reason="reviewed"),
            client=AuthenticatedClient("service-client", frozenset({"remittance:review"})),
            db=None,
        )
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "HUMAN_REVIEWER_AUTH_UNAVAILABLE"


def test_manual_resolution_rejects_same_uuid_with_different_target_type(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    import pytest
    from fastapi import HTTPException

    from backend.app.modules.provider_preidr.api import remittance as api
    from backend.app.modules.provider_preidr.schemas.remittance import (
        CanonicalClaimTarget,
        ReviewerResolution,
    )

    record_id, shared_id, match_id = uuid4(), uuid4(), uuid4()
    record = SimpleNamespace(batch_id=uuid4())
    decision = SimpleNamespace(
        status="NEEDS_REVIEW",
        ruleset_version="test-v1",
        decision_payload={"result": {
            "match_id": str(match_id),
            "candidates": [{"target": {"source_type": "STAGED", "claim_intake_id": str(shared_id)}}],
        }},
    )
    class FakeDb:
        def get(self, _model, key):
            return record if key == record_id else None
    monkeypatch.setattr(api, "_latest_decision", lambda *_: decision)
    monkeypatch.setattr(api, "_require_batch", lambda *_: SimpleNamespace(contract_payload=payload()))
    monkeypatch.setattr(api, "_latest_batch_review", lambda *_: None)
    resolution = ReviewerResolution(
        resolution_id=uuid4(), match_id=match_id, decision="SELECT_CANDIDATE",
        selected_target=CanonicalClaimTarget(source_type="CANONICAL", dispute_claim_id=shared_id),
        reviewer_id="caller-asserted", resolved_at=datetime.now(timezone.utc), reason="test",
    )
    with pytest.raises(HTTPException) as exc:
        api.resolve_match(
            record_id, resolution,
            client=api.AuthenticatedClient("review-client", frozenset({"remittance:review"})),
            db=FakeDb(),
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "INVALID_CANDIDATE"


def test_batch_detail_serializes_retained_and_excluded_lifecycle(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.app.modules.provider_preidr.api import remittance as api

    batch_id = uuid4()
    row = SimpleNamespace(
        batch_id=batch_id,
        sender_id="payer-client",
        received_at=datetime.now(timezone.utc),
        source_file_sha256="a" * 64,
        contract_payload={
            "provenance": {key: None for key in (
                "source_format", "parser_name", "parser_version",
                "implementation_guide", "ruleset_name", "ruleset_version",
            )},
            "validation": {"status": "PARTIAL", "issues": []},
            "transactions": [],
        },
    )
    class FakeDb:
        def get(self, _model, requested_id):
            return row if requested_id == batch_id else None

    lifecycle = {
        "batch_status": "RETAINED", "validation_status": "PARTIAL",
        "review_status": "NOT_APPLICABLE", "acceptance_status": "EXCLUDED",
        "adjudications": [{"status": "EXCLUDED", "exclusion_reason": "PARTIAL_EVIDENCE"}],
    }
    monkeypatch.setattr(api, "_batch_lifecycle_status", lambda *_: lifecycle)
    response = api.get_remittance_batch(batch_id, db=FakeDb())
    assert response["lifecycle"] == lifecycle
    assert response["lifecycle"]["adjudications"][0]["status"] == "EXCLUDED"


def test_error_severity_cannot_be_hidden_by_valid_status():
    batch = payload(issues=[{"severity": "ERROR", "code": "BROKEN"}])
    assert batch_eligibility(batch)[1] == "VALIDATION_ERROR_PRESENT"


def test_ambiguous_rejected_and_pending_match_states_are_never_accepted():
    common = {
        "contract_payload": payload(),
        "target": {"source_type": "CANONICAL", "dispute_claim_id": "claim-1"},
        "lineage_chain": {"status": "VALIDATED", "active_leaves": ["adj-1"]},
        "adjudication_id": "adj-1",
        "lineage": {"chain_state": "ACTIVE"},
    }
    for status in ("AMBIGUOUS", "UNMATCHED", "CONFLICT", "REJECTED", "NEEDS_REVIEW"):
        acceptance, _ = evidence_acceptance_status(**common, match_status=status)
        assert acceptance != "ACCEPTED", status


def test_persisted_source_hash_and_artifact_identity_must_match_contract_provenance():
    digest = "a" * 64
    artifact_id = "0e7f5016-6e22-4cd3-a06d-e752ecef81f1"
    contract = {
        "contract_version": "1.0",
        "provenance": {
            "source_format": "X12_835_5010",
            "source_file_id": "5971624d-3568-4991-8901-4cde3ca6d372",
            "artifact": {
                "artifact_id": artifact_id,
                "content_sha256": digest,
                "storage_key": "protected/test-artifact",
                "access_policy_id": "test-access",
                "retention_policy_id": "test-retention",
            },
            "source_received_at": "2026-11-16T12:00:00Z",
            "ingested_at": "2026-11-16T12:01:00Z",
            "parser_name": "test-parser",
            "parser_version": "1",
            "implementation_guide": "005010X221A1",
            "ruleset_name": "test-rules",
            "ruleset_version": "1",
        },
    }
    assert _persisted_source_provenance_is_valid(
        contract, persisted_sha256=digest, persisted_artifact_id=artifact_id
    )
    assert not _persisted_source_provenance_is_valid(
        contract, persisted_sha256="b" * 64, persisted_artifact_id=artifact_id
    )
    assert not _persisted_source_provenance_is_valid(
        contract, persisted_sha256=digest, persisted_artifact_id="different-artifact"
    )
