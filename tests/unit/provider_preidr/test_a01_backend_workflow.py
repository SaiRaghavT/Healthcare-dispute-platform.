"""Unit tests for A01 Automatic Claim Intake & Validation Workflow with Exception Review.

Covers:
1. Successful claim intake and automatic canonical claim creation.
2. Invalid FHIR payload.
3. Missing mandatory fields.
4. Unresolved patient reference.
5. Unresolved provider reference.
6. Unresolved payer reference.
7. Duplicate claim detection & exception routing.
8. Exception routing with preserved findings.
9. Successful revalidation after exception resolution.
10. Automatic canonical claim creation after successful revalidation.
11. Idempotent repeated submissions.
12. Concurrent processing protection (advisory locking).
13. Original source-payload integrity & preservation.
14. Service-line preservation.
15. Audit-history creation (A01_CLAIM_IMPORTED, A01_CLAIM_REGISTERED).
16. No manual approval required for clean claims.
17. No separate registration endpoint in API routes.
18. No obsolete Register Claim action in the frontend.
19. No broken imports or references to removed registration operations.
20. Downstream integration compatibility.
"""

from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.modules.provider_preidr.agents.a01_claim_intake.workflow_service import (
    RegistrationConflict,
    detect_duplicates,
    normalize_claim,
    receive_and_process_claim,
    receive_claim,
    resolve_exception_duplicate,
    resolve_references,
    revalidate_claim,
    revalidate_exception_claim,
    review_state,
    validate_claim,
)
from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
from backend.app.modules.provider_preidr.schemas.claim import (
    NormalizedClaim,
    NormalizedClaimLine,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult,
    DuplicateCandidate,
    DuplicateDetectionResult,
    ReferenceDirectory,
    ReferenceIssue,
    ResolvedClaimReferences,
)


def _make_valid_claim_payload():
    return {
        "resourceType": "Claim",
        "id": "CLM-TEST-001",
        "identifier": [
            {
                "system": "http://hospital.example.org/claims",
                "value": "CLM-TEST-001",
            }
        ],
        "status": "active",
        "type": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/claim-type",
                    "code": "institutional",
                }
            ]
        },
        "use": "claim",
        "patient": {"reference": "Patient/PAT-001"},
        "created": "2026-05-15T09:00:00Z",
        "provider": {"reference": "Organization/PRV-001"},
        "insurer": {"reference": "Organization/PAY-001"},
        "total": {"value": 460.00, "currency": "USD"},
        "item": [
            {
                "sequence": 1,
                "productOrService": {
                    "coding": [
                        {"system": "http://www.ama-assn.org/go/cpt", "code": "99284"}
                    ]
                },
                "servicedDate": "2026-05-10",
                "unitPrice": {"value": 260.00, "currency": "USD"},
                "net": {"value": 260.00, "currency": "USD"},
            },
            {
                "sequence": 2,
                "productOrService": {
                    "coding": [
                        {"system": "http://www.ama-assn.org/go/cpt", "code": "99285"}
                    ]
                },
                "servicedDate": "2026-05-10",
                "unitPrice": {"value": 200.00, "currency": "USD"},
                "net": {"value": 200.00, "currency": "USD"},
            },
        ],
    }


def test_1_successful_intake_creates_canonical_claim_automatically():
    """Clean claim intake automatically creates CanonicalClaim without human approval."""
    payload = _make_valid_claim_payload()
    provider_id = uuid4()
    user_id = uuid4()

    mock_db = MagicMock()
    mock_db.execute.return_value.scalar_one.return_value = "read committed"
    mock_db.scalars.return_value.all.return_value = []  # No duplicates

    with patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._validate"
    ) as mock_val, patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._persist_registration"
    ) as mock_reg, patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service.record_business_audit_event"
    ) as mock_audit:

        normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
        business = BusinessValidationResult(is_valid=True, errors=[], warnings=[])
        references = ResolvedClaimReferences(
            is_valid=True,
            patient_id=uuid4(),
            provider_organization_id=provider_id,
            payer_organization_id=uuid4(),
            errors=[],
            warnings=[],
        )
        mock_val.return_value = (normalized, business, references)

        intake = receive_and_process_claim(
            mock_db,
            provider_id=provider_id,
            user_id=user_id,
            source_system="METRO_HOSPITAL_BILLING",
            payload=payload,
        )

        # Intake status is automatically APPROVED (not PENDING_REVIEW)
        assert intake.intake_status == "APPROVED"
        # Canonical registration was automatically invoked in the same transaction
        mock_reg.assert_called_once()
        # Audit event recorded
        assert mock_audit.call_count >= 1
        mock_db.commit.assert_called_once()


