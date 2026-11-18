"""Unit tests for A02 remittance reviewer association workflow.

Verifies:
- Authorization & permission enforcement
- Tenant isolation (preventing cross-tenant decisions or associations)
- Pending proposal discovery without auto-approval
- Reviewer decision persistence (approved / rejected)
- Idempotency on duplicate submissions
- Rejection of conflicting decisions
- Prevention of unverified or invented identifiers
- Separation of reviewer approval from canonical evidence creation
- Preservation of rejected proposals for audit traceability
"""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.core.human_auth import AuthPrincipal
from backend.app.modules.provider_preidr.api import app
from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReviewerResolutionRecord,
)
from backend.app.modules.provider_preidr.repositories.organization_membership_repository import (
    OrganizationMembership,
)
from backend.app.modules.provider_preidr.schemas.reviewer_association import (
    AssociationDecisionSubmission,
)
from backend.app.modules.provider_preidr.services.remittance import (
    remittance_association_review_service as review_service,
)


def _sample_principal(
    user_id: UUID | None = None,
    email: str = "reviewer@provider.org",
    roles: frozenset[str] = frozenset({"PROVIDER_REVIEWER"}),
    permissions: frozenset[str] = frozenset({"remittance:review"}),
) -> AuthPrincipal:
    return AuthPrincipal(
        user_id=user_id or uuid4(),
        email=email,
        display_name="Provider Reviewer",
        roles=roles,
        permissions=permissions,
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_login_at=datetime.now(timezone.utc),
        token_family_id=uuid4(),
    )


class MockSession:
    """In-memory mock database session supporting scalars, execute, add, commit, rollback."""

    def __init__(self, memberships=None, organizations=None, claims=None, artifacts=None):
        self.memberships = memberships or {}
        self.organizations = organizations or {}
        self.claims = claims or {}
        self.artifacts = artifacts or {}
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def get(self, model, ident):
        if model == RemittanceArtifactRecord:
            return self.artifacts.get(ident)
        return None

    def scalars(self, statement):
        text_str = str(statement)
        results = []
        if "RemittanceAdjudicationRecord" in text_str or "provider_preidr_remittance_adjudication" in text_str:
            for item in self.added:
                if isinstance(item, RemittanceAdjudicationRecord):
                    results.append(item)
        elif "RemittanceReviewerResolutionRecord" in text_str or "provider_preidr_remittance_resolution" in text_str:
            for item in self.added:
                if isinstance(item, RemittanceReviewerResolutionRecord):
                    results.append(item)
        elif "app_auth_audit_event" in text_str or "AppAuthAuditEvent" in text_str:
            for item in self.added:
                if isinstance(item, AppAuthAuditEvent):
                    results.append(item)
        else:
            for item in self.added:
                if isinstance(item, (AppAuthAuditEvent, RemittanceReviewerResolutionRecord)):
                    results.append(item)
        return SimpleNamespace(all=lambda: list(results))

    def scalar(self, statement):
        for item in self.added:
            if isinstance(item, RemittanceAdjudicationRecord):
                return item
        return None

    def execute(self, statement, params=None):
        params = params or {}
        text_str = str(statement)
        # 1. Organization lookup
        if "public.organization" in text_str:
            org_id = params.get("id")
            if org_id and org_id in self.organizations:
                org = self.organizations[org_id]
                return SimpleNamespace(
                    fetchone=lambda: (org["organization_id"], org["organization_type"]),
                    fetchall=lambda: [(org["organization_id"], org["organization_name"], org.get("tax_id") or org.get("npi"))],
                )
            if "organization_type = 'PAYER'" in text_str:
                payers = [
                    (o["organization_id"], o["organization_name"], o.get("tax_id"))
                    for o in self.organizations.values()
                    if o["organization_type"] == "PAYER"
                ]
                return SimpleNamespace(fetchall=lambda: payers)
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        # 2. Membership lookup
        if "user_organization" in text_str or "organization_role" in text_str:
            uid = params.get("membership_user_id")
            oid = params.get("membership_organization_id")
            key = (uid, oid)
            mem = self.memberships.get(key)
            if mem:
                return SimpleNamespace(
                    mappings=lambda: SimpleNamespace(one_or_none=lambda: mem)
                )
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(one_or_none=lambda: None)
            )

        return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_unauthenticated_request_rejected():
    """Unauthenticated access to reviewer association endpoints returns 401."""
    client = TestClient(app)
    response = client.get(
        "/api/v1/provider-preidr/remittance-associations/pending",
        params={"provider_organization_id": str(uuid4())},
    )
    assert response.status_code == 401


