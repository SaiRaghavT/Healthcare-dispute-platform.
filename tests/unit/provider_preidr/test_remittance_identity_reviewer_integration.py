"""Focused tests for connecting persisted reviewer-approved associations to the remittance identity resolver.

Acceptance Criterion:
An approved payer/provider association must be reused on subsequent processing of the same
eligible remittance, while rejected or unverified mappings remain excluded from authoritative
financial evidence.
"""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient

from backend.app.core.human_auth import AuthPrincipal
from backend.app.modules.provider_preidr.api import app
from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceReviewerResolutionRecord,
)
from backend.app.modules.provider_preidr.schemas.reviewer_association import (
    AssociationDecisionSubmission,
)
from backend.app.modules.provider_preidr.services.remittance import (
    remittance_association_review_service as review_service,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity_resolution import (
    ReviewedOrganizationIdentifier,
    load_reviewed_organization_identifiers,
    resolve_party_identity,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    RawPartyCandidate,
)
from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import X12Segment


TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("22222222-2222-4222-8222-222222222222")
PAYER_AETNA = UUID("33333333-3333-4333-8333-333333333333")
PAYER_CIGNA = UUID("44444444-4444-4444-8444-444444444444")
PROVIDER_HOSPITAL = UUID("55555555-5555-4555-8555-555555555555")


def _party_candidate(role="PAYER", qualifier="XV", identifier="PAY-AETNA", name="Aetna Health"):
    entity = "PR" if role == "PAYER" else "PE"
    source = X12Segment(10, "N1", (entity, name, qualifier, identifier), f"N1*{entity}*...")
    return RawPartyCandidate(
        role_candidate=role,
        entity_identifier_code=entity,
        name_raw=name,
        identifier_qualifier=qualifier,
        identifier_raw=identifier,
        segment_ordinal=10,
        source_segment=source,
    )


def _reviewer_principal(user_id: UUID | None = None, email="reviewer@hospital.org"):
    return AuthPrincipal(
        user_id=user_id or uuid4(),
        email=email,
        display_name="Senior Reviewer",
        roles=frozenset({"PROVIDER_REVIEWER"}),
        permissions=frozenset({"remittance:review"}),
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_login_at=datetime.now(timezone.utc),
        token_family_id=uuid4(),
    )


class MockDb:
    def __init__(self, memberships=None, organizations=None, artifacts=None):
        self.memberships = memberships or {}
        self.organizations = organizations or {}
        self.artifacts = artifacts or {}
        self.records = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, obj):
        self.records.append(obj)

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
        if "app_auth_audit_event" in text_str or "AppAuthAuditEvent" in text_str:
            for item in self.records:
                if isinstance(item, AppAuthAuditEvent):
                    results.append(item)
        elif "RemittanceReviewerResolutionRecord" in text_str or "provider_preidr_remittance_resolution" in text_str:
            for item in self.records:
                if isinstance(item, RemittanceReviewerResolutionRecord):
                    results.append(item)
        elif "RemittanceAdjudicationRecord" in text_str or "provider_preidr_remittance_adjudication" in text_str:
            for item in self.records:
                if isinstance(item, RemittanceAdjudicationRecord):
                    results.append(item)
        else:
            for item in self.records:
                if isinstance(item, (AppAuthAuditEvent, RemittanceReviewerResolutionRecord)):
                    results.append(item)
        return SimpleNamespace(all=lambda: list(results))

    def scalar(self, statement):
        for item in self.records:
            if isinstance(item, RemittanceAdjudicationRecord):
                return item
        return None

    def execute(self, statement, params=None):
        params = params or {}
        text_str = str(statement)
        if "public.organization" in text_str:
            org_id = params.get("id")
            if org_id and org_id in self.organizations:
                org = self.organizations[org_id]
                return SimpleNamespace(
                    fetchone=lambda: (org["organization_id"], org["organization_type"]),
                    fetchall=lambda: [(org["organization_id"], org["organization_name"], org.get("tax_id"))],
                )
            return SimpleNamespace(fetchone=lambda: None, fetchall=lambda: [])

        if "user_organization" in text_str:
            uid = params.get("membership_user_id")
            oid = params.get("membership_organization_id")
            mem = self.memberships.get((uid, oid))
            if mem:
                return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: mem))
            return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: None))

        return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------


