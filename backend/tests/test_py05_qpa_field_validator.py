from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents import py05_qpa_validation
from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    PageExtraction,
    QPAExtractionResult,
    TextLocation,
    identify_qpa_fields,
    normalize_qpa_fields,
    validate_qpa_fields,
)
from app.modules.payer_preidr.document_ingestion.qpa_normalization_schemas import (
    NormalizedFieldCandidate,
)
from app.modules.payer_preidr.document_ingestion.qpa_field_validation_schemas import (
    QPAFieldValidationResult,
    ValidatedQPAFieldCandidate,
)


def stage4(
    text,
    *,
    document_id="doc-validation",
    extraction_review="not_required",
    processing_status="completed",
):
    document = DocumentReference(document_id=document_id, filename="source.pdf", media_type="application/pdf")
    extraction = QPAExtractionResult(
        source_documents=[document],
        pages=[PageExtraction(
            source_document=document,
            page_number=2,
            extraction_method="pdf_text",
            text=text,
        )],
        processing_status=processing_status,
        review_status=extraction_review,
        warnings=["PDF text extraction warning."] if extraction_review == "required" else [],
    )
    return normalize_qpa_fields(identify_qpa_fields(extraction))


def field(result, name):
    return next(item for item in result.fields if item.field_name == name)


def replace_candidate(normalization, field_name, candidate_update):
    fields = list(normalization.fields)
    position = next(index for index, item in enumerate(fields) if item.field_name == field_name)
    target_field = fields[position]
    changed_candidate = target_field.candidates[0].model_copy(update=candidate_update)
    fields[position] = target_field.model_copy(update={"candidates": [changed_candidate]})
    return normalization.model_copy(update={"fields": fields})


def replace_first_candidate_preserving_all(normalization, field_name, candidate_update):
    fields = list(normalization.fields)
    position = next(index for index, item in enumerate(fields) if item.field_name == field_name)
    target_field = fields[position]
    candidates = list(target_field.candidates)
    candidates[0] = candidates[0].model_copy(update=candidate_update)
    fields[position] = target_field.model_copy(update={"candidates": candidates})
    return normalization.model_copy(update={"fields": fields})


def test_valid_normalized_qpa_amount_is_structurally_valid():
    result = validate_qpa_fields(stage4("QPA: 1250"))

    amount = field(result, "qpa_amount")
    candidate = amount.candidates[0]
    assert result.processing_status == "completed"
    assert result.rule_version == "qpa-structural-validation-v1"
    assert result.validation_scope == "normalization_contract_only"
    assert amount.validation_status == "structurally_valid"
    assert candidate.validation_status == "structurally_valid"
    assert candidate.normalized_value == Decimal("1250")
    assert result.findings == []


@pytest.mark.parametrize(
    "normalized_value,expected_code",
    [
        (Decimal("NaN"), "normalized_amount_non_finite"),
        ("1250", "normalized_amount_type_invalid"),
    ],
)
def test_non_finite_or_wrong_type_normalized_amount_is_finding(normalized_value, expected_code):
    malformed = replace_candidate(
        stage4("QPA: 1250"), "qpa_amount", {"normalized_value": normalized_value}
    )

    result = validate_qpa_fields(malformed)

    assert field(result, "qpa_amount").validation_status == "invalid"
    assert field(result, "qpa_amount").candidates[0].validation_status == "invalid"
    assert expected_code in {finding.code for finding in result.findings}
    assert result.review_status == "required"


def test_candidate_index_mismatch_is_reported_without_rewriting_index():
    malformed = replace_candidate(stage4("QPA: 1250"), "qpa_amount", {"candidate_index": 4})

    result = validate_qpa_fields(malformed)
    candidate = field(result, "qpa_amount").candidates[0]

    assert candidate.candidate_index == 4
    assert candidate.validation_status == "invalid"
    assert "candidate_index_mismatch" in {finding.code for finding in result.findings}


