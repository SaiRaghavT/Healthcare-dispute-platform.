"""Unit tests for A02 X12 835 Payer-Reported Allowed-Amount Mapping.

Verifies:
1. Exact X12 835 Loop 2110 AMT*B6*<Amount> parsing for service lines.
2. Preservation of source segment ('AMT'), qualifier ('B6'), raw value, Decimal precision, and scope ('SERVICE_LINE').
3. Distinction between service-line allowed amount (Loop 2110) and claim-level amount (Loop 2100).
4. Recognition and non-allowed handling of other standard Loop 2110 AMT qualifiers ('KH', 'T', 'T2', 'ZK').
5. Strict rejection of unsupported AMT qualifiers (e.g. 'XYZ', '').
6. Strict rejection of invalid, non-numeric, or negative AMT amounts (e.g. '-50.00', 'ABC').
7. Strict rejection of ambiguous duplicate AMT*B6 segments on the same service line.
8. Strict rule: never infer allowed amounts from billed minus adjustments when AMT*B6 is omitted.
9. Verified allowed amounts flow through canonical persistence into accepted A02 snapshots.
10. End-to-end integration with A03 evidence validation and service-line evidence adapter.
11. A03 rejection when allowed amount is missing from remittance evidence.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from uuid import UUID, uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    build_canonical_source_snapshot,
    canonicalize_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    validate_a02_evidence,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.service_line_evidence_adapter import (
    adapt_service_line_evidence,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_canonical_integration_service import (
    integrate_reviewed_remittance_to_canonical,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    SemanticVerificationGateError,
    project_835_bytes,
    verify_835_semantic_mapping,
)
from tests.unit.provider_preidr.test_remittance_canonical_integration import (
    MockMemoryDb,
    _setup_verified_test_context,
)


def _build_835(
    *,
    clp_amount: str = "150.00",
    svc_charge: str = "150.00",
    svc_paid: str = "100.00",
    service_amt_segments: list[str] | None = None,
    claim_amt_segments: list[str] | None = None,
) -> tuple[str, bytes]:
    """Helper to construct well-formed 835 test transactions."""
    claim_amt_str = "".join(claim_amt_segments or [])
    service_amt_str = "".join(service_amt_segments or [])

    # Base segments count:
    # ST, BPR, TRN, N1*PR, N1*PE, CLP, CAS*PR, CAS*CO, SVC, DTM, CAS*PR, CAS*CO, PLB, SE = 14
    # + claim_amt segments + service_amt segments
    num_extra = len(claim_amt_segments or []) + len(service_amt_segments or [])
    se_count = 14 + num_extra

    segments = [
        "ISA*00*          *00*          *ZZ*SENDER         *ZZ*RECEIVER       *260101*1200*^*00501*000000001*0*T*:~",
        "GS*HP*SENDER*RECEIVER*20260101*1200*1*X*005010X221A1~",
        "ST*835*0001*005010X221A1~",
        "BPR*I*100.00*C*CHK************20260101~",
        "TRN*1*1234567890*1999999999~",
        "N1*PR*Commercial Payer Inc*XV*PAYER-100~",
        "N1*PE*Dr Jane Provider LLC*XX*NPI-200~",
        f"CLP*PATIENT-CLAIM-01*1*{clp_amount}*100.00*20.00*CI*PAY-CLAIM-CNTRL-01~",
        "CAS*PR*1*20.00~",
        "CAS*CO*45*30.00~",
    ]
    if claim_amt_str:
        segments.append(claim_amt_str)
    segments.extend([
        f"SVC*HC:99213*{svc_charge}*{svc_paid}~",
        "DTM*472*20260101~",
        "CAS*PR*1*20.00~",
        "CAS*CO*45*30.00~",
    ])
    if service_amt_str:
        segments.append(service_amt_str)
    segments.extend([
        "PLB*PROVIDER-1*20260101*WO:REF1*15.00~",
        f"SE*{se_count}*0001~",
        "GE*1*1~",
        "IEA*1*000000001~",
    ])
    full_text = "".join(segments)
    return full_text, full_text.encode("utf-8")


def test_service_line_b6_allowed_amount_mapped_and_verified():
    """Valid Loop 2110 AMT*B6*120.00 segment is mapped as service-line allowed amount."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*B6*120.00~"])
    projections = project_835_bytes(raw_bytes)
    assert len(projections) == 1
    proj = projections[0]

    # Verify projection
    claim = proj.claims[0]
    line = claim.service_lines[0]
    assert line.allowed_amount == Decimal("120.00")
    assert line.allowed_amount_raw == "120.00"
    assert len(line.amount_candidates) == 1
    amt_cand = line.amount_candidates[0]
    assert amt_cand.qualifier == "B6"
    assert amt_cand.amount == Decimal("120.00")
    assert amt_cand.scope == "SERVICE_LINE"

    # Verify semantic verification gate passes
    ver_result = verify_835_semantic_mapping(
        proj, specification_version="x12-835-005010X221A1-verified-v1"
    )
    assert ver_result.is_verified is True
    assert ver_result.findings == ()


