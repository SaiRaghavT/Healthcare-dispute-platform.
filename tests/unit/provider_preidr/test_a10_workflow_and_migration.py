"""Unit tests for A10 workflow integration and unified Alembic migration graph.

Verifies:
1. Unified Alembic migration DAG with exactly one head reconciling 5139a06974a1 and 20261119_0018.
2. LangGraph node_a10_evidence_readiness invoking assess_dispute when trusted dispute_id is present.
3. node_a10_evidence_readiness returning INSUFFICIENT_DATA when dispute_id is missing or untrusted.
4. Refusal to treat claim_id as a dispute_id.
5. node_a01_intake promotion of real dispute_id from verified upstream inputs.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceCategory,
    EvidenceRequirementFinding,
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceReadinessStatus,
    EvidenceRequirementStatus,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.graph.nodes import (
    node_a01_intake,
    node_a10_evidence_readiness,
)
from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState


def test_alembic_single_head_reconciliation():
    """Verify that the migration graph has been reconciled into exactly one head."""
    ini_path = Path(__file__).resolve().parents[3] / "alembic.ini"
    cfg = Config(str(ini_path))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1, f"Expected exactly 1 Alembic head, but found {heads}"
    ancestors = {revision.revision for revision in script.iterate_revisions(heads[0], "base")}
    assert "20261119_0019" in ancestors

    merge_rev = script.get_revision("20261119_0019")
    assert merge_rev is not None
    assert set(merge_rev.down_revision) == {"5139a06974a1", "20261119_0018"}


def test_node_a10_invokes_assess_dispute_with_trusted_dispute_id():
    """When a real, distinct dispute_id is provided, A10 must call assess_dispute."""
    org_id = uuid4()
    claim_id = uuid4()
    dispute_id = uuid4()

    mock_finding = EvidenceRequirementFinding(
        requirement_code="TEST_REQ",
        title="Test Requirement",
        category=EvidenceCategory.OTHER,
        status=EvidenceRequirementStatus.SATISFIED,
        explanation="Test explanation",
    )
    mock_response = EvidenceReadinessResponse(
        assessment_id=uuid4(),
        dispute_id=dispute_id,
        stage=EvidenceStage.INITIATION,
        readiness_status=EvidenceReadinessStatus.READY,
        total_requirements=1,
        satisfied_requirements=1,
        missing_requirements=0,
        incomplete_requirements=0,
        review_required_count=0,
        findings=[mock_finding],
        document_processing_findings=[],
        evaluated_document_ids=[],
        assessed_at=datetime.now(timezone.utc),
    )

    state: ProviderPreIdrState = {
        "organization_id": org_id,
        "claim_id": claim_id,
        "dispute_id": dispute_id,
        "evidence_stage": "INITIATION",
        "service_category": "EMERGENCY",
        "errors": [],
    }

    with patch(
        "backend.app.modules.provider_preidr.graph.nodes.EvidenceReadinessAgent"
    ) as mock_agent_cls:
        mock_agent_instance = MagicMock()
        mock_agent_instance.assess_dispute.return_value = mock_response
        mock_agent_cls.return_value = mock_agent_instance

        result = node_a10_evidence_readiness(state)

        assert mock_agent_instance.assess_dispute.called
        assert not mock_agent_instance.assess_claim.called

        called_args, called_kwargs = mock_agent_instance.assess_dispute.call_args
        assert called_kwargs["organization_id"] == org_id
        assert called_kwargs["request"].dispute_id == dispute_id
        assert called_kwargs["request"].stage == EvidenceStage.INITIATION

        assert result["readiness_status"] == "READY"
        assert len(result["readiness_findings"]) == 1
        assert result["missing_requirements"] == []
        assert "a10_readiness" in result


def test_node_a10_returns_insufficient_data_when_dispute_id_missing():
    """When no dispute_id is provided, A10 must NOT call assess_claim and must return INSUFFICIENT_DATA."""
    org_id = uuid4()
    claim_id = uuid4()

    state: ProviderPreIdrState = {
        "organization_id": org_id,
        "claim_id": claim_id,
        "errors": [],
    }

    with patch(
        "backend.app.modules.provider_preidr.graph.nodes.EvidenceReadinessAgent"
    ) as mock_agent_cls:
        mock_agent_instance = MagicMock()
        mock_agent_cls.return_value = mock_agent_instance

        result = node_a10_evidence_readiness(state)

        assert not mock_agent_instance.assess_dispute.called
        assert not mock_agent_instance.assess_claim.called

        assert result["readiness_status"] == "INSUFFICIENT_DATA"
        assert result["readiness_findings"] == []
        assert any("dispute case linkage" in req for req in result["missing_requirements"])
        assert any("No trusted dispute_id" in err for err in result["errors"])


def test_node_a10_refuses_claim_id_disguised_as_dispute_id():
    """A10 must not treat claim_id as dispute_id or invent a fictitious dispute linkage."""
    org_id = uuid4()
    claim_id = uuid4()

    # Pass identical claim_id as dispute_id
    state: ProviderPreIdrState = {
        "organization_id": org_id,
        "claim_id": claim_id,
        "dispute_id": claim_id,
        "errors": [],
    }

    with patch(
        "backend.app.modules.provider_preidr.graph.nodes.EvidenceReadinessAgent"
    ) as mock_agent_cls:
        mock_agent_instance = MagicMock()
        mock_agent_cls.return_value = mock_agent_instance

        result = node_a10_evidence_readiness(state)

        assert not mock_agent_instance.assess_dispute.called
        assert not mock_agent_instance.assess_claim.called

        assert result["readiness_status"] == "INSUFFICIENT_DATA"
        assert any("No trusted dispute_id" in err for err in result["errors"])


def test_node_a10_missing_organization_id():
    """Missing organization_id returns INSUFFICIENT_DATA and halts."""
    state: ProviderPreIdrState = {
        "claim_id": uuid4(),
        "dispute_id": uuid4(),
        "errors": [],
    }

    result = node_a10_evidence_readiness(state)
    assert result["readiness_status"] == "INSUFFICIENT_DATA"
    assert result["halt_reason"] == "MISSING_ORGANIZATION_ID"


def test_node_a01_promotes_real_dispute_id():
    """A01 promotes real dispute_id from payload without confusing it with claim_id."""
    claim_id = uuid4()
    dispute_id = uuid4()

    state: ProviderPreIdrState = {
        "claim_id": claim_id,
        "organization_id": uuid4(),
        "canonical_claim": {"service_lines": [], "dispute_id": str(dispute_id)},
        "raw_payload": {},
        "errors": [],
    }

    result = node_a01_intake(state)
    assert result["is_claim_registered"] is True
    assert result["dispute_id"] == dispute_id


def test_node_a01_ignores_dispute_id_matching_claim_id():
    """A01 refuses to promote dispute_id if it merely matches claim_id."""
    claim_id = uuid4()

    state: ProviderPreIdrState = {
        "claim_id": claim_id,
        "organization_id": uuid4(),
        "canonical_claim": {"service_lines": [], "dispute_id": str(claim_id)},
        "raw_payload": {},
        "errors": [],
    }

    result = node_a01_intake(state)
    assert "dispute_id" not in result