def test_same_length_offsets_must_point_to_exact_source_page_text():
    malformed = replace_candidate(
        stage4("QPA: 1250"),
        "qpa_amount",
        {"text_location": TextLocation.model_construct(page_number=2, start_offset=4, end_offset=8)},
    )

    result = validate_qpa_fields(malformed)

    assert "raw_text_offset_mismatch" in {finding.code for finding in result.findings}
    assert field(result, "qpa_amount").candidates[0].validation_status == "invalid"


def test_candidate_field_name_mismatch_is_reported_and_preserved():
    malformed = replace_candidate(stage4("QPA: 1250"), "qpa_amount", {"field_name": "currency"})

    result = validate_qpa_fields(malformed)
    candidate = field(result, "qpa_amount").candidates[0]

    assert candidate.field_name == "currency"
    assert candidate.validation_status == "invalid"
    assert "candidate_field_name_mismatch" in {finding.code for finding in result.findings}


def test_normalized_amount_requires_its_normalization_rule_version():
    malformed = replace_candidate(
        stage4("QPA: 1250"), "qpa_amount", {"normalization_rule_version": None}
    )

    result = validate_qpa_fields(malformed)

    assert "normalization_rule_version_missing" in {finding.code for finding in result.findings}
    assert field(result, "qpa_amount").validation_status == "invalid"


def test_source_text_cannot_claim_unapproved_canonicalization():
    malformed = replace_candidate(
        stage4("QPA: 1250\nSource: payer record"),
        "source",
        {"normalization_status": "normalized", "normalized_value": "PAYER"},
    )

    result = validate_qpa_fields(malformed)

    assert "metadata_canonicalization_not_configured" in {finding.code for finding in result.findings}
    assert field(result, "source").validation_status == "invalid"


@pytest.mark.parametrize(
    "update,expected_code",
    [
        ({"source_document": None}, "source_document_missing"),
        ({"text_location": None}, "text_location_missing"),
        (
            {"text_location": TextLocation.model_construct(page_number=2, start_offset=None, end_offset=None)},
            "text_offsets_missing",
        ),
        (
            {"text_location": TextLocation.model_construct(page_number=2, start_offset=5, end_offset=99)},
            "raw_text_offset_length_mismatch",
        ),
        (
            {"text_location": TextLocation.model_construct(page_number=3, start_offset=5, end_offset=9)},
            "location_page_mismatch",
        ),
    ],
)
def test_missing_or_invalid_provenance_is_reported(update, expected_code):
    malformed = replace_candidate(stage4("QPA: 1250"), "qpa_amount", update)

    result = validate_qpa_fields(malformed)

    assert field(result, "qpa_amount").candidates[0].validation_status == "invalid"
    assert expected_code in {finding.code for finding in result.findings}
    assert result.review_status == "required"


def test_missing_qpa_is_field_level_not_present_without_artificial_candidate():
    result = validate_qpa_fields(stage4("No QPA amount is labeled."))

    amount = field(result, "qpa_amount")
    assert amount.validation_status == "not_present"
    assert amount.candidates == []
    assert amount.review_required is True
    assert result.review_status == "required"


@pytest.mark.parametrize(
    "identification_status,normalization_status",
    [("not_found", "normalized"), ("identified", "missing")],
)
def test_missing_field_status_with_candidates_is_structurally_invalid_and_keeps_candidates(
    identification_status, normalization_status
):
    source = stage4("QPA: 1250")
    fields = list(source.fields)
    index = next(i for i, item in enumerate(fields) if item.field_name == "qpa_amount")
    fields[index] = fields[index].model_copy(update={
        "identification_status": identification_status,
        "normalization_status": normalization_status,
    })
    malformed = source.model_copy(update={"fields": fields})

    result = validate_qpa_fields(malformed)
    amount = field(result, "qpa_amount")

    assert amount.validation_status == "invalid"
    assert len(amount.candidates) == 1
    assert amount.candidates[0].validation_status == "invalid"
    assert "missing_field_has_candidates" in {item.code for item in amount.findings}
    assert "candidate_in_missing_field" in {item.code for item in amount.candidates[0].findings}


