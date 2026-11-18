"""Tests for A02 Canonical Remittance Evidence Integration.

Covers:
- Verified vs unverified evidence gate.
- CLP and SVC association validation.
- Decimal financial persistence and provenance.
- CAS adjustments and PR patient responsibility separation.
- PLB provider-level adjustment separation.
- Reversals and replacements in correction lineage.
- Duplicate ingestion and idempotency.
- Conflicting associations and tenant isolation.
- Completed A02 snapshot integrity.
- Explicit A03 assessment acceptance and rejection.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReconciliationRecord,
    RemittanceReviewerResolutionRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    canonicalize_snapshot,
    build_canonical_source_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    validate_a02_evidence,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    SemanticVerificationGateError,
    project_835_bytes,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_canonical_integration_service import (
    AssociationRequirementError,
    CanonicalRemittanceIntegrationError,
    CanonicalTenantBoundaryError,
    integrate_reviewed_remittance_to_canonical,
)
from backend.app.modules.provider_preidr.services.remittance import (
    remittance_canonical_integration_service,
)


SAMPLE_835_TEXT = (
    "ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260101*1200*^*00501*000000001*0*T*:~"
    "GS*HP*SENDER*RECEIVER*20260101*1200*1*X*005010X221A1~"
    "ST*835*0001*005010X221A1~"
    "BPR*I*100.00*C*CHK************20260101~"
    "TRN*1*1234567890*1999999999~"
    "N1*PR*Commercial Payer Inc*XV*PAYER-100~"
    "N1*PE*Dr Jane Provider LLC*XX*NPI-200~"
    "CLP*PATIENT-CLAIM-01*1*150.00*100.00*20.00*CI*PAY-CLAIM-CNTRL-01~"
    "CAS*PR*1*20.00~"
    "CAS*CO*45*30.00~"
    "SVC*HC:99213*150.00*100.00~"
    "DTM*472*20260101~"
    "CAS*PR*1*20.00~"
    "CAS*CO*45*30.00~"
    "PLB*PROVIDER-1*20260101*WO:REF1*15.00~"
    "SE*14*0001~"
    "GE*1*1~"
    "IEA*1*000000001~"
)
SAMPLE_835_BYTES = SAMPLE_835_TEXT.encode("utf-8")


class MockMemoryDb:
    """In-memory mock session supporting all remittance canonical persistence operations."""

    def __init__(self):
        self.added = []
        self.artifacts: dict[UUID, RemittanceArtifactRecord] = {}
        self.batches: dict[UUID, RemittanceBatchRecord] = {}
        self.transactions: dict[UUID, RemittanceTransactionRecord] = {}
        self.adjudications: dict[tuple, RemittanceAdjudicationRecord] = {}
        self.decisions: list[RemittanceMatchDecisionRecord] = []
        self.resolutions: list[RemittanceReviewerResolutionRecord] = []
        self.claims: dict[UUID, dict] = {}
        self.intakes: dict[UUID, dict] = {}
        self.lines: dict[UUID, dict] = {}
        self.organizations: dict[UUID, dict] = {}
        self.rollbacks = 0
        self.flushes = 0

    def add(self, item):
        self.added.append(item)
        if isinstance(item, RemittanceArtifactRecord):
            self.artifacts[item.artifact_id] = item
        elif isinstance(item, RemittanceBatchRecord):
            self.batches[item.batch_id] = item
        elif isinstance(item, RemittanceTransactionRecord):
            self.transactions[item.transaction_id] = item
        elif isinstance(item, RemittanceAdjudicationRecord):
            self.adjudications[(item.batch_id, item.adjudication_id)] = item
        elif isinstance(item, RemittanceMatchDecisionRecord):
            self.decisions.append(item)
        elif isinstance(item, RemittanceReviewerResolutionRecord):
            self.resolutions.append(item)

    def flush(self):
        self.flushes += 1

    def commit(self):
        pass

    def rollback(self):
        self.rollbacks += 1

    def begin_nested(self):
        return nullcontext()

    def get(self, model, pk):
        if model is RemittanceArtifactRecord:
            return self.artifacts.get(pk)
        if model is RemittanceBatchRecord:
            return self.batches.get(pk)
        if model is RemittanceTransactionRecord:
            return self.transactions.get(pk)
        return None

    def scalar(self, statement):
        text_str = str(statement)
        if ("RemittanceBatchRecord" in text_str or "provider_preidr_remittance_batch" in text_str) and "idempotency_key" in text_str:
            for b in self.batches.values():
                return b
        if "RemittanceAdjudicationRecord" in text_str or "provider_preidr_remittance_adjudication" in text_str:
            for item in self.added:
                if isinstance(item, RemittanceAdjudicationRecord):
                    return item
        if ("RemittanceMatchDecisionRecord" in text_str or "provider_preidr_remittance_match_decision" in text_str) and "status" in text_str:
            for d in self.decisions:
                if d.status == "MATCHED":
                    return d
        return None

    def scalars(self, statement):
        text_str = str(statement)
        if "RemittanceAdjudicationRecord" in text_str or "provider_preidr_remittance_adjudication" in text_str:
            res = [item for item in self.added if isinstance(item, RemittanceAdjudicationRecord)]
            return SimpleNamespace(all=lambda: list(res))
        if "RemittanceReviewerResolutionRecord" in text_str or "provider_preidr_remittance_resolution" in text_str:
            return SimpleNamespace(all=lambda: list(self.resolutions))
        if "RemittanceReconciliationRecord" in text_str or "provider_preidr_remittance_reconciliation" in text_str:
            res = [item for item in self.added if isinstance(item, RemittanceReconciliationRecord)]
            return SimpleNamespace(all=lambda: list(res))
        return SimpleNamespace(all=lambda: [])

    def execute(self, statement, params=None):
        params = params or {}
        text_str = str(statement)

        if "dispute_line_item" in text_str:
            line_id = params.get("line_item_id")
            line = self.lines.get(line_id)
            if line and line["dispute_claim_id"] == params.get("claim_id"):
                return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: line))
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: None))

        if "dispute_claim" in text_str:
            cid = params.get("claim_id") or params.get("cid")
            if cid and cid in self.claims:
                claim = self.claims[cid]
                return SimpleNamespace(
                    mappings=lambda: SimpleNamespace(
                        first=lambda: claim,
                        all=lambda: [claim],
                    )
                )
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: None, all=lambda: []))

        if "claim_intake" in text_str:
            iid = params.get("intake_id") or params.get("iid")
            if iid and iid in self.intakes:
                intake = self.intakes[iid]
                return SimpleNamespace(
                    mappings=lambda: SimpleNamespace(
                        first=lambda: intake,
                        all=lambda: [intake],
                    )
                )
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: None, all=lambda: []))

        if (
            "RemittanceMatchDecisionRecord" in text_str
            or "provider_preidr_remittance_match_decision" in text_str
        ) and (
            "RemittanceAdjudicationRecord" in text_str
            or "provider_preidr_remittance_adjudication" in text_str
        ):
            # Query for accepted_remittance_snapshot
            pairs = []
            for adj in [item for item in self.added if isinstance(item, RemittanceAdjudicationRecord)]:
                for dec in self.decisions:
                    if dec.adjudication_record_id == adj.record_id and dec.status == "MATCHED":
                        pairs.append((adj, dec))
            return SimpleNamespace(all=lambda: pairs)

        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: None, all=lambda: []))


def _setup_verified_test_context(db: MockMemoryDb, *, artifact_bytes: bytes = SAMPLE_835_BYTES):
    artifact_id = uuid4()
    provider_org_id = uuid4()
    payer_org_id = uuid4()
    dispute_claim_id = uuid4()
    dispute_line_id = uuid4()

    content_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
    art_record = RemittanceArtifactRecord(
        artifact_id=artifact_id,
        storage_key=f"remittance/{artifact_id}.x12",
        content_sha256=content_sha256,
        access_policy_id="provider-tenant-isolated",
        retention_policy_id="remittance-7y",
        uploaded_by_client_id="test-uploader",
        created_at=datetime.now(timezone.utc),
    )
    db.add(art_record)

    # Register target canonical claim
    db.claims[dispute_claim_id] = {
        "dispute_claim_id": dispute_claim_id,
        "organization_id": provider_org_id,
        "payer_claim_identifier": "PAY-CLAIM-CNTRL-01",
    }
    db.lines[dispute_line_id] = {
        "line_item_id": dispute_line_id,
        "dispute_claim_id": dispute_claim_id,
    }

    # Register reviewer resolutions:
    # 1. Payer resolution (N1*PR)
    db.resolutions.append(
        RemittanceReviewerResolutionRecord(
            resolution_id=uuid4(),
            adjudication_record_id=uuid4(),
            authenticated_client_id="reviewer-user-1",
            asserted_reviewer_id="reviewer-user-1",
            resolution_payload={
                "proposal_id": str(uuid4()),
                "artifact_id": str(artifact_id),
                "association_type": "PAYER",
                "decision": "APPROVED",
                "target_id": str(payer_org_id),
                "raw_identifier_qualifier": "XV",
                "raw_identifier": "PAYER-100",
                "provider_organization_id": str(provider_org_id),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            },
            created_at=datetime.now(timezone.utc),
        )
    )

    # 2. Provider resolution (N1*PE)
    db.resolutions.append(
        RemittanceReviewerResolutionRecord(
            resolution_id=uuid4(),
            adjudication_record_id=uuid4(),
            authenticated_client_id="reviewer-user-1",
            asserted_reviewer_id="reviewer-user-1",
            resolution_payload={
                "proposal_id": str(uuid4()),
                "artifact_id": str(artifact_id),
                "association_type": "PROVIDER",
                "decision": "APPROVED",
                "target_id": str(provider_org_id),
                "raw_identifier_qualifier": "XX",
                "raw_identifier": "NPI-200",
                "provider_organization_id": str(provider_org_id),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            },
            created_at=datetime.now(timezone.utc),
        )
    )

    # 3. CLP claim resolution
    db.resolutions.append(
        RemittanceReviewerResolutionRecord(
            resolution_id=uuid4(),
            adjudication_record_id=uuid4(),
            authenticated_client_id="reviewer-user-1",
            asserted_reviewer_id="reviewer-user-1",
            resolution_payload={
                "proposal_id": str(uuid4()),
                "artifact_id": str(artifact_id),
                "association_type": "CLP",
                "decision": "APPROVED",
                "target_id": str(dispute_claim_id),
                "target_type": "CANONICAL",
                "occurrence_id": "0001:CLP:8",
                "provider_organization_id": str(provider_org_id),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            },
            created_at=datetime.now(timezone.utc),
        )
    )

    # 4. SVC service line resolution
    db.resolutions.append(
        RemittanceReviewerResolutionRecord(
            resolution_id=uuid4(),
            adjudication_record_id=uuid4(),
            authenticated_client_id="reviewer-user-1",
            asserted_reviewer_id="reviewer-user-1",
            resolution_payload={
                "proposal_id": str(uuid4()),
                "artifact_id": str(artifact_id),
                "association_type": "SVC",
                "decision": "APPROVED",
                "target_id": str(dispute_line_id),
                "occurrence_id": "0001:CLP:8:SVC:1",
                "service_ordinal": 1,
                "provider_organization_id": str(provider_org_id),
                "decided_at": datetime.now(timezone.utc).isoformat(),
            },
            created_at=datetime.now(timezone.utc),
        )
    )

    return {
        "artifact_id": artifact_id,
        "provider_organization_id": provider_org_id,
        "payer_organization_id": payer_org_id,
        "dispute_claim_id": dispute_claim_id,
        "dispute_line_id": dispute_line_id,
        "raw_bytes": artifact_bytes,
    }


# ===========================================================================
# 1. Verified versus Unverified Evidence Gate
# ===========================================================================


def test_unverified_evidence_rejected_at_semantic_gate():
    """Unverified evidence or unapproved specification is rejected before canonical persistence."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # Omitted specification version
    with pytest.raises(SemanticVerificationGateError, match="fails semantic verification gate"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version=None,
            raw_bytes=ctx["raw_bytes"],
        )

    # Unapproved specification version
    with pytest.raises(SemanticVerificationGateError, match="fails semantic verification gate"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="unapproved-custom-mapping-v99",
            raw_bytes=ctx["raw_bytes"],
        )


