from decimal import Decimal

import pytest

from app.modules.payer_preidr.agents import py05_qpa_validation
from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    QPAAmountNormalizationRules,
    QPAExtractionResult,
    QPAFieldIdentificationResult,
    QPAIdentifiedField,
    QPAIdentifiedFieldCandidate,
    TextLocation,
    identify_qpa_fields,
    normalize_qpa_fields,
)


_FIELD_NAMES = ("qpa_amount", "currency", "source", "methodology", "methodology_version")


def identified_candidate(field_name, raw_value, index=0, document_id="doc-1", page_number=2):
    start = 100 + index * 100
    return QPAIdentifiedFieldCandidate(
        field_name=field_name,
        source_document=DocumentReference(
            document_id=document_id, filename="qpa.pdf", media_type="application/pdf"
        ),
        page_number=page_number,
        text_location=TextLocation(
            page_number=page_number,
            start_offset=start,
            end_offset=start + len(raw_value),
        ),
        raw_value=raw_value,
        extraction_method="pdf_text",
        confidence=None,
    )


def make_identification(candidate_map=None, field_review=None, review_status="not_required", warnings=None):
    candidate_map = candidate_map or {}
    field_review = field_review or {}
    source = DocumentReference(document_id="doc-1", filename="qpa.pdf", media_type="application/pdf")
    extraction = QPAExtractionResult(
        source_documents=[source],
        processing_status="completed",
        review_status=review_status,
        warnings=warnings or [],
    )
    fields = []
    for name in _FIELD_NAMES:
        candidates = [
            identified_candidate(name, value, index=index)
            for index, value in enumerate(candidate_map.get(name, []))
        ]
        if not candidates:
            status = "not_found"
        elif len(candidates) == 1:
            status = "identified"
        elif len({item.raw_value for item in candidates}) == 1:
            status = "ambiguous"
        else:
            status = "conflict"
        fields.append(
            QPAIdentifiedField(
                field_name=name,
                status=status,
                candidates=candidates,
                review_required=field_review.get(name, status in {"ambiguous", "conflict"}),
                warnings=[f"Stage 3 warning for {name}"] if field_review.get(name) else [],
            )
        )
    return QPAFieldIdentificationResult(
        extraction=extraction,
        fields=fields,
        processing_status="completed",
        review_status=review_status,
        warnings=warnings or [],
    )


def normalized_field(result, field_name):
    return next(field for field in result.fields if field.field_name == field_name)


def test_digit_only_amount_normalizes_to_decimal_and_keeps_original_stage3_result():
    identification = make_identification({"qpa_amount": ["001250"]})

    result = normalize_qpa_fields(identification)
    amount = normalized_field(result, "qpa_amount")
    candidate = amount.candidates[0]

    assert result.identification is identification
    assert amount.identification_status == "identified"
    assert amount.normalization_status == "normalized"
    assert candidate.normalized_value == Decimal("1250")
    assert candidate.raw_value == "001250"
    assert candidate.normalization_rule_version == "qpa-amount-normalization-v1"


@pytest.mark.parametrize(
    "raw,expected",
    [("1234.56", Decimal("1234.56")), ("1,234.56", Decimal("1234.56"))],
)
def test_explicit_decimal_and_grouping_rules_normalize_supported_amounts(raw, expected):
    rules = QPAAmountNormalizationRules(
        decimal_separator=".", grouping_separator=",", rule_version="payer-format-v3"
    )
    result = normalize_qpa_fields(make_identification({"qpa_amount": [raw]}), rules)
    candidate = normalized_field(result, "qpa_amount").candidates[0]

    assert candidate.normalized_value == expected
    assert candidate.normalization_status == "normalized"
    assert candidate.normalization_rule_version == "payer-format-v3"


def test_explicit_comma_decimal_and_dot_grouping_rule_is_applied_as_configured():
    rules = QPAAmountNormalizationRules(decimal_separator=",", grouping_separator=".")
    result = normalize_qpa_fields(make_identification({"qpa_amount": ["1.234,56"]}), rules)

    assert normalized_field(result, "qpa_amount").candidates[0].normalized_value == Decimal("1234.56")


@pytest.mark.parametrize("raw", ["1,234", "1.234", "1,234.56"])
def test_punctuation_without_separator_rules_is_ambiguous_and_requires_review(raw):
    result = normalize_qpa_fields(make_identification({"qpa_amount": [raw]}))
    field = normalized_field(result, "qpa_amount")

    assert field.candidates[0].normalization_status == "ambiguous"
    assert field.candidates[0].normalized_value is None
    assert field.review_required is True
    assert result.review_status == "required"


def test_currency_symbols_are_not_converted_to_currency_codes():
    result = normalize_qpa_fields(
        make_identification({"currency": ["$"], "qpa_amount": ["$1,250.00"]})
    )

    currency = normalized_field(result, "currency").candidates[0]
    amount = normalized_field(result, "qpa_amount").candidates[0]
    assert currency.normalization_status == "unsupported"
    assert currency.normalized_value is None
    assert amount.normalization_status == "unsupported"
    assert normalized_field(result, "currency").review_required is True
    assert result.review_status == "required"