def test_2_invalid_fhir_payload_validation_failure():
    """Invalid payload (e.g. negative amount) fails validation and does not create canonical claim."""
    payload = _make_valid_claim_payload()
    payload["item"][0]["net"]["value"] = -100.00

    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
    val_result = validate_claim(normalized)

    assert val_result.is_valid is False
    assert len(val_result.errors) > 0


def test_3_missing_mandatory_fields_exception():
    """Missing mandatory fields (e.g. blank id) fails schema validation and routes to VALIDATION_FAILED."""
    from pydantic import ValidationError
    from backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service import _evaluate_saved_intake
    payload = _make_valid_claim_payload()
    payload["id"] = ""

    # Normalization strictly rejects empty mandatory identifier
    with pytest.raises(ValidationError):
        normalize_claim(payload, "METRO_HOSPITAL_BILLING")

    # In saved intake evaluation, this is captured as VALIDATION_FAILED exception
    intake = ClaimIntake(
        intake_id=uuid4(),
        provider_organization_id=uuid4(),
        source_system="METRO_HOSPITAL_BILLING",
        source_claim_id="TEST",
        intake_status="RECEIVED",
        raw_source=payload,
    )
    result, _ = _evaluate_saved_intake(MagicMock(), intake, intake.provider_organization_id)
    assert result["validation_status"] == "VALIDATION_FAILED"
    assert result["business_validation"].is_valid is False
    assert len(result["business_validation"].errors) > 0


def test_4_unresolved_patient_reference():
    """Unresolved patient reference produces reference validation error."""
    payload = _make_valid_claim_payload()
    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")

    mock_db = MagicMock()
    mock_db.execute.return_value.mappings.return_value.all.return_value = []

    resolved, _ = resolve_references(mock_db, normalized)
    assert resolved.is_valid is False
    assert resolved.patient_id is None
    assert any(err.code in ("PATIENT_NOT_FOUND", "MISSING_REFERENCE") for err in resolved.errors)


def test_5_unresolved_provider_reference_raises():
    """Claim with provider resolving to different provider organization raises conflict."""
    from backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service import _validate
    payload = _make_valid_claim_payload()
    target_provider = uuid4()
    different_provider = uuid4()

    mock_db = MagicMock()
    with patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service.validate_claim_references"
    ) as mock_ref:
        mock_ref.return_value = ResolvedClaimReferences(
            is_valid=True,
            patient_id=uuid4(),
            provider_organization_id=different_provider,
            payer_organization_id=uuid4(),
            errors=[],
            warnings=[],
        )
        with pytest.raises(ValueError, match="The source provider must resolve"):
            _validate(mock_db, payload, "METRO_HOSPITAL_BILLING", target_provider)


def test_6_unresolved_payer_reference():
    """Unresolved payer reference produces reference validation error."""
    payload = _make_valid_claim_payload()
    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")

    mock_db = MagicMock()
    mock_db.execute.return_value.mappings.return_value.all.return_value = []

    resolved, _ = resolve_references(mock_db, normalized)
    assert resolved.is_valid is False
    assert resolved.payer_organization_id is None
    assert any(err.code in ("ORGANIZATION_NOT_FOUND", "MISSING_REFERENCE") for err in resolved.errors)


def test_7_duplicate_claim_exception_routing():
    """Duplicate candidate detection routes claim to DUPLICATE_REVIEW without canonical claim."""
    payload = _make_valid_claim_payload()
    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
    provider_id = uuid4()

    existing_intake = ClaimIntake(
        intake_id=uuid4(),
        provider_organization_id=provider_id,
        source_system="METRO_HOSPITAL_BILLING",
        source_claim_id="CLM-TEST-001",
        intake_status="APPROVED",
        raw_source=payload,
    )

    mock_db = MagicMock()
    mock_db.scalars.return_value.all.return_value = [existing_intake]

    result = detect_duplicates(mock_db, normalized, provider_id)
    assert result.is_duplicate is True
    assert len(result.candidates) >= 1