def test_claim_level_b6_is_raw_only_and_service_line_b6_remains_canonical_candidate():
    """Claim B6 remains provenance-bearing raw evidence and fails closed; service B6 maps."""
    _, raw_bytes = _build_835(
        claim_amt_segments=["AMT*B6*140.00~"],
        service_amt_segments=["AMT*B6*110.00~"],
    )
    proj = project_835_bytes(raw_bytes)[0]
    claim = proj.claims[0]
    line = claim.service_lines[0]

    # Claim-level B6 is not promoted to allowed amount, but remains raw evidence.
    claim_b6 = claim.amount_candidates[0]
    assert claim.claim_allowed_amount is None
    assert claim.claim_allowed_amount_raw is None
    assert claim_b6.qualifier == "B6"
    assert claim_b6.scope == "CLAIM"
    assert claim_b6.amount == Decimal("140.00")
    assert claim_b6.amount_raw == "140.00"
    assert claim_b6.source_segment.segment_id == "AMT"
    assert claim_b6.segment_ordinal == claim_b6.source_segment.ordinal

    verification = verify_835_semantic_mapping(
        proj, specification_version="x12-835-005010X221A1-verified-v1"
    )
    assert verification.is_verified is False
    assert any("unsupported claim-level AMT qualifier: 'B6'" in f for f in verification.findings)

    # Service-line has 110.00
    assert line.allowed_amount == Decimal("110.00")
    assert line.allowed_amount_raw == "110.00"


def test_claim_level_b6_alone_is_not_promoted_or_inherited_by_service_line():
    """Claim B6 remains raw only and cannot be inherited into a service line."""
    _, raw_bytes = _build_835(claim_amt_segments=["AMT*B6*140.00~"])
    proj = project_835_bytes(raw_bytes)[0]
    claim = proj.claims[0]
    line = claim.service_lines[0]

    assert claim.claim_allowed_amount is None
    assert len(claim.amount_candidates) == 1
    assert claim.amount_candidates[0].scope == "CLAIM"
    assert claim.amount_candidates[0].source_segment.segment_id == "AMT"
    assert line.allowed_amount is None
    assert line.allowed_amount_raw is None

    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is False

    # The canonical integration boundary rejects the transaction before writes.
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=raw_bytes)
    with pytest.raises(SemanticVerificationGateError, match="fails semantic verification gate"):
        integrate_reviewed_remittance_to_canonical(
            db,
            artifact_id=ctx["artifact_id"],
            provider_organization_id=ctx["provider_organization_id"],
            authenticated_client_id="client-test",
            semantic_specification_version="x12-835-005010X221A1-verified-v1",
            raw_bytes=raw_bytes,
        )
    assert not db.batches


def test_claim_level_au_behavior_remains_unchanged():
    """Claim-level AU stays a supported supplemental amount and is not an allowed amount."""
    _, raw_bytes = _build_835(claim_amt_segments=["AMT*AU*140.00~"])
    proj = project_835_bytes(raw_bytes)[0]
    claim = proj.claims[0]
    candidate = claim.amount_candidates[0]

    assert candidate.qualifier == "AU"
    assert candidate.scope == "CLAIM"
    assert candidate.amount == Decimal("140.00")
    assert claim.claim_allowed_amount is None
    assert verify_835_semantic_mapping(
        proj, specification_version="x12-835-005010X221A1-verified-v1"
    ).is_verified is True


