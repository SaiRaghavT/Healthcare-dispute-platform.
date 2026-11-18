from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    PageExtraction,
    QPAAmountNormalizationRules,
    QPAEvidenceAssessmentResult,
    QPAExtractionResult,
    QPAResultAssembly,
    TextLocation,
    assemble_qpa_result,
    assess_qpa_evidence,
    identify_qpa_fields,
    normalize_qpa_fields,
    validate_qpa_fields,
)
from app.modules.payer_preidr.qpa_schemas import (
    PY05GraphError,
    QPAFinding,
    QPAValidationOutput,
)


COMPLETE = "QPA: 1250\nCurrency: USD\nSource: payer file\nMethodology: supplied method\nMethodology Version: v1"


def normalization(*texts, processing_status="completed", rules=None):
    documents = [DocumentReference(document_id=f"doc-{i}", filename=f"doc-{i}.pdf") for i in range(len(texts))]
    extraction = QPAExtractionResult(
        source_documents=documents or [DocumentReference(document_id="empty")],
        pages=[PageExtraction(source_document=doc, page_number=i + 1, extraction_method="pdf_text", text=text)
               for i, (doc, text) in enumerate(zip(documents, texts))],
        processing_status=processing_status,
        review_status="required" if processing_status != "completed" else "not_required",
        warnings=["Retained extraction warning."] if processing_status != "completed" else [],
    )
    return normalize_qpa_fields(identify_qpa_fields(extraction), rules)


def assessment(*texts, **kwargs):
    return assess_qpa_evidence(validate_qpa_fields(normalization(*(texts or (COMPLETE,)), **kwargs)))


def amount_field(result):
    return next(field for field in result.fields if field.field_name == "qpa_amount")


def update_candidate(source, index=0, **updates):
    fields = list(source.fields)
    field_index = next(i for i, field in enumerate(fields) if field.field_name == "qpa_amount")
    candidates = list(fields[field_index].candidates)
    candidates[index] = candidates[index].model_copy(update=updates)
    fields[field_index] = fields[field_index].model_copy(update={"candidates": candidates})
    return source.model_copy(update={"fields": fields})


def with_outcome(evidence, outcome):
    fields = [field.model_copy(update={"outcome": outcome, "review_required": outcome != "supported"})
              if field.field_name == "qpa_amount" else field for field in evidence.fields]
    return QPAEvidenceAssessmentResult(validation=evidence.validation, fields=fields,
                                       review_required=any(field.review_required for field in fields))


def core(status="pass", **updates):
    data = dict(status=status, claim_number="CLM-1", validated_qpa=Decimal("1250") if status == "pass" else None)
    data.update(updates)
    return QPAValidationOutput(**data)


def test_complete_result_is_scoped_pass_with_all_original_stages_and_no_selected_amount():
    evidence = assessment()
    before = evidence.model_dump(mode="python")
    result = assemble_qpa_result(evidence)

    assert result.status == "pass"
    assert result.human_review_required is False
    assert result.review_reasons == []
    assert result.findings == []
    assert result.evidence_assessment is evidence
    assert evidence.model_dump(mode="python") == before
    assert result.assessment_scope == "data_quality_and_evidence_only"
    assert result.rule_version == "qpa-result-assembly-v1"
    assert "validated_qpa" not in result.model_dump()
    assert result.qpa_validation is None
    assert all(field.validation_status == "not_evaluated" for field in evidence.validation.fields
               if field.field_name != "qpa_amount")


def test_missing_qpa_value_is_unknown_and_never_invented():
    evidence = assessment(COMPLETE.replace("QPA: 1250\n", ""))
    result = assemble_qpa_result(evidence)

    assert result.status == "unknown"
    assert result.human_review_required
    assert amount_field(result.evidence_assessment.validation).candidates == []
    assert "qpa_value_missing" in {finding.code for finding in result.findings}
    assert amount_field(result.evidence_assessment).outcome == "insufficient_evidence"


def test_invalid_structure_fails_even_when_source_text_is_supported():
    source = update_candidate(normalization(COMPLETE), candidate_index=7)
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    result = assemble_qpa_result(evidence)

    assert amount_field(evidence).outcome == "supported"
    assert result.status == "fail"
    assert result.human_review_required
    assert any("candidate_index_mismatch" in reason for reason in result.review_reasons)
    assert amount_field(result.evidence_assessment.validation).candidates[0].candidate_index == 7