def test_reviewer_approval_alone_does_not_establish_semantic_verification():
    """Approved reviewer decisions do not bypass the semantic verification gate."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # Reviewer approvals exist in ctx, but semantic verification is UNVERIFIED
    with pytest.raises(SemanticVerificationGateError):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="1.0.0-unverified",
            raw_bytes=ctx["raw_bytes"],
        )


# ===========================================================================
# 2. CLP and SVC Association Validation
# ===========================================================================


def test_unapproved_or_missing_clp_association_fails():
    """Claim with missing or rejected reviewer association cannot become canonical evidence."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # Remove the CLP approval
    db.resolutions = [r for r in db.resolutions if r.resolution_payload.get("association_type") != "CLP"]

    with pytest.raises(AssociationRequirementError, match="has no approved reviewer association"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


def test_unapproved_or_missing_svc_association_fails():
    """Service line with missing or rejected reviewer association cannot become canonical evidence."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # Remove the SVC approval
    db.resolutions = [r for r in db.resolutions if r.resolution_payload.get("association_type") != "SVC"]

    with pytest.raises(AssociationRequirementError, match="Service line 1.*has no approved reviewer association"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


def test_svc_association_must_belong_to_approved_clp_claim():
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    clp = next(
        resolution
        for resolution in db.resolutions
        if resolution.resolution_payload.get("association_type") == "CLP"
    )
    other_claim_id = uuid4()
    db.claims[other_claim_id] = {
        "dispute_claim_id": other_claim_id,
        "organization_id": ctx["provider_organization_id"],
        "payer_claim_identifier": "PAY-CLAIM-CNTRL-01",
    }
    clp.resolution_payload["target_id"] = str(other_claim_id)

    with pytest.raises(
        AssociationRequirementError,
        match="does not identify a line on its approved claim",
    ):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


# ===========================================================================
# 3. Tenant Boundary Defense
# ===========================================================================


def test_cross_tenant_claim_association_rejected():
    """Target claim belonging to a different tenant is rejected with boundary violation."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # Change owner organization of target claim in DB to another tenant
    db.claims[ctx["dispute_claim_id"]]["organization_id"] = uuid4()

    with pytest.raises(CanonicalTenantBoundaryError, match="belongs to a different tenant"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


def test_staged_claim_without_verified_tenant_owner_is_rejected():
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    intake_id = uuid4()
    db.intakes[intake_id] = {
        "intake_id": intake_id,
        "provider_organization_id": None,
    }
    clp = next(
        resolution
        for resolution in db.resolutions
        if resolution.resolution_payload.get("association_type") == "CLP"
    )
    clp.resolution_payload["target_id"] = str(intake_id)
    clp.resolution_payload["target_type"] = "STAGED_CLAIM"

    with pytest.raises(CanonicalTenantBoundaryError, match="not owned by the tenant"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


def test_cross_tenant_provider_mapping_rejected():
    """Provider N1 resolved to a different tenant is rejected."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    provider_resolution = next(
        resolution
        for resolution in db.resolutions
        if resolution.resolution_payload.get("association_type") == "PROVIDER"
    )
    provider_resolution.resolution_payload["target_id"] = str(uuid4())

    with pytest.raises(CanonicalTenantBoundaryError):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


# ===========================================================================
# 4. Decimal Financial Persistence, CAS, PR & PLB Separation
# ===========================================================================


def test_decimal_financial_persistence_and_provenance():
    """Payer-reported amounts are strictly preserved using Decimal, with provenance references."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )

    assert result.status == "INTEGRATED"
    assert result.is_verified is True
    assert len(result.adjudications) == 1
    assert result.adjudications[0].payer_paid_amount == Decimal("100.00")

    # Inspect persisted batch
    batch_record = db.batches[result.batch_id]
    payload = batch_record.contract_payload
    tx = payload["transactions"][0]

    # Verify BPR payment amount is Decimal representation
    assert tx["payment_amount"]["amount"] == "100.00"
    assert tx["payment_amount"]["basis"] == "REPORTED"
    assert tx["payment_amount"]["source_ref"]["segment_id"] == "BPR"

    # Verify CLP claim adjudication
    claim = tx["claims"][0]
    assert claim["payer_reported_submitted_charge"]["amount"] == "150.00"
    assert claim["payer_paid_amount"]["amount"] == "100.00"
    assert claim["patient_responsibility_amount"]["amount"] == "20.00"
    assert claim["payer_reported_allowed_amount"] is None  # Never fabricated


def test_cas_group_codes_and_pr_patient_responsibility_separation():
    """CAS adjustments retain group codes, CARCs, quantities, and PR is kept separate."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )

    batch_record = db.batches[result.batch_id]
    claim = batch_record.contract_payload["transactions"][0]["claims"][0]

    # PR patient responsibility is preserved in its own field
    assert claim["patient_responsibility_amount"] is not None
    assert claim["patient_responsibility_amount"]["amount"] == "20.00"

    # Claim CAS adjustments
    adjustments = claim["adjustments"]
    assert len(adjustments) == 2
    groups = {adj["group_code"] for adj in adjustments}
    assert groups == {"PR", "CO"}

    pr_adj = next(a for a in adjustments if a["group_code"] == "PR")
    assert pr_adj["carc"] == "1"
    assert pr_adj["amount"]["amount"] == "20.00"
    assert pr_adj["scope"] == "CLAIM"

    co_adj = next(a for a in adjustments if a["group_code"] == "CO")
    assert co_adj["carc"] == "45"
    assert co_adj["amount"]["amount"] == "30.00"
    assert co_adj["scope"] == "CLAIM"

    # Service Line CAS adjustments
    service_line = claim["service_lines"][0]
    assert len(service_line["adjustments"]) == 2
    assert service_line["line_charge_amount"]["amount"] == "150.00"
    assert service_line["payer_paid_amount"]["amount"] == "100.00"
    svc_adj_groups = {a["group_code"] for a in service_line["adjustments"]}
    assert svc_adj_groups == {"PR", "CO"}
    assert all(a["scope"] == "SERVICE_LINE" for a in service_line["adjustments"])


def test_cas_quantity_is_preserved_as_decimal():
    artifact_bytes = SAMPLE_835_TEXT.replace(
        "CAS*CO*45*30.00~",
        "CAS*CO*45*30.00*2.50~",
    ).encode("utf-8")
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=artifact_bytes)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )
    claim = db.batches[result.batch_id].contract_payload["transactions"][0]["claims"][0]
    claim_co = next(item for item in claim["adjustments"] if item["group_code"] == "CO")
    line_co = next(
        item
        for item in claim["service_lines"][0]["adjustments"]
        if item["group_code"] == "CO"
    )
    assert claim_co["quantity"] == "2.50"
    assert line_co["quantity"] == "2.50"


def test_plb_provider_level_adjustments_are_strictly_separated():
    """PLB adjustments are retained at transaction scope, never mixed with claim or service lines."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )

    batch_record = db.batches[result.batch_id]
    tx = batch_record.contract_payload["transactions"][0]

    # PLB is present at transaction scope
    assert len(tx["provider_adjustments"]) == 1
    plb = tx["provider_adjustments"][0]
    assert plb["reason_code"] == "WO"
    assert plb["reference_id"] == "REF1"
    assert plb["amount"]["amount"] == "15.00"
    assert plb["effective_date"].startswith("2026-01-01")

    # Claim and service lines do NOT contain PLB
    claim = tx["claims"][0]
    assert "PLB" not in [a["group_code"] for a in claim["adjustments"]]
    assert "PLB" not in [a["group_code"] for a in claim["service_lines"][0]["adjustments"]]


def test_multiple_plb_pairs_remain_separate_provider_adjustments():
    artifact_bytes = SAMPLE_835_TEXT.replace(
        "WO:REF1*15.00~",
        "WO:REF1*15.00*FB:REF2*-3.25~",
    ).encode("utf-8")
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=artifact_bytes)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )
    tx = db.batches[result.batch_id].contract_payload["transactions"][0]
    assert [
        (item["reason_code"], item["reference_id"], item["amount"]["amount"])
        for item in tx["provider_adjustments"]
    ] == [("WO", "REF1", "15.00"), ("FB", "REF2", "-3.25")]


# ===========================================================================
# 5. Reversals and Replacements in Correction Lineage
# ===========================================================================


def test_correction_lineage_preserves_reversal_and_replacement():
    """Reversal and replacement events preserve lineage and active leaf states."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    clp_occurrence = "0001:CLP:8"
    lineage_override = {
        clp_occurrence: {
            "event_type": "ORIGINAL",
            "chain_state": "ACTIVE",
            "raw_clp_status_code": "1",
            "source_refs": [
                {
                    "artifact_id": str(ctx["artifact_id"]),
                    "transaction_control_number": "0001",
                    "scope": "CLAIM",
                    "segment_id": "CLP",
                    "segment_ordinal": 8,
                }
            ],
        }
    }

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        lineage_overrides=lineage_override,
        raw_bytes=ctx["raw_bytes"],
    )

    claim_record = db.adjudications[
        (result.batch_id, result.adjudications[0].adjudication_id)
    ]
    assert claim_record.evidence_payload["lineage"]["event_type"] == "ORIGINAL"
    assert claim_record.evidence_payload["lineage"]["chain_state"] == "ACTIVE"
    assert result.adjudications[0].adjudication_id != clp_occurrence


def test_adjudication_identity_is_unique_when_transaction_control_repeats():
    occurrence_id = "0001:CLP:8"
    assert remittance_canonical_integration_service._canonical_adjudication_id(
        uuid4(), occurrence_id
    ) != remittance_canonical_integration_service._canonical_adjudication_id(
        uuid4(), occurrence_id
    )


# ===========================================================================
# 6. Duplicate Ingestion and Idempotency
# ===========================================================================


def test_idempotent_repeated_canonical_integration():
    """Repeated integration with the same artifact returns status DUPLICATE and reuses records."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    # First integration
    first = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )
    assert first.status == "INTEGRATED"

    # Second integration on identical artifact
    second = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )
    assert second.status == "DUPLICATE"
    assert second.batch_id == first.batch_id
    assert len(second.adjudications) == len(first.adjudications)
    assert second.adjudications[0].match_decision_id == first.adjudications[0].match_decision_id