def test_non_b6_service_line_qualifier_is_preserved_but_not_allowed_amount():
    """Loop 2110 AMT*KH*10.00 (deduction) is preserved but not mapped as allowed amount."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*KH*10.00~"])
    proj = project_835_bytes(raw_bytes)[0]
    line = proj.claims[0].service_lines[0]

    assert len(line.amount_candidates) == 1
    assert line.amount_candidates[0].qualifier == "KH"
    assert line.amount_candidates[0].amount == Decimal("10.00")
    assert line.allowed_amount is None
    assert line.allowed_amount_raw is None

    # Semantic gate passes because KH is an approved 5010 Loop 2110 qualifier
    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is True


def test_unsupported_service_line_amt_qualifier_is_rejected():
    """Unsupported qualifier AMT*XYZ*100.00 is rejected at the semantic verification gate."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*XYZ*100.00~"])
    proj = project_835_bytes(raw_bytes)[0]

    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is False
    assert any("unsupported AMT qualifier: 'XYZ'" in f for f in ver.findings)


def test_negative_amt_amount_is_rejected():
    """Negative amount AMT*B6*-25.00 is rejected at the semantic verification gate."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*B6*-25.00~"])
    proj = project_835_bytes(raw_bytes)[0]

    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is False
    assert any("invalid/negative/non-finite AMT amount" in f for f in ver.findings)


def test_non_numeric_amt_amount_is_rejected():
    """Non-numeric amount AMT*B6*NOTANUMBER is rejected at the semantic verification gate."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*B6*NOTANUMBER~"])
    proj = project_835_bytes(raw_bytes)[0]

    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is False
    assert any("invalid/negative/non-finite AMT amount" in f for f in ver.findings)


def test_ambiguous_duplicate_b6_on_same_service_line_is_rejected():
    """Multiple AMT*B6 segments on one service line are rejected as ambiguous duplicate."""
    _, raw_bytes = _build_835(
        service_amt_segments=["AMT*B6*100.00~", "AMT*B6*120.00~"]
    )
    proj = project_835_bytes(raw_bytes)[0]

    ver = verify_835_semantic_mapping(proj, specification_version="x12-835-005010X221A1-verified-v1")
    assert ver.is_verified is False
    assert any("ambiguous duplicate AMT*B6" in f for f in ver.findings)


def test_missing_allowed_amount_is_not_inferred_from_billed_minus_adjustments():
    """When AMT*B6 is omitted, allowed amount remains None; never inferred by subtraction."""
    _, raw_bytes = _build_835(service_amt_segments=[])  # No AMT segment
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=raw_bytes)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=raw_bytes,
    )
    assert result.status == "INTEGRATED"

    # Verify in canonical adjudication record
    batch = db.batches[result.batch_id]
    claim_payload = batch.contract_payload["transactions"][0]["claims"][0]
    line_payload = claim_payload["service_lines"][0]

    # Must be None, NOT 150.00 - 30.00 - 20.00 = 100.00!
    assert line_payload["payer_reported_allowed_amount"] is None


def test_canonical_persistence_preserves_allowed_amount_and_provenance():
    """Verified AMT*B6*125.50 flows into RemittanceAdjudicationRecord with Decimal and MoneyEvidence."""
    _, raw_bytes = _build_835(service_amt_segments=["AMT*B6*125.50~"])
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=raw_bytes)

    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=raw_bytes,
    )
    assert result.status == "INTEGRATED"

    # Inspect persisted adjudication record
    adj_records = [item for item in db.added if hasattr(item, "evidence_payload") and hasattr(item, "adjudication_id")]
    assert len(adj_records) >= 1
    evidence = adj_records[0].evidence_payload
    service_line = evidence["service_lines"][0]

    allowed_evidence = service_line["payer_reported_allowed_amount"]
    assert allowed_evidence is not None
    assert allowed_evidence["amount"] == "125.50"
    assert allowed_evidence["currency"] == "USD"
    assert allowed_evidence["basis"] == "REPORTED"
    assert allowed_evidence["raw_value"] == "125.50"

    # Check source reference
    ref = allowed_evidence["source_ref"]
    assert ref["scope"] == "SERVICE_LINE"
    assert ref["segment_id"] == "AMT"
    assert ref["transaction_control_number"] == "0001"
    assert ref["raw_value"] == "125.50"