def test_unauthorized_permission_rejected(monkeypatch):
    """User without remittance:review or analysis:execute permission is rejected with 403."""
    user_id = uuid4()
    org_id = uuid4()
    principal_no_perm = _sample_principal(
        user_id=user_id,
        permissions=frozenset({"claim:view"}),  # lacks remittance:review
        roles=frozenset({"PROVIDER_VIEWER"}),
    )

    db = MockSession()
    with pytest.raises(HTTPException) as exc:
        review_service.verify_reviewer_permission(principal_no_perm)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "INSUFFICIENT_PERMISSION"


def test_cross_tenant_reviewer_rejected(monkeypatch):
    """Reviewer who is not an active member of the target provider organization is rejected with 403."""
    user_id = uuid4()
    reviewer_org_id = uuid4()
    target_org_id = uuid4()  # different org!

    principal = _sample_principal(user_id=user_id)
    # Membership exists only for reviewer_org_id, not target_org_id
    db = MockSession(
        memberships={
            (user_id, reviewer_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": reviewer_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    with pytest.raises(HTTPException) as exc:
        review_service.verify_tenant_membership(db, user_id, target_org_id)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "CROSS_TENANT_FORBIDDEN"


def test_approve_payer_association_persisted(monkeypatch):
    """Authorized reviewer approves a proposed payer with an explicit verified payer organization."""
    user_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            payer_org_id: {
                "organization_id": payer_org_id,
                "organization_name": "Aetna Health",
                "organization_type": "PAYER",
                "tax_id": "12-3456789",
            }
        },
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(payer_org_id),
        target_type="PAYER_ORGANIZATION",
        notes="Verified against contract master.",
    )

    response = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    assert response.decision == "APPROVED"
    assert response.status == "APPROVED"
    assert response.reviewer_id == user_id
    assert response.reviewer_email == principal.email
    assert response.tenant_provider_organization_id == provider_org_id
    assert response.target_id == str(payer_org_id)
    assert response.canonical_evidence_created is False
    assert response.semantic_verification_status == "UNVERIFIED"
    assert db.commits == 1

    # Verify audit event added
    audit_events = [x for x in db.added if isinstance(x, AppAuthAuditEvent)]
    assert len(audit_events) == 1
    assert audit_events[0].user_id == user_id
    assert audit_events[0].organization_id == provider_org_id
    assert audit_events[0].event_type == "REMITTANCE_ASSOCIATION_DECIDED"


def test_reject_payer_association_preserved_for_traceability(monkeypatch):
    """Reviewer rejects a proposed association; decision is recorded as REJECTED with notes."""
    user_id = uuid4()
    provider_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="REJECTED",
        target_id=None,
        notes="Unrecognized payer entity; not authorized.",
    )

    response = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    assert response.decision == "REJECTED"
    assert response.status == "REJECTED"
    assert response.target_id is None
    assert response.notes == "Unrecognized payer entity; not authorized."
    assert response.canonical_evidence_created is False
    assert db.commits == 1


def test_idempotent_repeated_decision_submission(monkeypatch):
    """Submitting the exact same approval twice returns the existing record idempotently."""
    user_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            payer_org_id: {
                "organization_id": payer_org_id,
                "organization_name": "Cigna Health",
                "organization_type": "PAYER",
            }
        },
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(payer_org_id),
        notes="Initial approval",
    )

    resp1 = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    # Repeat exact same submission
    resp2 = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    assert resp1.decision_id == resp2.decision_id
    assert resp2.decision == "APPROVED"
    assert resp2.target_id == str(payer_org_id)


