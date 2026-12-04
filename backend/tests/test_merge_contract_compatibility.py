"""Regression coverage for the CRM merge's public and trusted contract boundaries."""
from uuid import uuid4
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py11_batching import run_governed_py11, run_scoped_py11
from app.modules.payer_preidr.agents.py11_batching.integration_schemas import CanonicalBatchScope
from app.modules.payer_preidr.agents.py11_batching.schemas import MAX_REQUEST_LINE_ITEMS
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import NegotiationAssessmentRequest
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Request
from app.modules.payer_preidr import schemas
from app.modules.payer_preidr.schemas import upstream_contracts
from app.modules.payer_preidr.qpa_schemas import QPAValidationInput, QPAValidationOutput
from app.modules.payer_preidr.schemas.agent_results import QPAValidationResult
from app.modules.payer_preidr.services.qpa_validation_service import validate_qpa


def test_trusted_batch_import_keeps_original_limit_and_public_entry_points():
    assert MAX_REQUEST_LINE_ITEMS == 200
    assert callable(run_scoped_py11) and callable(run_governed_py11)
    lines = [dict(claim_id=uuid4(), line_id=uuid4()) for _ in range(200)]
    assert len(CanonicalBatchScope(dispute_id=uuid4(), lines=lines).lines) == 200
    with pytest.raises(ValidationError):
        CanonicalBatchScope(dispute_id=uuid4(), lines=lines + [dict(claim_id=uuid4(), line_id=uuid4())])


def test_crm_aliases_preserve_canonical_model_identity_and_validation():
    assert upstream_contracts.EligibilityAssessmentResponse is EligibilityAssessmentResponse
    assert upstream_contracts.DeadlineAssessmentResponse is DeadlineAssessmentResponse
    for model, suffix in ((NegotiationAssessmentRequest, 'context'), (PY16Request, 'result')):
        assert model.model_fields[f'py07_eligibility_{suffix}'].annotation == EligibilityAssessmentResponse | None
        assert model.model_fields[f'py08_deadline_{suffix}'].annotation == DeadlineAssessmentResponse | None
    with pytest.raises(ValidationError):
        upstream_contracts.DeadlineAssessmentResponse(
            dispute_id='D', assessment_id=uuid4(), correlation_id='C',
            overall_assessment_status='UNKNOWN', human_review_required=True,
            assessment_timestamp='2026-12-04T12:00:00', ruleset_version='test', software_version='test',
        )


def test_legacy_dispute_schema_survives_package_name_collision():
    assert schemas.DisputeCreate.model_fields['claim_number']
    assert schemas.DisputeOut.model_fields['external_crm_case_id']
    assert schemas.Page.model_fields['items'].annotation == list[schemas.DisputeOut]


def test_qpa_service_preserves_both_explicit_input_contracts():
    legacy = validate_qpa(QPAValidationInput(claim={'claim_number': 'LEGACY-C'}))
    crm = validate_qpa({'dispute': {'id': 'CRM-D', 'claimId': 'CRM-C'}})
    assert isinstance(legacy, QPAValidationOutput)
    assert legacy.claim_number == 'LEGACY-C' and legacy.status == 'unknown'
    assert isinstance(crm, dict)
    validated = QPAValidationResult.model_validate(crm)
    assert validated.claim_id == 'CRM-C' and validated.review_required is True


def test_legacy_backend_launch_does_not_require_repository_root_on_pythonpath():
    backend = Path(__file__).resolve().parents[1]
    environment = dict(os.environ, PYTHONPATH=str(backend))
    result = subprocess.run(
        [sys.executable, '-c',
         'from app.modules.payer_preidr.main import app; '
         'from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator; '
         'from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15; '
         'from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16'],
        cwd=backend, env=environment, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