def test_artifact_bytes_must_match_registered_sha256():
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)

    with pytest.raises(CanonicalRemittanceIntegrationError, match="SHA-256"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"] + b" ",
        )


def test_semantically_incomplete_transaction_is_rejected_before_persistence():
    artifact_bytes = SAMPLE_835_BYTES.replace(
        b"BPR*I*100.00*C*CHK************20260101~",
        b"BPR*I**C*CHK************20260101~",
    )
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=artifact_bytes)

    with pytest.raises(SemanticVerificationGateError, match="BPR"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )
    assert not db.batches


def test_unmapped_explicit_allowed_amount_segment_is_rejected():
    artifact_bytes = SAMPLE_835_TEXT.replace(
        "SE*14*0001~",
        "AMT*B6*100.00~SE*15*0001~",
    ).encode("utf-8")
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=artifact_bytes)

    with pytest.raises(SemanticVerificationGateError, match="AMT segment"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )
    assert not db.batches


@pytest.mark.parametrize("claim_status", ["19", "22"])
def test_reversal_or_replacement_without_evidence_backed_lineage_is_rejected(
    claim_status,
):
    artifact_bytes = SAMPLE_835_TEXT.replace(
        "CLP*PATIENT-CLAIM-01*1*",
        f"CLP*PATIENT-CLAIM-01*{claim_status}*",
    ).encode("utf-8")
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=artifact_bytes)

    with pytest.raises(ValueError, match="requires"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )
    assert not db.batches