def test_conflicting_decision_rejected(monkeypatch):
    """Attempting to change an APPROVED proposal to REJECTED raises 409 Conflict."""
    user_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            payer_org_id: {
                "organization_id": payer_org_id,
                "organization_name": "United Healthcare",
                "organization_type": "PAYER",
            }
        },
    )

    submission1 = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(payer_org_id),
    )
    review_service.record_reviewer_association_decision(
        db, principal=principal, provider_organization_id=provider_org_id, submission=submission1
    )

    # Now attempt conflicting decision: REJECT
    submission_conflict = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="REJECTED",
        target_id=None,
    )

    with pytest.raises(HTTPException) as exc:
        review_service.record_reviewer_association_decision(
            db,
            principal=principal,
            provider_organization_id=provider_org_id,
            submission=submission_conflict,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "CONFLICTING_DECISION"


def test_invented_payer_organization_rejected(monkeypatch):
    """Attempting to approve a payer with a non-existent organization ID raises 422."""
    user_id = uuid4()
    provider_org_id = uuid4()
    fake_payer_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={},  # empty! fake_payer_id does not exist
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(fake_payer_id),
    )

    with pytest.raises(HTTPException) as exc:
        review_service.record_reviewer_association_decision(
            db, principal=principal, provider_organization_id=provider_org_id, submission=submission
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "INVALID_TARGET_ORGANIZATION"


def test_cross_tenant_provider_association_rejected(monkeypatch):
    """Attempting to associate a provider organization other than reviewer's tenant raises 403."""
    user_id = uuid4()
    provider_org_id = uuid4()
    other_provider_org_id = uuid4()  # different provider!
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            other_provider_org_id: {
                "organization_id": other_provider_org_id,
                "organization_name": "Other Hospital System",
                "organization_type": "PROVIDER",
            }
        },
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PROVIDER",
        decision="APPROVED",
        target_id=str(other_provider_org_id),
    )

    with pytest.raises(HTTPException) as exc:
        review_service.record_reviewer_association_decision(
            db, principal=principal, provider_organization_id=provider_org_id, submission=submission
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "CROSS_TENANT_PROVIDER_ORGANIZATION"


def test_cross_tenant_clp_claim_target_rejected(monkeypatch):
    """Attempting to match a CLP to a claim owned by another provider org raises 403."""
    user_id = uuid4()
    provider_org_id = uuid4()
    other_provider_org_id = uuid4()
    claim_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    # Claim owner resolves to other_provider_org_id
    monkeypatch.setattr(
        review_service,
        "resolve_staged_claim_owner",
        lambda _db, intake_id: other_provider_org_id,
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="CLP",
        decision="APPROVED",
        target_id=str(claim_id),
    )

    with pytest.raises(HTTPException) as exc:
        review_service.record_reviewer_association_decision(
            db, principal=principal, provider_organization_id=provider_org_id, submission=submission
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "TARGET_CLAIM_TENANT_MISMATCH"


def test_clp_approval_updates_adjudication_resolution_and_match_decision(monkeypatch):
    """Approving a CLP association persists RemittanceReviewerResolutionRecord and RemittanceMatchDecisionRecord."""
    user_id = uuid4()
    provider_org_id = uuid4()
    claim_id = uuid4()
    artifact_id = uuid4()
    batch_id = uuid4()
    adjudication_record_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    # Add dummy adjudication record to DB session
    adj_row = RemittanceAdjudicationRecord(
        record_id=adjudication_record_id,
        batch_id=batch_id,
        transaction_id=uuid4(),
        adjudication_id="ADJ-1",
        evidence_payload={},
    )
    db.add(adj_row)

    monkeypatch.setattr(
        review_service,
        "resolve_staged_claim_owner",
        lambda _db, intake_id: provider_org_id,
    )

    resolution_calls = []
    match_calls = []
    monkeypatch.setattr(
        review_service,
        "append_reviewer_resolution",
        lambda db, **kwargs: resolution_calls.append(kwargs),
    )
    monkeypatch.setattr(
        review_service,
        "append_match_decision",
        lambda db, **kwargs: match_calls.append(kwargs),
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="CLP",
        decision="APPROVED",
        target_id=str(claim_id),
    )

    response = review_service.record_reviewer_association_decision(
        db, principal=principal, provider_organization_id=provider_org_id, submission=submission
    )

    assert response.decision == "APPROVED"
    assert len(resolution_calls) == 1
    assert resolution_calls[0]["adjudication_record_id"] == adjudication_record_id
    assert len(match_calls) == 1
    assert match_calls[0]["status"] == "MATCHED"
    assert match_calls[0]["adjudication_record_id"] == adjudication_record_id
    assert response.canonical_evidence_created is False
    assert response.semantic_verification_status == "UNVERIFIED"


def test_api_route_integration_with_auth(monkeypatch):
    """End-to-end route check through FastAPI TestClient."""
    from backend.app.core import human_auth
    from backend.app.core.database import get_db

    user_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    fake_db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            payer_org_id: {
                "organization_id": payer_org_id,
                "organization_name": "Blue Cross Blue Shield",
                "organization_type": "PAYER",
            }
        },
    )

    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[human_auth.get_current_principal] = lambda: principal

    client = TestClient(app)
    try:
        # 1. Submit decision
        payload = {
            "proposal_id": str(proposal_id),
            "artifact_id": str(artifact_id),
            "association_type": "PAYER",
            "decision": "APPROVED",
            "target_id": str(payer_org_id),
            "notes": "Verified via TestClient.",
        }
        res = client.post(
            f"/api/v1/provider-preidr/remittance-associations/{proposal_id}/decision",
            params={"provider_organization_id": str(provider_org_id)},
            json=payload,
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["decision"] == "APPROVED"
        assert data["target_id"] == str(payer_org_id)
        assert data["canonical_evidence_created"] is False
        assert data["semantic_verification_status"] == "UNVERIFIED"

        # 2. Query decisions list
        dec_res = client.get(
            "/api/v1/provider-preidr/remittance-associations/decisions",
            params={"provider_organization_id": str(provider_org_id)},
        )
        assert dec_res.status_code == 200
        dec_data = dec_res.json()
        assert dec_data["total"] >= 1
        assert any(d["proposal_id"] == str(proposal_id) for d in dec_data["items"])

        # 3. Repeat submission idempotently
        repeat_res = client.post(
            f"/api/v1/provider-preidr/remittance-associations/{proposal_id}/decision",
            params={"provider_organization_id": str(provider_org_id)},
            json=payload,
        )
        assert repeat_res.status_code == 200
        assert repeat_res.json()["decision_id"] == data["decision_id"]

        # 4. Conflicting submission rejected
        conflict_payload = {
            "proposal_id": str(proposal_id),
            "artifact_id": str(artifact_id),
            "association_type": "PAYER",
            "decision": "REJECTED",
        }
        conflict_res = client.post(
            f"/api/v1/provider-preidr/remittance-associations/{proposal_id}/decision",
            params={"provider_organization_id": str(provider_org_id)},
            json=conflict_payload,
        )
        assert conflict_res.status_code == 409
        assert conflict_res.json()["detail"]["code"] == "CONFLICTING_DECISION"
    finally:
        app.dependency_overrides.clear()


def test_svc_service_line_association_approval(monkeypatch):
    """Reviewer approves an SVC service line association to original line item."""
    user_id = uuid4()
    provider_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()
    line_item_id = "LINE-ITEM-99213"

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="SVC",
        decision="APPROVED",
        target_id=line_item_id,
        target_type="LINE_ITEM",
        notes="Matched to office visit line 1.",
    )

    response = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    assert response.decision == "APPROVED"
    assert response.association_type == "SVC"
    assert response.target_id == line_item_id
    assert response.canonical_evidence_created is False
    assert response.semantic_verification_status == "UNVERIFIED"
    assert db.commits == 1