def test_conflicting_amounts_keep_all_values_sources_and_upstream_findings():
    evidence = assessment(COMPLETE, COMPLETE.replace("1250", "1300"))
    before = evidence.model_dump(mode="python")
    result = assemble_qpa_result(evidence)

    assert result.status == "conflict"
    assert result.human_review_required
    candidates = amount_field(result.evidence_assessment.validation).candidates
    assert [item.normalized_value for item in candidates] == [Decimal("1250"), Decimal("1300")]
    assert [item.source_document.document_id for item in candidates] == ["doc-0", "doc-1"]
    assert result.evidence_assessment.model_dump(mode="python") == before


def test_conflicting_document_references_are_retained_without_selecting_one():
    source = normalization(COMPLETE)
    extraction = source.identification.extraction
    other = extraction.source_documents[0].model_copy(update={"filename": "competing.pdf"})
    extraction = extraction.model_copy(update={"source_documents": [*extraction.source_documents, other]})
    source = source.model_copy(update={"identification": source.identification.model_copy(update={"extraction": extraction})})
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    result = assemble_qpa_result(evidence)

    assert result.status == "conflict"
    assert amount_field(evidence).outcome == "conflicting"
    assert result.evidence_assessment.validation.normalization.identification.extraction.source_documents[-1] is other


def test_partial_evidence_keeps_both_references_and_requires_review():
    source = update_candidate(normalization(COMPLETE, COMPLETE), index=1, source_document=None)
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    result = assemble_qpa_result(evidence)

    assert amount_field(evidence).outcome == "partially_supported"
    # Missing provenance is also a structural invalidity; that FAIL is retained.
    assert result.status == "fail"
    assert result.human_review_required
    assert len(amount_field(result.evidence_assessment.validation).candidates) == 2
    assert any("partially_supported" in reason for reason in result.review_reasons)


@pytest.mark.parametrize("processing_status", ["partial", "pending", "failed"])
def test_incomplete_extraction_preserves_warning_and_cannot_pass(processing_status):
    evidence = assessment(processing_status=processing_status)
    result = assemble_qpa_result(evidence)

    assert result.status == "unknown"
    assert result.human_review_required
    assert evidence.validation.normalization.identification.extraction.warnings == ["Retained extraction warning."]
    assert "extraction_incomplete" in {item.code for item in result.findings}


@pytest.mark.parametrize("outcome,expected", [
    ("supported", "pass"),
    ("partially_supported", "unknown"),
    ("unsupported", "fail"),
    ("conflicting", "conflict"),
    ("insufficient_evidence", "unknown"),
    ("unable_to_assess", "unknown"),
])
def test_each_evidence_outcome_has_explicit_mapping_and_remains_available(outcome, expected):
    evidence = with_outcome(assessment(), outcome)
    result = assemble_qpa_result(evidence)

    assert result.status == expected
    assert amount_field(result.evidence_assessment).outcome == outcome
    assert result.human_review_required == (expected != "pass")


@pytest.mark.parametrize("outcome,evidence_status", [
    ("supported", "pass"), ("partially_supported", "unknown"),
    ("unsupported", "fail"), ("conflicting", "conflict"),
    ("insufficient_evidence", "unknown"), ("unable_to_assess", "unknown"),
])
@pytest.mark.parametrize("core_status", ["pass", "fail", "unknown", "conflict"])
def test_status_precedence_across_core_and_evidence(outcome, evidence_status, core_status):
    evidence = with_outcome(assessment(), outcome)
    core_result = core(core_status)
    result = assemble_qpa_result(evidence, qpa_validation=core_result)
    priority = ["conflict", "fail", "unknown", "pass"]

    assert result.status == min((evidence_status, core_status), key=priority.index)
    assert result.qpa_validation is core_result
    assert result.qpa_validation.status == core_status
    assert amount_field(result.evidence_assessment).outcome == outcome


def test_core_conflicting_observations_and_errors_are_preserved_exactly():
    finding = QPAFinding(code="qpa_values_conflict", status="conflict", message="Original conflict message.",
                         evidence_refs=["doc-0", "doc-1"])
    core_result = core("conflict", findings=[finding])
    errors = [PY05GraphError(category="system_error", message="Original upstream error.")]
    evidence = assessment()
    result = assemble_qpa_result(evidence, qpa_validation=core_result, upstream_errors=errors)

    assert result.status == "conflict"
    assert result.qpa_validation.findings == [finding]
    assert result.upstream_errors == errors
    assert any(finding.message in reason for reason in result.review_reasons)
    assert any(errors[0].message in reason for reason in result.review_reasons)
    assert QPAResultAssembly.model_validate_json(result.model_dump_json()) == result