def test_end_to_end_a02_snapshot_and_a03_acceptance_with_reported_allowed_amount():
    """Full flow: verified 835 with AMT*B6 produces A02 snapshot and passes explicit A03 validation."""
    reported_allowed = "115.00"
    _, raw_bytes = _build_835(service_amt_segments=[f"AMT*B6*{reported_allowed}~"])
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=raw_bytes)

    # 1. Integrate into canonical persistence
    result = integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=raw_bytes,
    )
    assert result.status == "INTEGRATED"

    # 2. Extract accepted A02 snapshot
    snapshot_section = accepted_remittance_snapshot(
        db,
        source_type="CANONICAL",
        source_id=ctx["dispute_claim_id"],
    )
    assert len(snapshot_section["active_adjudications"]) == 1
    active_entry = snapshot_section["active_adjudications"][0]
    remit_evidence = active_entry["adjudication"]["evidence"]
    remit_service_line = remit_evidence["service_lines"][0]

    assert remit_service_line["payer_reported_allowed_amount"] is not None
    assert remit_service_line["payer_reported_allowed_amount"]["amount"] == reported_allowed

    # 3. Build canonical A02 analysis snapshot
    claim_dict = {
        "dispute_claim_id": str(ctx["dispute_claim_id"]),
        "dispute_id": str(uuid4()),
        "claim_number": "CLAIM-001",
        "opposing_organization_id": str(ctx["payer_organization_id"]),
        "organization_id": str(ctx["provider_organization_id"]),
        "billed_amount": "150.00",
        "allowed_amount": reported_allowed,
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
    raw_snapshot["accepted_remittance"] = snapshot_section

    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    analysis_id = uuid4()
    analysis_doc = {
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

    # 4. A03 Evidence Validation
    validation_result = validate_a02_evidence(analysis_doc)
    assert validation_result.status == "REMITTANCE_VERIFIED", validation_result.errors
    assert validation_result.is_reliable is True
    assert validation_result.has_verified_remittance is True

    # 5. A03 Service Line Evidence Adapter
    adapter_result = adapt_service_line_evidence(analysis_doc, validation_result)
    assert adapter_result.errors == ()
    assert len(adapter_result.payment_evidence) == 1

    payment_line = adapter_result.payment_evidence[0]
    assert payment_line.actual_allowed_amount == Decimal(reported_allowed)
    assert payment_line.actual_paid_amount == Decimal("100.00")
    assert payment_line.currency == "USD"
    assert payment_line.service_code == "99213"
    assert payment_line.acceptance_status == "ACCEPTED"
    assert payment_line.active_for_payment is True


def test_a03_adapter_rejects_remittance_without_reported_allowed_amount():
    """A03 service-line adapter rejects remittance when payer_reported_allowed_amount is missing."""
    # Build 835 without AMT segment
    _, raw_bytes = _build_835(service_amt_segments=[])
    db = MockMemoryDb()
    ctx = _setup_verified_test_context(db, artifact_bytes=raw_bytes)

    integrate_reviewed_remittance_to_canonical(
        db,
        artifact_id=ctx["artifact_id"],
        provider_organization_id=ctx["provider_organization_id"],
        authenticated_client_id="client-test",
        semantic_specification_version="x12-835-005010X221A1-verified-v1",
        raw_bytes=raw_bytes,
    )

    snapshot_section = accepted_remittance_snapshot(
        db,
        source_type="CANONICAL",
        source_id=ctx["dispute_claim_id"],
    )

    claim_dict = {
        "dispute_claim_id": str(ctx["dispute_claim_id"]),
        "dispute_id": str(uuid4()),
        "claim_number": "CLAIM-002",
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
    raw_snapshot["accepted_remittance"] = snapshot_section

    norm_snap, canonical_text, digest = canonicalize_snapshot(raw_snapshot)

    analysis_id = uuid4()
    analysis_doc = {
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

    validation_result = validate_a02_evidence(analysis_doc)
    assert validation_result.status == "REMITTANCE_VERIFIED", validation_result.errors

    adapter_result = adapt_service_line_evidence(analysis_doc, validation_result)
    # Must report limitation for missing payer_reported_allowed_amount and produce 0 payment evidence
    assert any("PAYER_REPORTED_ALLOWED_AMOUNT_MISSING" in lim for lim in adapter_result.limitations)
    assert len(adapter_result.payment_evidence) == 0