def test_canonical_claim_association_approval(monkeypatch):
    """Reviewer approves a CLP association to a canonical dispute claim owned by same provider."""
    user_id = uuid4()
    provider_org_id = uuid4()
    dispute_claim_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        }
    )

    monkeypatch.setattr(
        review_service,
        "resolve_staged_claim_owner",
        lambda _db, intake_id: (_ for _ in ()).throw(LookupError("Not staged")),
    )
    monkeypatch.setattr(
        review_service,
        "resolve_canonical_claim_owner",
        lambda _db, dispute_claim_id: provider_org_id,
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="CLP",
        decision="APPROVED",
        target_id=str(dispute_claim_id),
        target_type="CANONICAL_CLAIM",
        notes="Matched to canonical dispute claim.",
    )

    response = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    assert response.decision == "APPROVED"
    assert response.target_type == "CANONICAL_CLAIM"
    assert response.target_id == str(dispute_claim_id)
    assert response.canonical_evidence_created is False
    assert response.semantic_verification_status == "UNVERIFIED"


def test_reviewer_approval_does_not_create_canonical_financial_evidence_or_bypass_a03(monkeypatch):
    """Verifies invariant: reviewer approval does NOT produce canonical evidence or bypass A03."""
    user_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    artifact_id = uuid4()
    proposal_id = uuid4()

    principal = _sample_principal(user_id=user_id)
    db = MockSession(
        memberships={
            (user_id, provider_org_id): {
                "user_organization_id": uuid4(),
                "user_id": user_id,
                "organization_id": provider_org_id,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            payer_org_id: {
                "organization_id": payer_org_id,
                "organization_name": "Humana",
                "organization_type": "PAYER",
            }
        },
    )

    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(payer_org_id),
    )

    decision = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=provider_org_id,
        submission=submission,
    )

    # Invariants
    assert decision.canonical_evidence_created is False
    assert decision.semantic_verification_status == "UNVERIFIED"

    # Verify that in A02 accepted remittance snapshot, only verified evidence is included
    from backend.app.modules.provider_preidr.api.remittance import accepted_remittance_snapshot
    snapshot = accepted_remittance_snapshot(db, "CANONICAL", uuid4())
    # No accepted evidence is automatically synthesized into the snapshot by association review alone
    assert snapshot["accepted_remittance_adjudications"] == []

