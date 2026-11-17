"""Unit tests for controlled CARC/RARC interpretation, payer policy configuration, and modular OCR."""

from decimal import Decimal
import pytest

from backend.app.modules.payer_preidr.services.carc_rarc_service import (
    CARC_EFFECTIVE_DATE,
    CARC_REFERENCE_SOURCE,
    CARC_REFERENCE_VERSION,
    interpret_code,
    interpret_reason_codes,
)
from backend.app.modules.payer_preidr.services.payer_config_service import (
    PayerPolicyConfig,
    load_payer_policy_config,
)
from backend.app.modules.payer_preidr.services.payment_validation_service import (
    validate_payment,
)
from backend.app.modules.payer_preidr.services.real_ocr_adapter import (
    ModularOCRAdapter,
    RealOCREngineUnavailableError,
)


def test_carc_official_code_interpretation():
    # CARC 45 is a standard contractual adjustment
    source_ref = {"field_name": "carc_codes", "document_id": "doc-eob-1", "page_number": 2, "value": "45"}
    result = interpret_code("CARC", "45", source_references=[source_ref])

    assert result.code == "45"
    assert result.extracted_code == "45"
    assert result.interpreted is True
    assert "contracted/legislated fee arrangement" in result.description
    assert result.category == "CONTRACTUAL_ADJUSTMENT"
    assert result.reference_source == CARC_REFERENCE_SOURCE
    assert result.reference_version == CARC_REFERENCE_VERSION
    assert result.effective_date == CARC_EFFECTIVE_DATE
    assert result.status == "INTERPRETED"
    assert result.review_required is False
    assert len(result.source_references) == 1
    assert result.source_references[0]["page_number"] == 2


def test_rarc_official_code_interpretation():
    # RARC N1 is an appeal alert
    result = interpret_code("RARC", "N1")
    assert result.code == "N1"
    assert result.interpreted is True
    assert "appeal this decision" in result.description.lower()
    assert result.category == "APPEAL_RIGHTS"
    assert result.status == "INTERPRETED"
    assert result.review_required is False


def test_carc_never_invents_unknown_meanings():
    # Code 999 does not exist in standard dictionary and must not be hallucinated
    result = interpret_code("CARC", "999")
    assert result.code == "999"
    assert result.interpreted is False
    assert result.description is None
    assert result.category is None
    assert result.status == "UNKNOWN_CODE"
    assert result.review_required is True


def test_carc_invalid_format_flagged():
    result = interpret_code("CARC", "45A")
    assert result.interpreted is False
    assert result.status == "INVALID_FORMAT"
    assert result.review_required is True


def test_interpret_reason_codes_aggregation():
    res = interpret_reason_codes("CARC", ["45", "999"])
    assert res.code_system == "CARC"
    assert res.codes == ["45", "999"]
    assert res.interpretation == "REVIEW_REQUIRED"
    assert res.unknown_codes == ["999"]
    assert res.review_required is True
    assert len(res.interpretations) == 2


def test_payment_validation_with_interpreted_carc():
    dispute = {
        "amount": "100.00",
        "billedAmount": "500.00",
        "allowedAmount": "400.00",
        "paidAmount": "350.00",
    }
    document_result = {
        "extracted_fields": {
            "billed_amount": Decimal("500.00"),
            "allowed_amount": Decimal("400.00"),
            "paid_amount": Decimal("350.00"),
            "carc_codes": ["45", "999"],
        },
        "source_references": [
            {"field_name": "carc_codes", "document_id": "doc-1", "page_number": 1, "value": "45"},
            {"field_name": "carc_codes", "document_id": "doc-1", "page_number": 1, "value": "999"},
        ],
    }
    reconciliation_result = {
        "status": "RECONCILED",
        "comparisons": {
            "billed_amount": {"status": "MATCH"},
            "allowed_amount": {"status": "MATCH"},
            "paid_amount": {"status": "MATCH"},
        },
    }
    validation_result = {"status": "VALID", "issues": []}

    # Run with interpret_reason_codes=True
    config = {"interpret_reason_codes": True}
    res = validate_payment(
        dispute=dispute,
        document_result=document_result,
        reconciliation_result=reconciliation_result,
        validation_result=validation_result,
        config=config,
    )

    carc_obs = res["reason_codes"]["CARC"]
    assert carc_obs["interpretation"] == "REVIEW_REQUIRED"
    assert "999" in carc_obs["unknown_codes"]
    assert any("Unknown CARC code '999'" in issue["message"] for issue in res["warnings"])
    assert res["review_required"] is True


def test_payer_policy_config_provenance_and_versioning():
    # Synthetic demo config
    demo_cfg = load_payer_policy_config(default_to_synthetic=True)
    assert demo_cfg.rule_provenance == "SYNTHETIC_DEMO"
    assert demo_cfg.policy_version == "2026.1-DEMO"
    assert demo_cfg.is_synthetic_demo is True

    # Custom configured profile
    custom_json = """
    {
        "payer_id": "PAYER-ACME-01",
        "payer_name": "Acme Health Insurance",
        "policy_version": "2026.V2",
        "effective_date": "2026-07-01",
        "payment_rules": {
            "comparison_tolerance": "0.05",
            "paid_must_not_exceed_allowed": true
        }
    }
    """
    custom_cfg = load_payer_policy_config(raw_config=custom_json)
    assert custom_cfg.payer_id == "PAYER-ACME-01"
    assert custom_cfg.rule_provenance == "CONFIGURED"
    assert custom_cfg.policy_version == "2026.V2"
    assert custom_cfg.payment_rules.comparison_tolerance == Decimal("0.05")

    # Unconfigured fallback
    unconfigured = load_payer_policy_config(raw_config="", default_to_synthetic=False)
    assert unconfigured.rule_provenance == "NOT_CONFIGURED"
    assert unconfigured.policy_version == "NONE"


def test_modular_ocr_adapter_mock_fallback_and_engine_protection():
    from tests.unit.test_mock_ocr_adapter import _fixture_content

    adapter = ModularOCRAdapter(engine="auto")

    # Document with synthetic fixture marker routes safely to MockOCRAdapter
    fixture_content = _fixture_content("scanned-eob")
    result = adapter.extract("mock-ocr-eob.pdf", fixture_content, document_id="doc-test-1")
    assert result.extraction_mode == "MOCK_OCR"
    assert result.document_id == "doc-test-1"

    # Arbitrary non-fixture document without installed OCR engine raises explicit error
    non_fixture = b"Random binary image bytes without fixture marker"
    with pytest.raises(RealOCREngineUnavailableError) as exc_info:
        adapter.extract("scanned_receipt.jpg", non_fixture, document_id="doc-2")
    assert "Genuine OCR engine 'auto' is not configured or installed" in str(exc_info.value)