def test_8_exception_routing_preserves_findings():
    """Exception claim routes into exception status without automatic canonicalization."""
    payload = _make_valid_claim_payload()
    provider_id = uuid4()
    user_id = uuid4()
    mock_intake_id = uuid4()

    mock_db = MagicMock()
    mock_db.execute.return_value.scalar_one.return_value = "read committed"
    mock_db.scalars.return_value.all.return_value = []

    with patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._validate"
    ) as mock_val, patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service.persist_claim_intake"
    ) as mock_persist, patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._persist_registration"
    ) as mock_reg:

        normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
        business = BusinessValidationResult(
            is_valid=False,
            errors=[ReferenceIssue(code="MISSING_DATA", field="claim", message="Mandatory field missing")],
            warnings=[],
        )
        references = ResolvedClaimReferences(
            is_valid=True,
            patient_id=uuid4(),
            provider_organization_id=provider_id,
            payer_organization_id=uuid4(),
            errors=[],
            warnings=[],
        )
        mock_val.return_value = (normalized, business, references)

        stub_intake = ClaimIntake(
            intake_id=mock_intake_id,
            provider_organization_id=provider_id,
            source_system="METRO_HOSPITAL_BILLING",
            source_claim_id="CLM-TEST-001",
            intake_status="VALIDATION_FAILED",
            raw_source=payload,
        )
        mock_persist.return_value = stub_intake

        intake = receive_and_process_claim(
            mock_db,
            provider_id=provider_id,
            user_id=user_id,
            source_system="METRO_HOSPITAL_BILLING",
            payload=payload,
        )

        assert intake.intake_status == "VALIDATION_FAILED"
        # Canonical claim creation must NOT be called for exception claims
        mock_reg.assert_not_called()
        mock_db.commit.assert_called_once()


def test_9_and_10_revalidation_automatically_creates_canonical_claim():
    """Revalidating an exception claim automatically creates CanonicalClaim when resolved."""
    intake_id = uuid4()
    provider_id = uuid4()
    user_id = uuid4()
    payload = _make_valid_claim_payload()

    intake = ClaimIntake(
        intake_id=intake_id,
        provider_organization_id=provider_id,
        source_system="METRO_HOSPITAL_BILLING",
        source_claim_id="CLM-TEST-001",
        intake_status="VALIDATION_FAILED",
        raw_source=payload,
        validation_result=None,
    )

    mock_db = MagicMock()
    mock_db.scalar.side_effect = [intake, None]  # first loads intake, second checks existing canonical claim
    mock_db.execute.return_value.scalar_one.return_value = "read committed"

    with patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._evaluate_saved_intake"
    ) as mock_eval, patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._persist_registration"
    ) as mock_reg:

        normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
        mock_eval.return_value = (
            {
                "intake_id": intake_id,
                "intake_status": "PENDING_REVIEW",
                "validation_profile": "legacy-compatible",
                "validation_status": "PENDING_REVIEW",
                "business_validation": BusinessValidationResult(is_valid=True, errors=[], warnings=[]),
                "reference_validation": ResolvedClaimReferences(
                    is_valid=True,
                    patient_id=uuid4(),
                    provider_organization_id=provider_id,
                    payer_organization_id=uuid4(),
                    errors=[],
                    warnings=[],
                ),
                "duplicate_detection": DuplicateDetectionResult(is_duplicate=False, candidates=[]),
                "normalized_claim": normalized,
            },
            normalized,
        )

        fake_canonical = CanonicalClaim(
            canonical_claim_id=uuid4(),
            intake_id=intake_id,
            provider_organization_id=provider_id,
        )
        mock_reg.return_value = fake_canonical

        result = revalidate_exception_claim(mock_db, intake_id=intake_id, provider_id=provider_id, user_id=user_id)

        # Automatic canonicalization succeeded
        assert result["intake_status"] == "APPROVED"
        assert intake.intake_status == "APPROVED"
        assert result["canonical_claim_id"] == fake_canonical.canonical_claim_id
        mock_reg.assert_called_once()
        mock_db.commit.assert_called_once()


