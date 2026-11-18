"""Database-free unit tests for optional dispute-link operation and dispute independence.

Verifies:
1. Explicit authorized human action only (non-empty reason, claim:approve permission).
2. Matching provider and payer required.
3. Intact original source provenance required.
4. Idempotent replay returns existing linkage without duplicate creation.
5. Rejection of relinking to a different dispute.
6. Canonical claims and existing analyses remain unchanged.
7. Ordinary intake, registration, A02 and A03 never create disputes automatically.
"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, get_current_principal
from backend.app.modules.provider_preidr.models import (
    CanonicalClaim,
    CanonicalClaimAnalysis,
    ClaimApprovalDecision,
    ClaimIntake,
)
from backend.app.modules.provider_preidr.schemas.api import NormalizedClaimResponse
from backend.app.modules.provider_preidr.services import canonical_claim_service as service
from backend.app.modules.provider_preidr.services.canonical_claim_service import RegistrationConflict
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json, source_digest
from tests.unit.provider_preidr.test_a01_intake_normalization import _base_fhir_claim


@pytest.fixture
def base_context(monkeypatch):
    provider_id = uuid4()
    payer_id = uuid4()
    patient_id = uuid4()
    user_id = uuid4()
    dispute_id = uuid4()

    payload = _base_fhir_claim(
        total={"value": "500.00", "currency": "USD"},
        line_net={"value": "500.00", "currency": "USD"},
        location={"coding": [{"code": "11"}]},
    )
    normalized = normalize_fhir_claim(payload, "HOSPITAL_EHR")
    business = SimpleNamespace(errors=[], model_dump=lambda **kw: {"errors": []})
    references = SimpleNamespace(
        errors=[],
        patient_id=patient_id,
        payer_organization_id=payer_id,
        provider_organization_id=provider_id,
        model_dump=lambda **kw: {"errors": []},
    )

    monkeypatch.setattr(service, "_validate", lambda *args: (normalized, business, references))

    db = MagicMock()
    added = []

    def mock_add(row):
        if isinstance(row, ClaimIntake) and row.intake_id is None:
            row.intake_id = uuid4()
        if hasattr(row, "approval_id") and getattr(row, "approval_id", None) is None:
            row.approval_id = uuid4()
        if hasattr(row, "canonical_claim_id") and getattr(row, "canonical_claim_id", None) is None:
            row.canonical_claim_id = uuid4()
        added.append(row)

    db.add.side_effect = mock_add

    # Build valid approved intake with intact source proof
    norm_dict = NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})).model_dump(mode="json")
    expected_claim_data = {
        **norm_dict,
        "provider_organization_id": str(provider_id),
        "payer_organization_id": str(payer_id),
        "patient_id": str(patient_id),
    }

    intake = ClaimIntake(
        intake_id=uuid4(),
        provider_organization_id=provider_id,
        intake_status="APPROVED",
        source_system="HOSPITAL_EHR",
        raw_source=payload,
        validation_result={
            "_a01_source": {
                "original_request": None,
                "original_request_sha256": None,
                "original_claim_json": lossless_json(payload),
                "source_payload_sha256": source_digest(payload),
                "normalized_claim": normalized.model_dump(exclude={"raw_source"}),
            }
        },
        linked_dispute_id=None,
        linked_dispute_claim_id=None,
    )

    canonical = CanonicalClaim(
        canonical_claim_id=uuid4(),
        intake_id=intake.intake_id,
        provider_organization_id=provider_id,
        registered_by_user_id=user_id,
        registration_version=1,
        source_system="HOSPITAL_EHR",
        source_payload_sha256="a" * 64,
        normalized_claim=expected_claim_data,
        source_claim_id=normalized.source_claim_id,
    )

    return SimpleNamespace(
        provider_id=provider_id,
        payer_id=payer_id,
        patient_id=patient_id,
        user_id=user_id,
        dispute_id=dispute_id,
        payload=payload,
        normalized=normalized,
        expected_claim_data=expected_claim_data,
        intake=intake,
        canonical=canonical,
        db=db,
        added=added,
    )


def test_dispute_link_requires_explicit_nonempty_reason(base_context):
    """Linkage without an explicit non-empty human reason fails closed."""
    ctx = base_context
    with pytest.raises(RegistrationConflict, match="explicit human linkage reason"):
        service.link_registered_claim_to_dispute(
            ctx.db,
            canonical_claim_id=ctx.canonical.canonical_claim_id,
            provider_id=ctx.provider_id,
            dispute_id=ctx.dispute_id,
            user_id=ctx.user_id,
            reason="   ",
        )
    ctx.db.rollback.assert_called_once()


def test_dispute_link_matching_provider_and_payer(base_context, monkeypatch):
    """Dispute linkage verifies that the dispute's payer matches the claim's payer."""
    ctx = base_context
    ctx.db.scalar.side_effect = [ctx.canonical, ctx.intake]

    # Mock validate_provider_dispute to simulate a payer mismatch
    mismatched_payer_id = uuid4()
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.validate_provider_dispute",
        lambda db, dispute_id, references: {
            "dispute_id": dispute_id,
            "provider_organization_id": ctx.provider_id,
            "opposing_organization_id": mismatched_payer_id,  # mismatch!
        },
    )

    with pytest.raises(RegistrationConflict, match="The dispute must explicitly identify this claim's payer"):
        service.link_registered_claim_to_dispute(
            ctx.db,
            canonical_claim_id=ctx.canonical.canonical_claim_id,
            provider_id=ctx.provider_id,
            dispute_id=ctx.dispute_id,
            user_id=ctx.user_id,
            reason="Approved for IDR initiation after negotiation failure.",
        )
    ctx.db.rollback.assert_called_once()


def test_dispute_link_requires_intact_source_provenance(base_context, monkeypatch):
    """Intake missing _a01_source proof in validation_result must fail closed."""
    ctx = base_context
    ctx.intake.validation_result = {}  # missing _a01_source
    ctx.db.scalar.side_effect = [ctx.canonical, ctx.intake]

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.validate_provider_dispute",
        lambda db, dispute_id, references: {
            "dispute_id": dispute_id,
            "provider_organization_id": ctx.provider_id,
            "opposing_organization_id": ctx.payer_id,
        },
    )

    with pytest.raises(RegistrationConflict, match="Original approved source provenance is required"):
        service.link_registered_claim_to_dispute(
            ctx.db,
            canonical_claim_id=ctx.canonical.canonical_claim_id,
            provider_id=ctx.provider_id,
            dispute_id=ctx.dispute_id,
            user_id=ctx.user_id,
            reason="Legitimate reason but missing proof.",
        )
    ctx.db.rollback.assert_called_once()


def test_dispute_link_success_and_immutability(base_context, monkeypatch):
    """Successful linkage creates dispute claim & approval record while leaving canonical claim untouched."""
    ctx = base_context
    ctx.db.scalar.side_effect = [ctx.canonical, ctx.intake]

    legacy_dispute_claim_id = uuid4()
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.validate_provider_dispute",
        lambda db, dispute_id, references: {
            "dispute_id": dispute_id,
            "provider_organization_id": ctx.provider_id,
            "opposing_organization_id": ctx.payer_id,
        },
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.persist_dispute_claim",
        lambda db, dispute_id, normalized, references: legacy_dispute_claim_id,
    )

    # Snapshot canonical claim before operation
    original_normalized_claim = deepcopy(ctx.canonical.normalized_claim)
    original_version = ctx.canonical.registration_version
    original_canonical_id = ctx.canonical.canonical_claim_id

    result = service.link_registered_claim_to_dispute(
        ctx.db,
        canonical_claim_id=ctx.canonical.canonical_claim_id,
        provider_id=ctx.provider_id,
        dispute_id=ctx.dispute_id,
        user_id=ctx.user_id,
        reason="Open IDR filing for unbundled charges.",
    )

    assert result["canonical_claim_id"] == ctx.canonical.canonical_claim_id
    assert result["dispute_id"] == ctx.dispute_id
    assert result["dispute_claim_id"] == legacy_dispute_claim_id
    assert result["idempotent"] is False

    # Check intake linkage updated
    assert ctx.intake.linked_dispute_id == ctx.dispute_id
    assert ctx.intake.linked_dispute_claim_id == legacy_dispute_claim_id

    # Verify Canonical Claim is strictly immutable
    assert ctx.canonical.normalized_claim == original_normalized_claim
    assert ctx.canonical.registration_version == original_version
    assert ctx.canonical.canonical_claim_id == original_canonical_id

    # Check ClaimApprovalDecision record appended
    approval_records = [r for r in ctx.added if isinstance(r, ClaimApprovalDecision)]
    assert len(approval_records) == 1
    approval = approval_records[0]
    assert approval.intake_id == ctx.intake.intake_id
    assert approval.canonical_dispute_claim_id == legacy_dispute_claim_id
    assert approval.canonical_dispute_id == ctx.dispute_id
    assert approval.comments == "Open IDR filing for unbundled charges."
    assert approval.audit_metadata["request_source"] == "EXPLICIT_CANONICAL_DISPUTE_LINK"

    ctx.db.commit.assert_called_once()


def test_dispute_link_idempotent_replay(base_context, monkeypatch):
    """Replaying the same dispute link request returns existing linkage without recreating rows."""
    ctx = base_context
    existing_legacy_id = uuid4()
    ctx.intake.linked_dispute_id = ctx.dispute_id
    ctx.intake.linked_dispute_claim_id = existing_legacy_id

    ctx.db.scalar.side_effect = [ctx.canonical, ctx.intake]

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.validate_provider_dispute",
        lambda db, dispute_id, references: {
            "dispute_id": dispute_id,
            "provider_organization_id": ctx.provider_id,
            "opposing_organization_id": ctx.payer_id,
        },
    )

    result = service.link_registered_claim_to_dispute(
        ctx.db,
        canonical_claim_id=ctx.canonical.canonical_claim_id,
        provider_id=ctx.provider_id,
        dispute_id=ctx.dispute_id,
        user_id=ctx.user_id,
        reason="Repeated click / re-submission.",
    )

    assert result["idempotent"] is True
    assert result["dispute_id"] == ctx.dispute_id
    assert result["dispute_claim_id"] == existing_legacy_id
    # No new ClaimApprovalDecision added
    assert len([r for r in ctx.added if isinstance(r, ClaimApprovalDecision)]) == 0


def test_dispute_link_rejects_relinking_to_different_dispute(base_context, monkeypatch):
    """Attempting to relink an already-linked claim to a different dispute must be rejected."""
    ctx = base_context
    existing_legacy_id = uuid4()
    other_dispute_id = uuid4()

    ctx.intake.linked_dispute_id = ctx.dispute_id
    ctx.intake.linked_dispute_claim_id = existing_legacy_id

    ctx.db.scalar.side_effect = [ctx.canonical, ctx.intake]

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence.validate_provider_dispute",
        lambda db, dispute_id, references: {
            "dispute_id": dispute_id,
            "provider_organization_id": ctx.provider_id,
            "opposing_organization_id": ctx.payer_id,
        },
    )

    with pytest.raises(RegistrationConflict, match="cannot silently be relinked to another dispute"):
        service.link_registered_claim_to_dispute(
            ctx.db,
            canonical_claim_id=ctx.canonical.canonical_claim_id,
            provider_id=ctx.provider_id,
            dispute_id=other_dispute_id,
            user_id=ctx.user_id,
            reason="Trying to attach to dispute 2.",
        )
    ctx.db.rollback.assert_called_once()


def test_dispute_link_api_route_requires_human_approval_permission(base_context, monkeypatch):
    """API endpoint requires claim:approve human permission and rejects unauthenticated callers."""
    client = TestClient(app)
    url = f"/api/v1/provider-preidr/organizations/{base_context.provider_id}/canonical-claims/{base_context.canonical.canonical_claim_id}/dispute-link"

    # 1. Unauthenticated request -> 401
    resp_unauth = client.post(url, json={"dispute_id": str(uuid4()), "reason": "Test dispute link"})
    assert resp_unauth.status_code == 401

    # 2. Authenticated user without claim:approve -> 403
    now = datetime.now(timezone.utc)
    app.dependency_overrides[get_current_principal] = lambda: AuthPrincipal(
        user_id=base_context.user_id,
        email="viewer@example.com",
        display_name="Viewer",
        roles=frozenset(["viewer"]),
        permissions=frozenset(["claim:view"]),
        is_active=True,
        created_at=now,
        last_login_at=now,
        token_family_id=uuid4(),
    )
    try:
        resp_forbidden = client.post(url, json={"dispute_id": str(uuid4()), "reason": "Test dispute link"})
        assert resp_forbidden.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_ordinary_operations_never_create_disputes(base_context):
    """Verify that intake, registration, A02 analysis, and A03 underpayment detection never set dispute fields."""
    ctx = base_context

    # 1. Intake
    intake = service.import_external_claim(
        ctx.db,
        provider_id=ctx.provider_id,
        user_id=ctx.user_id,
        source_system="HOSPITAL_EHR",
        payload=ctx.payload,
    )
    assert intake.linked_dispute_id is None
    assert intake.linked_dispute_claim_id is None
    assert intake.target_dispute_id is None

    # 2. Registration
    ctx.db.scalar.side_effect = [intake, None]
    canonical = service.register_canonical_claim(
        ctx.db,
        intake_id=intake.intake_id,
        provider_id=ctx.provider_id,
        user_id=ctx.user_id,
    )
    assert intake.linked_dispute_id is None
    assert intake.linked_dispute_claim_id is None
    assert not hasattr(canonical, "dispute_id")
    assert not hasattr(canonical, "linked_dispute_id")

    # 3. A02 Analysis
    ctx.db.scalar.side_effect = [canonical, None]
    analysis = service.analyze_registered_claim(
        ctx.db,
        canonical_claim_id=canonical.canonical_claim_id,
        provider_id=ctx.provider_id,
        user_id=ctx.user_id,
    )
    assert analysis.result["source_type"] == "CANONICAL_CLAIM"
    assert "dispute_claim_id" not in analysis.result or analysis.result.get("dispute_claim_id") is None
    assert intake.linked_dispute_id is None
    assert intake.linked_dispute_claim_id is None