def test_disagreement_between_core_amount_and_extracted_amount_is_not_silently_merged():
    core_result = core(validated_qpa=Decimal("1300"))
    result = assemble_qpa_result(assessment(), qpa_validation=core_result)

    assert result.status == "conflict"
    assert result.qpa_validation.validated_qpa == Decimal("1300")
    assert amount_field(result.evidence_assessment.validation).candidates[0].normalized_value == Decimal("1250")
    assert "qpa_result_amount_conflict" in {item.code for item in result.findings}


def test_core_review_requirement_survives_a_pass_without_authenticating_documents():
    core_result = core(evidence_refs=["doc-0"])
    result = assemble_qpa_result(assessment(), qpa_validation=core_result)

    assert result.status == "pass"
    assert result.human_review_required
    assert "Core PY-05 result requires human review." in result.review_reasons
    assert result.qpa_validation.evidence_verification.status == "unavailable"


def test_missing_evidence_stage_is_explicit_even_when_core_passed():
    result = assemble_qpa_result(None, qpa_validation=core())

    assert result.status == "unknown"
    assert result.human_review_required
    assert result.evidence_assessment is None
    assert "evidence_assessment_missing" in {item.code for item in result.findings}


@pytest.mark.parametrize("kwargs", [
    {"evidence_assessment": {}},
    {"evidence_assessment": "malformed"},
    {"evidence_assessment": None, "qpa_validation": {}},
    {"evidence_assessment": None, "upstream_errors": [{}]},
    {"evidence_assessment": None, "upstream_errors": "malformed"},
])
def test_malformed_service_inputs_are_explicitly_rejected(kwargs):
    with pytest.raises(TypeError):
        assemble_qpa_result(**kwargs)


def test_malformed_serialized_stage_cannot_be_deserialized_as_a_result():
    data = assemble_qpa_result(assessment()).model_dump(mode="json")
    data["evidence_assessment"]["fields"][0]["outcome"] = "legal_approval"

    with pytest.raises(ValidationError):
        QPAResultAssembly.model_validate(data)


@pytest.mark.parametrize("mode", ["empty", "duplicate"])
def test_missing_or_misaligned_stage_records_never_produce_vacuous_pass(mode):
    evidence = assessment()
    if mode == "empty":
        validation = evidence.validation.model_copy(update={"fields": []})
        evidence = evidence.model_copy(update={"validation": validation, "fields": [], "review_required": True})
    elif mode == "duplicate":
        validation = evidence.validation.model_copy(update={"fields": [evidence.validation.fields[0]] * 5})
        evidence = evidence.model_copy(update={"validation": validation, "fields": [evidence.fields[0]] * 5})
    result = assemble_qpa_result(evidence)

    assert result.status == "unknown"
    assert result.human_review_required
    assert "stage_fields_inconsistent" in {item.code for item in result.findings}
    assert result.evidence_assessment is evidence


def test_malformed_field_order_is_rejected_by_existing_stage_schema():
    evidence = assessment()
    evidence = evidence.model_copy(update={"fields": list(reversed(evidence.fields))})

    with pytest.raises(ValidationError, match="preserve input field order and names"):
        assemble_qpa_result(evidence)


def test_source_lineage_and_findings_remain_at_their_original_locations():
    evidence = assessment(COMPLETE, COMPLETE)
    result = assemble_qpa_result(evidence)
    original = evidence.validation
    retained = result.evidence_assessment.validation

    assert result.status == "unknown"  # Repeated candidates remain ambiguous.
    assert amount_field(evidence).outcome == "supported"
    assert retained is original
    assert retained.findings == original.findings
    candidates = amount_field(retained).candidates
    assert [item.page_number for item in candidates] == [1, 2]
    assert [item.extraction_method for item in candidates] == ["pdf_text", "pdf_text"]
    assert all(item.text_location == TextLocation(page_number=i + 1, start_offset=5, end_offset=9)
               for i, item in enumerate(candidates))
    assert all(item.raw_value == "1250" for item in candidates)
    assert all(item.findings for item in candidates)
    assert len(result.review_reasons) == len(set(result.review_reasons))


def test_structural_invalid_finding_is_not_hidden_by_upstream_ambiguity():
    source = update_candidate(normalization(COMPLETE, COMPLETE), candidate_index=7)
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    assert amount_field(evidence.validation).validation_status == "unknown"

    result = assemble_qpa_result(evidence)

    assert result.status == "fail"
    assert any("candidate_index_mismatch" in reason for reason in result.review_reasons)


def test_upstream_error_prevents_pass_and_is_not_reworded_or_dropped():
    error = PY05GraphError(category="validation_error", message="Original validation error.")
    result = assemble_qpa_result(assessment(), upstream_errors=[error])

    assert result.status == "unknown"
    assert result.upstream_errors == [error]
    assert result.upstream_errors[0] is error
    assert result.human_review_required