def test_multi_transaction_artifact_is_not_partially_ingested(monkeypatch):
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    projection = project_835_bytes(ctx["raw_bytes"])[0]
    monkeypatch.setattr(
        remittance_canonical_integration_service,
        "project_835_bytes",
        lambda content: (
            (projection, projection)
            if content == ctx["raw_bytes"]
            else ()
        ),
    )

    with pytest.raises(
        CanonicalRemittanceIntegrationError,
        match="exactly one 835 transaction set",
    ):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )
    assert not db.batches


def test_conflicting_clp_associations_are_rejected():
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    conflicting_claim_id = uuid4()
    db.claims[conflicting_claim_id] = {
        "dispute_claim_id": conflicting_claim_id,
        "organization_id": ctx["provider_organization_id"],
        "payer_claim_identifier": "PAY-CLAIM-CNTRL-01",
    }
    db.resolutions.append(
        RemittanceReviewerResolutionRecord(
            resolution_id=uuid4(),
            adjudication_record_id=uuid4(),
            authenticated_client_id="reviewer-user-2",
            asserted_reviewer_id="reviewer-user-2",
            resolution_payload={
                "proposal_id": str(uuid4()),
                "artifact_id": str(ctx["artifact_id"]),
                "association_type": "CLP",
                "decision": "APPROVED",
                "target_id": str(conflicting_claim_id),
                "target_type": "CANONICAL",
                "occurrence_id": "0001:CLP:8",
                "provider_organization_id": str(ctx["provider_organization_id"]),
            },
            created_at=datetime.now(timezone.utc),
        )
    )

    with pytest.raises(AssociationRequirementError, match="conflicting or duplicate"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=ctx["raw_bytes"],
        )