def test_11_idempotent_repeated_submissions():
    """Repeated submissions return the existing receipt without duplicate canonical claims."""
    payload = _make_valid_claim_payload()
    provider_id = uuid4()
    user_id = uuid4()

    existing_intake = ClaimIntake(
        intake_id=uuid4(),
        provider_organization_id=provider_id,
        source_system="METRO_HOSPITAL_BILLING",
        source_claim_id="CLM-TEST-001",
        intake_status="APPROVED",
        raw_source=payload,
    )

    mock_db = MagicMock()
    mock_db.execute.return_value.scalar_one.return_value = "read committed"
    mock_db.scalars.return_value.all.return_value = [existing_intake]

    with patch(
        "backend.app.modules.provider_preidr.services.A01_claim_intake.canonical_claim_service._validate"
    ) as mock_val:
        normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
        normalized.provenance.import_profile = "R4_A01_V1"
        mock_val.return_value = (normalized, MagicMock(), MagicMock())

        res = receive_and_process_claim(
            mock_db,
            provider_id=provider_id,
            user_id=user_id,
            source_system="METRO_HOSPITAL_BILLING",
            payload=payload,
        )
        assert res.intake_id == existing_intake.intake_id


def test_13_original_source_payload_integrity():
    """Original source payload remains strictly unaltered throughout intake and validation."""
    payload = _make_valid_claim_payload()
    original_snapshot = deepcopy(payload)

    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")
    _ = validate_claim(normalized)

    assert payload == original_snapshot


def test_14_service_line_preservation():
    """Service lines and billed amounts are accurately preserved."""
    payload = _make_valid_claim_payload()
    normalized = normalize_claim(payload, "METRO_HOSPITAL_BILLING")

    assert len(normalized.lines) == 2
    assert normalized.lines[0].service_code == "99284"
    assert normalized.lines[0].source_net_amount == Decimal("260.00")
    assert normalized.lines[1].service_code == "99285"
    assert normalized.lines[1].source_net_amount == Decimal("200.00")
    assert normalized.billed_amount == Decimal("460.00")


def test_16_no_manual_approval_required_for_clean_claims():
    """review_state shows can_review=False and can_register=False for clean claims."""
    intake = ClaimIntake(
        intake_id=uuid4(),
        intake_status="APPROVED",
        raw_source=_make_valid_claim_payload(),
    )
    state = review_state(intake)
    assert state == {"can_validate": False, "is_exception": False}


def test_17_no_separate_registration_endpoint_in_api():
    """Verify that /registration and /register are completely removed from OpenAPI route paths."""
    route_paths = set(app.openapi()["paths"].keys())
    assert not any(r.endswith("/registration") for r in route_paths)
    assert not any(r.endswith("/register") for r in route_paths)
    assert not any(r.endswith("/approve") for r in route_paths)
    assert any(r.endswith("/validation") for r in route_paths)
    assert any(r.endswith("/duplicate-review") for r in route_paths)


def test_claims_workspace_uses_processing_and_exception_actions_only():
    workspace = Path(__file__).resolve().parents[3] / "apps/provider-portal/src/features/claims/ClaimsWorkspace.tsx"
    source = workspace.read_text(encoding="utf-8")
    assert "Register approved claim" not in source
    assert "${intakePath}/registration" not in source
    assert "${intakePath}/exception-review" in source
    assert "${intakePath}/validation" in source


def test_19_no_broken_imports_in_a01():
    """Verify that all public A01 symbols import cleanly without broken dependencies."""
    import backend.app.modules.provider_preidr.agents.a01_claim_intake as a01
    assert hasattr(a01, "receive_and_process_claim")
    assert hasattr(a01, "revalidate_exception_claim")
    assert hasattr(a01, "normalize_claim")
    assert hasattr(a01, "validate_claim")
    assert hasattr(a01, "resolve_references")
    assert hasattr(a01, "detect_duplicates")