@pytest.mark.parametrize(
    "text,identification_status,expected_field_status,expected_candidate_status",
    [
        ("QPA: 1250", "conflict", "conflict", "conflict"),
        ("QPA: 1250", "ambiguous", "unknown", "unknown"),
        ("QPA: 1250", "identified", "invalid", "invalid"),
        ("No QPA amount is labeled.", "conflict", "conflict", None),
    ],
)
def test_upstream_status_precedes_missing_status_and_preserves_candidate_findings(
    text, identification_status, expected_field_status, expected_candidate_status
):
    source = stage4(text)
    if expected_candidate_status is not None:
        source = replace_first_candidate_preserving_all(
            source, "qpa_amount", {"candidate_index": 7}
        )
    fields = list(source.fields)
    index = next(i for i, item in enumerate(fields) if item.field_name == "qpa_amount")
    fields[index] = fields[index].model_copy(update={
        "identification_status": identification_status,
        "normalization_status": "missing",
    })
    malformed = source.model_copy(update={"fields": fields})

    result = validate_qpa_fields(malformed)
    amount = field(result, "qpa_amount")
    finding_codes = {item.code for item in amount.findings}

    assert amount.validation_status == expected_field_status
    assert ("missing_field_has_candidates" in finding_codes) == (expected_candidate_status is not None)
    if expected_candidate_status is None:
        assert amount.candidates == []
    else:
        candidate = amount.candidates[0]
        assert candidate.validation_status == expected_candidate_status
        assert candidate.candidate_index == 7
        assert "candidate_index_mismatch" in {item.code for item in candidate.findings}


@pytest.mark.parametrize(
    "text,upstream_status,expected_field_status,expected_candidate_status",
    [
        ("QPA: 100\nQPA: 200", "conflict", "conflict", "conflict"),
        ("QPA: 100\nQPA: 100", "ambiguous", "unknown", "unknown"),
    ],
)
def test_upstream_ambiguity_or_conflict_remains_visible_with_structural_findings(
    text, upstream_status, expected_field_status, expected_candidate_status
):
    malformed = replace_first_candidate_preserving_all(
        stage4(text), "qpa_amount", {"candidate_index": 7}
    )

    result = validate_qpa_fields(malformed)
    amount = field(result, "qpa_amount")

    assert amount.identification_status == upstream_status
    assert amount.validation_status == expected_field_status
    assert amount.candidates[0].validation_status == expected_candidate_status
    assert "candidate_index_mismatch" in {item.code for item in amount.candidates[0].findings}
    assert any(
        item.code in {"candidate_conflict_preserved", "field_normalization_inconclusive"}
        for item in amount.findings
    )


def test_missing_optional_metadata_does_not_create_new_review_requirement():
    result = validate_qpa_fields(stage4("QPA: 1250"))

    for name in ("currency", "source", "methodology", "methodology_version"):
        assert field(result, name).validation_status == "not_present"
        assert field(result, name).candidates == []
        assert field(result, name).review_required is False
    assert result.review_status == "not_required"


@pytest.mark.parametrize(
    "text,field_status,candidate_status",
    [
        ("QPA: 1.250", "unknown", "unknown"),  # Stage 4 separator ambiguity
        ("QPA: $1250", "unknown", "unknown"),  # Unsupported currency symbol in amount
        ("QPA: 1250\nQPA: 1250", "unknown", "unknown"),  # Repeated Stage 3 candidate
        ("QPA: 1250\nQPA: 1400", "conflict", "conflict"),
    ],
)
def test_ambiguous_conflicting_and_unsupported_candidates_are_preserved(text, field_status, candidate_status):
    source = stage4(text)

    result = validate_qpa_fields(source)
    amount = field(result, "qpa_amount")

    assert amount.validation_status == field_status
    assert all(item.validation_status == candidate_status for item in amount.candidates)
    assert len(amount.candidates) == len(field(source, "qpa_amount").candidates)
    assert all(item.review_required for item in amount.candidates)
    assert amount.review_required is True
    assert result.review_status == "required"