def test_approved_payer_mapping_persisted_and_reused_by_resolver():
    """An approved payer association decision is retrieved and reused on subsequent processing."""
    reviewer_user = uuid4()
    principal = _reviewer_principal(user_id=reviewer_user)
    artifact_id = uuid4()
    proposal_id = uuid4()

    db = MockDb(
        memberships={
            (reviewer_user, TENANT_A): {
                "user_organization_id": uuid4(),
                "user_id": reviewer_user,
                "organization_id": TENANT_A,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            PAYER_AETNA: {
                "organization_id": PAYER_AETNA,
                "organization_name": "Aetna Health Inc",
                "organization_type": "PAYER",
                "tax_id": "12-3456789",
            }
        },
    )

    # 1. Before review: load mappings -> empty
    initial_mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_A)
    assert len(initial_mappings) == 0

    party = _party_candidate(role="PAYER", qualifier="XV", identifier="PAY-AETNA")
    unresolved = resolve_party_identity(
        party, initial_mappings, organization_type="PAYER", tenant_provider_organization_id=TENANT_A
    )
    assert unresolved.status == "UNMATCHED"
    assert unresolved.organization_id is None

    # 2. Reviewer submits approval
    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(PAYER_AETNA),
        raw_identifier_qualifier="XV",
        raw_identifier="PAY-AETNA",
        notes="Confirmed payer entity via member portal.",
    )
    decision_resp = review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=submission,
    )
    assert decision_resp.decision == "APPROVED"
    assert decision_resp.target_id == str(PAYER_AETNA)

    # 3. Subsequent processing: load reviewed mappings for tenant
    reloaded_mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_A)
    assert len(reloaded_mappings) == 1
    mapping = reloaded_mappings[0]
    assert mapping.organization_id == PAYER_AETNA
    assert mapping.organization_type == "PAYER"
    assert mapping.identifier_qualifier == "XV"
    assert mapping.identifier == "PAY-AETNA"
    assert mapping.review_status == "APPROVED"
    assert mapping.reviewed_by == principal.email

    # 4. Resolve party identity using reloaded mappings
    resolved = resolve_party_identity(
        party, reloaded_mappings, organization_type="PAYER", tenant_provider_organization_id=TENANT_A
    )
    assert resolved.status == "MATCHED"
    assert resolved.organization_id == PAYER_AETNA
    assert resolved.reason == "EXACT_REVIEWED_IDENTIFIER_MATCH"
    assert resolved.mapping_status == "UNVERIFIED"
    assert resolved.canonical_evidence_eligible is False


def test_approved_provider_mapping_persisted_and_reused_by_resolver():
    """An approved provider/payee association decision is retrieved and reused on subsequent processing."""
    reviewer_user = uuid4()
    principal = _reviewer_principal(user_id=reviewer_user)
    artifact_id = uuid4()
    proposal_id = uuid4()

    db = MockDb(
        memberships={
            (reviewer_user, TENANT_A): {
                "user_organization_id": uuid4(),
                "user_id": reviewer_user,
                "organization_id": TENANT_A,
                "role_id": uuid4(),
                "role_name": "PROVIDER_REVIEWER",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            TENANT_A: {
                "organization_id": TENANT_A,
                "organization_name": "Metro General Hospital",
                "organization_type": "PROVIDER",
                "npi": "1992003004",
            }
        },
    )

    # 1. Reviewer approves provider mapping to tenant org
    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PROVIDER",
        decision="APPROVED",
        target_id=str(TENANT_A),
        raw_identifier_qualifier="XX",
        raw_identifier="NPI-1992003004",
        notes="Verified billing NPI.",
    )
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=submission,
    )

    # 2. Subsequent processing
    mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_A)
    assert len(mappings) == 1
    assert mappings[0].organization_type == "PROVIDER"
    assert mappings[0].identifier == "NPI-1992003004"

    payee_party = _party_candidate(role="PAYEE", qualifier="XX", identifier="NPI-1992003004", name="Metro General")
    resolved = resolve_party_identity(
        payee_party, mappings, organization_type="PROVIDER", tenant_provider_organization_id=TENANT_A
    )
    assert resolved.status == "MATCHED"
    assert resolved.organization_id == TENANT_A
    assert resolved.reason == "EXACT_REVIEWED_IDENTIFIER_MATCH"


def test_rejected_decision_never_becomes_approved_mapping():
    """Rejected association decision remains excluded from approved mappings and returns REVIEW_REQUIRED."""
    reviewer_user = uuid4()
    principal = _reviewer_principal(user_id=reviewer_user)
    artifact_id = uuid4()
    proposal_id = uuid4()

    db = MockDb(
        memberships={
            (reviewer_user, TENANT_A): {
                "user_organization_id": uuid4(),
                "user_id": reviewer_user,
                "organization_id": TENANT_A,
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
        raw_identifier_qualifier="XV",
        raw_identifier="UNKNOWN-PAYER",
        notes="Fraudulent or unverified payer claim.",
    )
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=submission,
    )

    # Subsequent processing
    mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_A)
    assert len(mappings) == 1
    assert mappings[0].review_status == "REJECTED"

    party = _party_candidate(role="PAYER", qualifier="XV", identifier="UNKNOWN-PAYER")
    result = resolve_party_identity(
        party, mappings, organization_type="PAYER", tenant_provider_organization_id=TENANT_A
    )
    # Never matched!
    assert result.status == "REVIEW_REQUIRED"
    assert result.reason == "IDENTIFIER_MAPPING_NOT_REVIEWED"
    assert result.organization_id is None
    assert result.canonical_evidence_eligible is False