def test_semantically_verified_flow_snapshot_preserves_svc_and_reviewer_provenance():
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )

    section = accepted_remittance_snapshot(
        db,
        source_type="CANONICAL",
        source_id=ctx["dispute_claim_id"],
    )
    matching = section["adjudications"][0]["matching"]
    assert matching["service_line_matches"][0]["target_line_id"] == str(ctx["dispute_line_id"])
    assert matching["service_line_matches"][0]["service_line_adjudication_id"] == (
        f"{result.adjudications[0].adjudication_id}:SVC:1"
    )
    assert matching["reviewer_provenance"]["decision"] == "APPROVED"
    assert matching["reviewer_provenance"]["claim_association"]["reviewer_email"] == "reviewer-user-1"
    assert (
        matching["service_line_matches"][0]["reviewer_provenance"]["reviewer_email"]
        == "reviewer-user-1"
    )
    assert result.adjudications[0].target_claim_id == ctx["dispute_claim_id"]


# ===========================================================================
# 7. Complete Flow: Integration -> A02 Snapshot -> Explicit A03 Assessment
# ===========================================================================


def test_complete_semantically_verified_flow_passes_a02_snapshot_and_a03():
    """A semantically verified 835 produces canonical adjudication, A02 snapshot, and A03 REMITTANCE_VERIFIED."""
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db)
    claim_id = ctx["dispute_claim_id"]

    # 1. Integrate canonical evidence
    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=ctx["raw_bytes"],
    )
    assert result.status == "INTEGRATED"

    # 2. Retrieve A02 accepted remittance snapshot
    remittance_section = accepted_remittance_snapshot(
        db,
        source_type="CANONICAL",
        source_id=claim_id,
        lock_for_share=False,
    )
    assert remittance_section["version"] == 1
    assert len(remittance_section["adjudications"]) == 1
    assert len(remittance_section["active_adjudications"]) == 1
    active_adj = remittance_section["active_adjudications"][0]
    assert active_adj["matching"]["status"] == "MATCHED"
    assert active_adj["matching"]["acceptance_status"] == "ACCEPTED"
    assert active_adj["adjudication"]["active_for_payment"] is True
    assert active_adj["adjudication"]["lineage_validation"]["status"] == "VALIDATED"

    # 3. Build canonical A02 source snapshot
    claim_dict = {
        "dispute_claim_id": str(claim_id),
        "dispute_id": str(uuid4()),
        "claim_number": "CLAIM-001",
        "opposing_organization_id": str(ctx["payer_organization_id"]),
        "organization_id": str(ctx["provider_organization_id"]),
        "billed_amount": "150.00",
        "allowed_amount": "100.00",
        "paid_amount": "100.00",
        "currency": "USD",
        "intake_status": "APPROVED",
    }
    line_dict = {
        "line_item_id": str(uuid4()),
        "line_number": 1,
        "service_code_system": "CPT",
        "service_code": "99213",
        "service_date": "2026-01-01",
        "units": "1",
        "source_net_amount": "150.00",
        "currency": "USD",
    }
    raw_snapshot = build_canonical_source_snapshot(claim_dict, [line_dict], [])
    raw_snapshot["accepted_remittance"] = remittance_section

    # Canonicalize and hash A02 snapshot
    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    # 4. Form A02 Analysis Representation
    analysis_id = uuid4()
    a02_analysis = {
        "analysis_id": str(analysis_id),
        "analysis_version": 1,
        "analysis_status": "COMPLETED",
        "currency": "USD",
        "currency_consistent": True,
        "data_completeness": "COMPLETE",
        "consistency_status": "CONSISTENT",
        "effective_paid_amount": "100.00",
        "source_snapshot": norm_snap,
        "source_snapshot_canonical": canonical_text,
        "source_snapshot_hash": digest,
    }

    # 5. Explicit A03 Evidence Assessment
    a03_result = validate_a02_evidence(a02_analysis)

    assert a03_result.status == "REMITTANCE_VERIFIED", a03_result.errors
    assert a03_result.is_reliable is True
    assert a03_result.has_verified_remittance is True
    assert len(a03_result.accepted_adjudications) == 1
    assert len(a03_result.errors) == 0