def test_core_pass_without_amount_cannot_make_assembly_pass():
    result = assemble_qpa_result(assessment(), qpa_validation=core(validated_qpa=None))

    assert result.status == "unknown"
    assert "core_qpa_value_missing" in {item.code for item in result.findings}


def test_decimal_precision_and_scale_survive_complete_assembly_json_round_trip():
    text = COMPLETE.replace("1250", "1234567890123456789012345.1234500")
    evidence = assessment(text, rules=QPAAmountNormalizationRules(decimal_separator="."))
    amount = Decimal("1234567890123456789012345.1234500")
    result = assemble_qpa_result(evidence, qpa_validation=core(validated_qpa=amount))
    restored = QPAResultAssembly.model_validate_json(result.model_dump_json())

    assert restored == result
    candidate = amount_field(restored.evidence_assessment.validation).candidates[0]
    assert isinstance(candidate.normalized_value, Decimal)
    assert candidate.normalized_value.as_tuple() == amount.as_tuple()
    assert restored.qpa_validation.validated_qpa.as_tuple() == amount.as_tuple()
    assert candidate.raw_value == "1234567890123456789012345.1234500"
    assert restored.status == "pass"


def test_result_schema_requires_review_flag_and_reasons_to_agree():
    data = assemble_qpa_result(None).model_dump(mode="python")
    data["human_review_required"] = False
    with pytest.raises(ValidationError, match="human_review_required must match"):
        QPAResultAssembly.model_validate(data)


def test_missing_optional_metadata_remains_evidence_insufficiency():
    result = assemble_qpa_result(assessment("QPA: 1250"))

    assert result.status == "unknown"
    assert amount_field(result.evidence_assessment).outcome == "supported"
    assert any("currency: evidence outcome is insufficient_evidence" in reason for reason in result.review_reasons)


@pytest.mark.parametrize("updates,expected_outcome", [
    ({"text_location": TextLocation(page_number=1, start_offset=0, end_offset=4)}, "unsupported"),
    ({"source_document": DocumentReference(document_id="missing")}, "unable_to_assess"),
])
def test_actual_source_mismatch_or_unavailable_page_retains_structural_failure(updates, expected_outcome):
    source = update_candidate(normalization(COMPLETE), **updates)
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    result = assemble_qpa_result(evidence)

    assert amount_field(evidence).outcome == expected_outcome
    assert result.status == "fail"
    assert result.human_review_required
    assert amount_field(result.evidence_assessment.validation).candidates[0].findings


def test_unevaluated_amount_cannot_be_treated_like_unevaluated_metadata_policy():
    evidence = assessment()
    fields = [field.model_copy(update={"validation_status": "not_evaluated"})
              if field.field_name == "qpa_amount" else field for field in evidence.validation.fields]
    evidence = evidence.model_copy(update={"validation": evidence.validation.model_copy(update={"fields": fields})})
    result = assemble_qpa_result(evidence)

    assert result.status == "unknown"
    assert "qpa_validation_not_evaluated" in {item.code for item in result.findings}


@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity"), "1250"])
def test_non_finite_or_non_decimal_normalized_amount_cannot_pass(value):
    source = update_candidate(normalization(COMPLETE), normalized_value=value)
    evidence = assess_qpa_evidence(validate_qpa_fields(source))
    result = assemble_qpa_result(evidence)

    assert result.status == "fail"
    assert "normalized_qpa_invalid" in {item.code for item in result.findings}
    assert amount_field(result.evidence_assessment.validation).candidates[0].normalized_value is value


def test_pdf_pipeline_to_assembled_result_keeps_original_evidence():
    import fitz

    from app.modules.payer_preidr.document_ingestion import extract_pdf_text

    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), COMPLETE)
        pdf_bytes = pdf.tobytes()
    document = DocumentReference(document_id="pdf-stage6", filename="source.pdf")
    extraction = extract_pdf_text(document, pdf_bytes)
    evidence = assess_qpa_evidence(validate_qpa_fields(normalize_qpa_fields(identify_qpa_fields(extraction))))
    result = assemble_qpa_result(evidence)

    assert result.status == "pass"
    assert result.evidence_assessment.validation.normalization.identification.extraction is extraction
    candidate = amount_field(result.evidence_assessment.validation).candidates[0]
    assert candidate.source_document == document
    assert candidate.page_number == 1
    assert candidate.extraction_method == "pdf_text"
    assert extraction.pages[0].text[candidate.text_location.start_offset:candidate.text_location.end_offset] == candidate.raw_value