def test_negative_finite_decimal_is_not_a_stage5_business_failure():
    result = validate_qpa_fields(stage4("QPA: -5"))

    candidate = field(result, "qpa_amount").candidates[0]
    assert candidate.normalized_value == Decimal("-5")
    assert candidate.validation_status == "structurally_valid"
    assert field(result, "qpa_amount").validation_status == "structurally_valid"


def test_raw_normalized_values_order_provenance_warnings_and_review_are_preserved():
    text = "QPA: 100 \t\nQPA: 200"
    source = stage4(text, extraction_review="required")
    before = source.model_dump(mode="python")

    result = validate_qpa_fields(source)
    candidates = field(result, "qpa_amount").candidates

    assert result.normalization is source
    assert [item.candidate_index for item in candidates] == [0, 1]
    assert [item.raw_value for item in candidates] == ["100 \t", "200"]
    assert [item.normalized_value for item in candidates] == [Decimal("100"), Decimal("200")]
    assert [item.source_document.document_id for item in candidates] == ["doc-validation"] * 2
    assert [item.page_number for item in candidates] == [2, 2]
    assert [item.extraction_method for item in candidates] == ["pdf_text", "pdf_text"]
    assert [item.text_location.start_offset for item in candidates] == [5, 16]
    assert result.review_status == "required"
    assert "PDF text extraction warning." in result.warnings
    assert source.model_dump(mode="python") == before


def test_decimal_json_round_trip_preserves_values_and_provenance():
    result = validate_qpa_fields(stage4("QPA: 125075"))

    restored = QPAFieldValidationResult.model_validate_json(result.model_dump_json())

    assert restored.fields[0].candidates[0].normalized_value == Decimal("125075")
    assert restored.fields[0].candidates[0].text_location == result.fields[0].candidates[0].text_location


@pytest.mark.parametrize(
    "kind,value",
    [
        ("decimal", "1.25"),
        ("text", Decimal("1.25")),
        ("none", "not-none"),
        ("other", Decimal("1.25")),
    ],
)
def test_normalized_value_kind_must_match_value_type(kind, value):
    with pytest.raises(ValidationError):
        ValidatedQPAFieldCandidate(
            field_name="qpa_amount",
            candidate_index=0,
            raw_value="1.25",
            normalized_value=value,
            normalized_value_kind=kind,
            normalization_status="normalized",
            validation_status="invalid",
        )


@pytest.mark.parametrize(
    "kind,value",
    [("decimal", Decimal("1.25")), ("text", "value"), ("none", None), ("other", [1, "x"])],
)
def test_normalized_value_kind_accepts_matching_supported_value(kind, value):
    candidate = ValidatedQPAFieldCandidate(
        field_name="qpa_amount",
        candidate_index=0,
        raw_value="1.25",
        normalized_value=value,
        normalized_value_kind=kind,
        normalization_status="normalized",
        validation_status="invalid",
    )

    assert candidate.normalized_value_kind == kind


def test_invalid_input_schema_is_rejected_at_service_boundary():
    with pytest.raises(TypeError):
        validate_qpa_fields({"fields": []})


def test_normalizer_does_not_invoke_py05(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("PY-05 must not be called")

    monkeypatch.setattr(py05_qpa_validation, "run_py05", fail_if_called)

    result = validate_qpa_fields(stage4("QPA: 1250"))

    assert result.validation_scope == "normalization_contract_only"
    assert not hasattr(result, "validated_qpa")


def test_failed_or_partial_stage4_processing_status_is_preserved():
    source = stage4("QPA: 1250", processing_status="partial")

    result = validate_qpa_fields(source)

    assert result.processing_status == "partial"