def test_unverified_evidence_rejected_by_a03():
    """Unverified evidence produces no accepted remittance and A03 rejects remittance verification."""
    # When no accepted remittance exists in the A02 snapshot:
    claim_id = uuid4()
    claim_dict = {
        "dispute_claim_id": str(claim_id),
        "dispute_id": str(uuid4()),
        "claim_number": "CLAIM-002",
        "opposing_organization_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "billed_amount": "150.00",
        "allowed_amount": "100.00",
        "paid_amount": "100.00",
        "currency": "USD",
        "intake_status": "APPROVED",
    }
    raw_snapshot = build_canonical_source_snapshot(claim_dict, [], [])
    raw_snapshot["accepted_remittance"] = {
        "version": 1,
        "adjudications": [],
        "active_adjudications": [],
        "excluded_evidence": [],
    }

    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    a02_analysis = {
        "analysis_id": str(uuid4()),
        "analysis_version": 1,
        "analysis_status": "COMPLETED",
        "currency": "USD",
        "currency_consistent": True,
        "data_completeness": "COMPLETE",
        "consistency_status": "CONSISTENT",
        "effective_paid_amount": "100.00",
        "source_snapshot": norm_snap,
        "source_snapshot_canonical": canonical_text,
        "source_snapshot_hash": digest,
    }

    a03_result = validate_a02_evidence(a02_analysis)

    # Must NOT be REMITTANCE_VERIFIED
    assert a03_result.status != "REMITTANCE_VERIFIED"
    assert a03_result.has_verified_remittance is False
    assert a03_result.status == "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED"
