from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.modules.provider_preidr.schemas.agent_contracts import (
    A02AnalysisRef,
    ArtifactRef,
    ClaimContextRef,
    DocumentClaimAssociation,
    DocumentEvidenceRef,
)


HASH = "a" * 64


def test_strict_versioned_artifact_and_claim_references_validate():
    artifact = ArtifactRef(
        artifact_type="A02_ANALYSIS",
        artifact_id=uuid4(),
        version="1",
        content_hash=HASH,
        status="COMPLETED",
    )
    claim = ClaimContextRef(
        canonical_claim_id=uuid4(),
        claim_version=1,
        provider_organization_id=uuid4(),
        canonical_claim_hash=HASH,
    )
    analysis = A02AnalysisRef(
        analysis_id=uuid4(),
        analysis_version=1,
        source_snapshot_hash=HASH,
        status="COMPLETED",
        canonical_claim_reference=claim,
    )
    assert artifact.schema_version == "1.0"
    assert analysis.canonical_claim_reference == claim


@pytest.mark.parametrize(
    "payload",
    [
        {"artifact_type": "A", "artifact_id": "not-a-uuid", "version": "1", "content_hash": HASH, "status": "COMPLETED"},
        {"artifact_type": "A", "artifact_id": str(uuid4()), "version": "1", "content_hash": "bad", "status": "COMPLETED"},
        {"artifact_type": "A", "artifact_id": str(uuid4()), "version": "1", "content_hash": HASH, "status": "COMPLETED", "extra": "not allowed"},
    ],
)
def test_artifact_reference_rejects_invalid_or_unknown_fields(payload):
    with pytest.raises(ValidationError):
        ArtifactRef.model_validate(payload)


def test_document_evidence_and_claim_association_preserve_source_context():
    document = DocumentEvidenceRef(
        document_id=uuid4(),
        document_version=2,
        processing_run_id=uuid4(),
        page_number=3,
        chunk_id="chunk-3-1",
        source_hash=HASH,
        extraction_confidence=0.75,
    )
    association = DocumentClaimAssociation(
        document_id=document.document_id,
        document_version=document.document_version,
        canonical_claim_id=uuid4(),
        provider_organization_id=uuid4(),
        provenance="USER_SELECTED",
        associated_by_user_id=uuid4(),
        associated_at=datetime.now(timezone.utc),
    )
    assert document.page_number == 3
    assert association.document_id == document.document_id


def test_document_evidence_rejects_invalid_page_and_confidence():
    with pytest.raises(ValidationError):
        DocumentEvidenceRef(
            document_id=uuid4(),
            document_version=1,
            processing_run_id=uuid4(),
            page_number=0,
            source_hash=HASH,
            extraction_confidence=1.2,
        )