def test_cross_tenant_isolation_on_identifier_resolution():
    """Approved mapping in Tenant A is never applied when resolving for Tenant B."""
    reviewer_user = uuid4()
    principal = _reviewer_principal(user_id=reviewer_user)
    artifact_id = uuid4()
    proposal_id = uuid4()

    db = MockDb(
        memberships={
            (reviewer_user, TENANT_A): {
                "user_organization_id": uuid4(),
                "user_id": reviewer_user,
                "organization_id": TENANT_A,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            PAYER_AETNA: {
                "organization_id": PAYER_AETNA,
                "organization_name": "Aetna Health",
                "organization_type": "PAYER",
            }
        },
    )

    # Approved for Tenant A
    submission = AssociationDecisionSubmission(
        proposal_id=proposal_id,
        artifact_id=artifact_id,
        association_type="PAYER",
        decision="APPROVED",
        target_id=str(PAYER_AETNA),
        raw_identifier_qualifier="XV",
        raw_identifier="PAY-AETNA",
    )
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=submission,
    )

    # Tenant B tries to load mappings -> empty
    tenant_b_mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_B)
    assert len(tenant_b_mappings) == 0

    # Even if Tenant A's mapping were somehow passed to Tenant B's resolver:
    tenant_a_mappings = load_reviewed_organization_identifiers(db, tenant_provider_organization_id=TENANT_A)
    party = _party_candidate(role="PAYER", qualifier="XV", identifier="PAY-AETNA")
    cross_tenant_res = resolve_party_identity(
        party, tenant_a_mappings, organization_type="PAYER", tenant_provider_organization_id=TENANT_B
    )
    assert cross_tenant_res.status == "REVIEW_REQUIRED"
    assert cross_tenant_res.reason == "IDENTIFIER_MAPPED_ONLY_OUTSIDE_TENANT"
    assert cross_tenant_res.organization_id is None


def test_ambiguous_mappings_fail_closed():
    """If multiple approved mappings exist for the same qualifier and ID, identity remains AMBIGUOUS."""
    mapping1 = ReviewedOrganizationIdentifier(
        mapping_id="map-1",
        organization_id=PAYER_AETNA,
        organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
        identifier_qualifier="XV",
        identifier="SHARED-ID",
        mapping_kind="AUTHORITATIVE",
        review_status="APPROVED",
        mapping_source="REVIEWER_DECISION",
        reviewed_by="reviewer-1",
        reviewed_at=datetime.now(timezone.utc),
    )
    mapping2 = ReviewedOrganizationIdentifier(
        mapping_id="map-2",
        organization_id=PAYER_CIGNA,  # different organization!
        organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
        identifier_qualifier="XV",
        identifier="SHARED-ID",
        mapping_kind="AUTHORITATIVE",
        review_status="APPROVED",
        mapping_source="REVIEWER_DECISION",
        reviewed_by="reviewer-2",
        reviewed_at=datetime.now(timezone.utc),
    )

    party = _party_candidate(role="PAYER", qualifier="XV", identifier="SHARED-ID")
    res = resolve_party_identity(
        party, [mapping1, mapping2], organization_type="PAYER", tenant_provider_organization_id=TENANT_A
    )
    assert res.status == "AMBIGUOUS"
    assert res.reason == "IDENTIFIER_RESOLVES_TO_MULTIPLE_ORGANIZATIONS"
    assert res.organization_id is None


