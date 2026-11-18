from decimal import Decimal
import pytest

from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import (
    check_claim_consistency,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)


def _base_fhir_claim(
    *,
    total: dict | None = None,
    line_net: dict | None = None,
    location: dict | None = None,
    extra_item_fields: dict | None = None,
) -> dict:
    item: dict = {
        "sequence": 1,
        "productOrService": {
            "coding": [{"system": "http://www.ama-assn.org/go/cpt", "code": "99213"}]
        },
        "servicedDate": "2026-11-01",
    }
    if line_net is not None:
        item["net"] = line_net
    if location is not None:
        item["locationCodeableConcept"] = location
    if extra_item_fields:
        item.update(extra_item_fields)

    payload: dict = {
        "resourceType": "Claim",
        "id": "CLM-TEST-NORM-001",
        "status": "active",
        "type": {"coding": [{"code": "professional"}]},
        "created": "2026-11-09",
        "item": [item],
    }
    if total is not None:
        payload["total"] = total
    return payload


def _to_fin_input(norm) -> ClaimFinancialInput:
    return ClaimFinancialInput(
        claim_id=norm.source_claim_id,
        billed_amount=norm.billed_amount,
        allowed_amount=norm.allowed_amount,
        paid_amount=norm.paid_amount,
        currency=norm.currency,
        lines=[
            LineFinancialInput(
                line_number=line.line_number,
                billed_amount=line.source_net_amount,
                currency=line.currency,
                service_code=line.service_code,
                service_date=line.service_date,
                units=line.units,
            )
            for line in norm.lines
        ],
    )