@pytest.mark.parametrize(
    "raw,expected,status",
    [("USD", "USD", "unchanged"), ("usd", "USD", "normalized"), (" usd ", "USD", "normalized")],
)
def test_explicit_three_letter_currency_codes_are_format_normalized_only(raw, expected, status):
    result = normalize_qpa_fields(make_identification({"currency": [raw]}))
    candidate = normalized_field(result, "currency").candidates[0]

    assert candidate.normalized_value == expected
    assert candidate.normalization_status == status
    assert candidate.raw_value == raw
    assert "not verified" in candidate.warnings[0]


@pytest.mark.parametrize(
    "raw,rules",
    [
        ("12,34,56", QPAAmountNormalizationRules(decimal_separator=".", grouping_separator=",")),
        ("1250 dollars", QPAAmountNormalizationRules()),
    ],
)
def test_malformed_or_unsupported_amounts_are_not_normalized(raw, rules):
    candidate = normalized_field(
        normalize_qpa_fields(make_identification({"qpa_amount": [raw]}), rules), "qpa_amount"
    ).candidates[0]

    assert candidate.normalization_status == "unsupported"
    assert candidate.normalized_value is None
    assert candidate.review_required is True


def test_missing_fields_have_field_level_missing_status_without_candidate_records():
    result = normalize_qpa_fields(make_identification(field_review={"qpa_amount": True}))

    amount = normalized_field(result, "qpa_amount")
    currency = normalized_field(result, "currency")
    assert amount.normalization_status == "missing"
    assert amount.candidates == []
    assert amount.review_required is True
    assert currency.normalization_status == "missing"
    assert currency.candidates == []
    assert currency.review_required is False


def test_repeated_candidates_keep_order_indexes_raw_values_and_provenance():
    raw_values = [" 100 ", "100 "]
    identification = make_identification({"qpa_amount": raw_values}, review_status="required")
    result = normalize_qpa_fields(identification)
    candidates = normalized_field(result, "qpa_amount").candidates

    assert [item.candidate_index for item in candidates] == [0, 1]
    assert [item.raw_value for item in candidates] == raw_values
    assert [item.source_document.document_id for item in candidates] == ["doc-1", "doc-1"]
    assert [item.page_number for item in candidates] == [2, 2]
    assert [item.extraction_method for item in candidates] == ["pdf_text", "pdf_text"]
    assert [item.text_location.start_offset for item in candidates] == [100, 200]
    assert [item.text_location.end_offset for item in candidates] == [105, 204]
    assert result.review_status == "required"


def test_conflicting_candidates_remain_conflict_and_are_not_selected():
    identification = make_identification(
        {"qpa_amount": ["100.00", "200.00"]},
        field_review={"qpa_amount": True},
        review_status="required",
    )
    result = normalize_qpa_fields(
        identification,
        QPAAmountNormalizationRules(decimal_separator="."),
    )
    field = normalized_field(result, "qpa_amount")

    assert field.identification_status == "conflict"
    assert field.normalization_status == "conflict"
    assert [item.normalized_value for item in field.candidates] == [Decimal("100.00"), Decimal("200.00")]
    assert len(field.candidates) == 2


def test_stage3_warnings_and_review_status_are_inherited():
    identification = make_identification(
        {"qpa_amount": ["12,34"]},
        review_status="required",
        warnings=["Stage 3 extraction requires review."],
    )

    result = normalize_qpa_fields(identification)

    assert result.identification is identification
    assert result.review_status == "required"
    assert "Stage 3 extraction requires review." in result.warnings
    assert result.fields[0].candidates[0].review_required is True


def test_real_stage3_output_is_accepted_and_source_metadata_remains_unchanged():
    source = DocumentReference(document_id="doc-stage3")
    text = "QPA: 700"
    from app.modules.payer_preidr.document_ingestion import PageExtraction

    extraction = QPAExtractionResult(
        source_documents=[source],
        pages=[PageExtraction(
            source_document=source,
            page_number=4,
            extraction_method="pdf_text",
            text=text,
        )],
        processing_status="completed",
        review_status="not_required",
    )
    stage3 = identify_qpa_fields(extraction)
    result = normalize_qpa_fields(stage3)
    candidate = normalized_field(result, "qpa_amount").candidates[0]

    assert candidate.raw_value == "700"
    assert candidate.source_document.document_id == "doc-stage3"
    assert candidate.page_number == 4
    assert candidate.text_location.start_offset == 5
    assert candidate.text_location.end_offset == 8


def test_normalization_never_invokes_py05_or_returns_validation_outcomes(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("PY-05 must not be invoked during normalization")

    monkeypatch.setattr(py05_qpa_validation, "run_py05", fail_if_called)
    result = normalize_qpa_fields(make_identification({"qpa_amount": ["100"]}))

    assert not hasattr(result, "status")
    assert normalized_field(result, "qpa_amount").candidates[0].normalized_value == Decimal("100")


def test_normalization_rules_reject_identical_separators():
    with pytest.raises(ValueError):
        QPAAmountNormalizationRules(decimal_separator=".", grouping_separator=".")