def test_repeated_projection_idempotency_and_clp_svc_reuse(monkeypatch):
    """Subsequent projection retrieves approved CLP/SVC decisions idempotently without creating canonical evidence."""
    from backend.app.core import human_auth
    from backend.app.core.database import get_db
    from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import LocalProtectedArtifactStore

    reviewer_user = uuid4()
    principal = _reviewer_principal(user_id=reviewer_user)
    artifact_id = uuid4()
    payer_prop_id = uuid4()
    clp_prop_id = uuid4()
    svc_prop_id = uuid4()
    staged_claim_id = uuid4()

    db = MockDb(
        memberships={
            (reviewer_user, TENANT_A): {
                "user_organization_id": uuid4(),
                "user_id": reviewer_user,
                "organization_id": TENANT_A,
                "role_id": uuid4(),
                "role_name": "PROVIDER_ADMIN",
                "organization_type": "PROVIDER",
                "role_organization_type": "PROVIDER",
                "is_active": True,
            }
        },
        organizations={
            PAYER_AETNA: {
                "organization_id": PAYER_AETNA,
                "organization_name": "Aetna",
                "organization_type": "PAYER",
            },
            TENANT_A: {
                "organization_id": TENANT_A,
                "organization_name": "Hospital",
                "organization_type": "PROVIDER",
            },
        },
        artifacts={
            artifact_id: RemittanceArtifactRecord(
                artifact_id=artifact_id,
                storage_key="test-key",
                content_sha256="b" * 64,
                access_policy_id="test",
                retention_policy_id="test",
                uploaded_by_client_id="trusted-client",
            )
        },
    )

    # 1. Submit approved PAYER decision
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=AssociationDecisionSubmission(
            proposal_id=payer_prop_id,
            artifact_id=artifact_id,
            association_type="PAYER",
            decision="APPROVED",
            target_id=str(PAYER_AETNA),
            raw_identifier_qualifier="XV",
            raw_identifier="PAY-1",
        ),
    )

    # 2. Submit approved CLP decision
    monkeypatch.setattr(
        review_service,
        "resolve_staged_claim_owner",
        lambda _db, intake_id: TENANT_A,
    )
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=AssociationDecisionSubmission(
            proposal_id=clp_prop_id,
            artifact_id=artifact_id,
            association_type="CLP",
            decision="APPROVED",
            target_id=str(staged_claim_id),
            target_type="STAGED_CLAIM",
        ),
    )

    # 3. Submit approved SVC decision
    review_service.record_reviewer_association_decision(
        db,
        principal=principal,
        provider_organization_id=TENANT_A,
        submission=AssociationDecisionSubmission(
            proposal_id=svc_prop_id,
            artifact_id=artifact_id,
            association_type="SVC",
            decision="APPROVED",
            target_id="LINE-1",
            target_type="LINE_ITEM",
        ),
    )

    # Mock artifact store reading
    raw_x12 = (
        "ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260101*1200*^*00501*000000001*0*T*:~"
        "GS*HP*SENDER*RECEIVER*20260101*1200*1*X*005010X221A1~"
        "ST*835*0001*005010X221A1~BPR*I*100*C*CHK~"
        "N1*PR*Test Payer*XV*PAY-1~N1*PE*Test Provider*XX*NPI-1~"
        "CLP*PAT-1*1*100.00*80.00*20.00*CI*PAY-1~"
        "SVC*HC:99213*100.00*80.00~CAS*PR*1*20.00~SE*8*0001~"
        "GE*1*1~IEA*1*000000001~"
    ).encode()

    monkeypatch.setattr(
        LocalProtectedArtifactStore,
        "from_environment",
        classmethod(lambda cls, **_kwargs: SimpleNamespace(
            read=lambda _art, actor_id: raw_x12,
            exists=lambda _art: True,
        )),
    )

    monkeypatch.setenv("REMITTANCE_API_TOKEN", "test-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "trusted-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:review")

    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)

    try:
        # Run projection call 1
        res1 = client.get(
            f"/api/v1/provider-preidr/remittance-artifacts/{artifact_id}/projection",
            params={"provider_organization_id": str(TENANT_A)},
            headers={"Authorization": "Bearer test-token"},
        )
        assert res1.status_code == 200, res1.text
        data1 = res1.json()

        # Verify identity resolution reused approved payer!
        payer_ident = next(x for x in data1["identity_resolution"] if x["role_candidate"] == "PAYER")
        assert payer_ident["status"] == "MATCHED"
        assert payer_ident["organization_id"] == str(PAYER_AETNA)
        assert payer_ident["reason"] == "EXACT_REVIEWED_IDENTIFIER_MATCH"
        assert payer_ident["mapping_status"] == "UNVERIFIED"
        assert payer_ident["canonical_evidence_eligible"] is False

        # Verify authoritative financial evidence is NOT created
        assert data1["authoritative_evidence_created"] is False
        assert data1["semantic_mapping_status"] == "UNVERIFIED_PROJECTED"

        # Run projection call 2 (idempotency check)
        res2 = client.get(
            f"/api/v1/provider-preidr/remittance-artifacts/{artifact_id}/projection",
            params={"provider_organization_id": str(TENANT_A)},
            headers={"Authorization": "Bearer test-token"},
        )
        assert res2.status_code == 200
        data2 = res2.json()

        assert data1["identity_resolution"] == data2["identity_resolution"]
        assert data1["claim_associations"] == data2["claim_associations"]
        assert data1["service_line_associations"] == data2["service_line_associations"]
        assert data1["authoritative_evidence_created"] == data2["authoritative_evidence_created"]
    finally:
        app.dependency_overrides.clear()