def test_a01_total_and_line_match_preserves_currency():
    payload = _base_fhir_claim(
        total={"value": 250.0, "currency": "eur"},
        line_net={"value": 250.0, "currency": "EUR"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("250.0")
    assert norm.currency == "EUR"
    assert norm.lines[0].source_net_amount == Decimal("250.0")
    assert norm.lines[0].currency == "EUR"
    assert norm.claim_type == "professional"
    assert str(norm.date_of_service) == "2026-11-01"

    fin = calculate_claim_financials(_to_fin_input(norm))
    cons = check_claim_consistency(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "HEADER"
    assert fin.currency == "EUR"
    assert cons.billed_consistency.status == "PERFECT_MATCH"


def test_a01_total_and_line_mismatch_preserves_both_and_reports_discrepancy():
    payload = _base_fhir_claim(
        total={"value": 300.0, "currency": "USD"},
        line_net={"value": 250.0, "currency": "USD"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("300.0")
    assert norm.lines[0].source_net_amount == Decimal("250.0")

    fin = calculate_claim_financials(_to_fin_input(norm))
    cons = check_claim_consistency(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("300.00")
    assert fin.total_billed_lines == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("300.00")
    assert fin.billed_amount_source == "HEADER"
    assert cons.billed_consistency.status == "MATERIAL_DISCREPANCY"
    assert cons.billed_consistency.delta == Decimal("50.00")


def test_a01_missing_total_with_line_amount_derives_without_header():
    payload = _base_fhir_claim(
        total=None,
        line_net={"value": 250.0, "currency": "USD"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount is None
    assert norm.currency is None
    assert norm.lines[0].source_net_amount == Decimal("250.0")

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.total_billed_header is None
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "DERIVED_FROM_LINES"


def test_a01_total_present_with_missing_line_amount_preserves_header():
    payload = _base_fhir_claim(
        total={"value": 250.0, "currency": "USD"},
        line_net=None,
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("250.0")
    assert norm.lines[0].source_net_amount is None

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "HEADER"


def test_a01_both_header_and_line_missing_keeps_billed_unavailable():
    payload = _base_fhir_claim(total=None, line_net=None)
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount is None
    assert norm.lines[0].source_net_amount is None

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.billed_amount_effective is None
    assert fin.billed_amount_source == "UNAVAILABLE"


def test_a01_missing_or_invalid_currency_never_invents_usd():
    missing_curr = _base_fhir_claim(total={"value": 250.0}, line_net={"value": 250.0})
    norm_missing = normalize_fhir_claim(missing_curr, "TEST_PORTAL")
    assert norm_missing.currency is None
    assert norm_missing.lines[0].currency is None
    val_missing = validate_claim_business_rules(norm_missing)
    assert any(w.code == "MISSING_HEADER_CURRENCY" for w in val_missing.warnings)
    assert any(w.code == "MISSING_CURRENCY" for w in val_missing.warnings)

    bad_curr = _base_fhir_claim(
        total={"value": 250.0, "currency": "DOLLARS"},
        line_net={"value": 250.0, "currency": "US"},
    )
    norm_bad = normalize_fhir_claim(bad_curr, "TEST_PORTAL")
    val_bad = validate_claim_business_rules(norm_bad)
    assert val_bad.is_valid is False
    assert sum(1 for e in val_bad.errors if e.code == "INVALID_CURRENCY_FORMAT") == 2


def test_a01_pos_normalization_unsupported_and_conflict():
    # Valid recognized single digit zero-padded -> "02"
    pos_valid = normalize_fhir_claim(
        _base_fhir_claim(location={"coding": [{"code": "2"}]}),
        "TEST_PORTAL",
    )
    assert pos_valid.lines[0].place_of_service == "02"
    assert pos_valid.lines[0].place_of_service_raw == "2"
    assert pos_valid.lines[0].place_of_service_status == "VALID"

    # Unsupported code
    pos_bad = normalize_fhir_claim(
        _base_fhir_claim(location={"coding": [{"code": "XYZ"}]}),
        "TEST_PORTAL",
    )
    assert pos_bad.lines[0].place_of_service is None
    assert pos_bad.lines[0].place_of_service_raw == "XYZ"
    assert pos_bad.lines[0].place_of_service_status == "UNSUPPORTED"
    val_bad = validate_claim_business_rules(pos_bad)
    assert any(w.code == "UNSUPPORTED_PLACE_OF_SERVICE" for w in val_bad.warnings)

    # Conflicting codes on same item
    pos_conflict = normalize_fhir_claim(
        _base_fhir_claim(
            location={"coding": [{"code": "11"}, {"code": "23"}]},
        ),
        "TEST_PORTAL",
    )
    assert pos_conflict.lines[0].place_of_service is None
    assert pos_conflict.lines[0].place_of_service_status == "CONFLICT"
    assert "11" in pos_conflict.lines[0].place_of_service_raw
    assert "23" in pos_conflict.lines[0].place_of_service_raw
    val_conflict = validate_claim_business_rules(pos_conflict)
    assert any(w.code == "CONFLICTING_PLACE_OF_SERVICE" for w in val_conflict.warnings)

    # Unknown extra FHIR fields preserved cleanly
    extra_norm = normalize_fhir_claim(
        _base_fhir_claim(extra_item_fields={"unknownCustomTag": "preserve-me"}),
        "TEST_PORTAL",
    )
    assert extra_norm.raw_source["item"][0]["unknownCustomTag"] == "preserve-me"



def test_a01_reference_validation_distinguishes_missing_not_found_inactive_ambiguous_resolved():
    from uuid import uuid4
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
        validate_claim_references,
    )
    from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
    from backend.app.modules.provider_preidr.schemas.validation import (
        ReferenceCandidate,
        ReferenceDirectory,
    )

    valid_dir = ReferenceDirectory(
        patients={
            "PAT-OK": [ReferenceCandidate(entity_id=uuid4(), is_active=True)],
            "PAT-INACT": [ReferenceCandidate(entity_id=uuid4(), is_active=False)],
            "PAT-DUP": [
                ReferenceCandidate(entity_id=uuid4(), is_active=True),
                ReferenceCandidate(entity_id=uuid4(), is_active=True),
            ],
        },
        organizations={
            "PRV-OK": [ReferenceCandidate(entity_id=uuid4(), organization_type="PROVIDER", is_active=True)],
            "PAY-OK": [ReferenceCandidate(entity_id=uuid4(), organization_type="PAYER", is_active=True)],
        },
    )

    # 1. Missing all references
    missing_payload = _base_fhir_claim()
    missing_norm = normalize_fhir_claim(missing_payload, "PORTAL")
    res_missing = validate_claim_references(missing_norm, valid_dir)
    assert res_missing.is_valid is False
    assert res_missing.reference_status == "MISSING_REQUIRED_REFERENCES"
    assert res_missing.patient_status == "MISSING"
    assert res_missing.provider_status == "MISSING"
    assert res_missing.payer_status == "MISSING"

    # Verify ClaimIntake ORM property computes the same granular status cleanly
    orm_missing = ClaimIntake(
        source_system="Provider Portal",
        source_claim_id="TEST-REF-PROP",
        intake_status="REFERENCE_FAILED",
        raw_source=missing_payload,
        validation_result={"reference_validation": res_missing.model_dump(mode="json")},
    )
    assert orm_missing.reference_status == "MISSING_REQUIRED_REFERENCES"
    assert orm_missing.reference_summary["patient_status"] == "MISSING"

    # 2. Not found
    nf_payload = _base_fhir_claim()
    nf_payload.update({
        "patient": {"reference": "Patient/PAT-404"},
        "provider": {"reference": "Organization/PRV-OK"},
        "insurer": {"reference": "Organization/PAY-OK"},
    })
    res_nf = validate_claim_references(normalize_fhir_claim(nf_payload, "PORTAL"), valid_dir)
    assert res_nf.reference_status == "REFERENCE_NOT_FOUND"
    assert res_nf.patient_status == "NOT_FOUND"
    assert res_nf.provider_status == "RESOLVED"
    assert res_nf.payer_status == "RESOLVED"

    # 3. Inactive
    inact_payload = dict(nf_payload, patient={"reference": "Patient/PAT-INACT"})
    res_inact = validate_claim_references(normalize_fhir_claim(inact_payload, "PORTAL"), valid_dir)
    assert res_inact.reference_status == "REFERENCE_INACTIVE"
    assert res_inact.patient_status == "INACTIVE"

    # 4. Ambiguous
    amb_payload = dict(nf_payload, patient={"reference": "Patient/PAT-DUP"})
    res_amb = validate_claim_references(normalize_fhir_claim(amb_payload, "PORTAL"), valid_dir)
    assert res_amb.reference_status == "REFERENCE_AMBIGUOUS"
    assert res_amb.patient_status == "AMBIGUOUS"

    # 5. Resolved
    ok_payload = dict(nf_payload, patient={"reference": "Patient/PAT-OK"})
    res_ok = validate_claim_references(normalize_fhir_claim(ok_payload, "PORTAL"), valid_dir)
    assert res_ok.is_valid is True
    assert res_ok.reference_status == "RESOLVED"
    assert res_ok.patient_status == "RESOLVED"
