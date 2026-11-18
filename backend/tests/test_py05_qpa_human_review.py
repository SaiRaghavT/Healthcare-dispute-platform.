from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.document_ingestion import (
    DocumentReference,
    PageExtraction,
    QPAAmountNormalizationRules,
    QPAExtractionResult,
    assemble_qpa_result,
    assess_qpa_evidence,
    identify_qpa_fields,
    normalize_qpa_fields,
    validate_qpa_fields,
)
from app.modules.payer_preidr.qpa_human_review_schemas import (
    QPAHumanReviewPackage,
    QPAReviewDisposition,
    QPAReviewEvent,
    QPAReviewStatus,
)
from app.modules.payer_preidr.qpa_schemas import ClaimContext, QPAObservation, QPAValidationInput, QPAValidationOutput
from app.modules.payer_preidr.services.qpa_human_review_service import prepare_qpa_review, record_qpa_review_event


COMPLETE = "QPA: 1250\nCurrency: USD\nSource: payer file\nMethodology: supplied method\nMethodology Version: v1"
ACTION_TIME = datetime(2026, 11, 17, 10, 0, tzinfo=timezone.utc)
REVIEWERS = frozenset({"reviewer-1", "reviewer-2"})


def assembled(*texts, partial_reference=False, core=None, processing_status="completed"):
    texts = texts or (COMPLETE,)
    documents = [DocumentReference(document_id=f"doc-{i + 1}", filename=f"source-{i + 1}.pdf") for i in range(len(texts))]
    extraction = QPAExtractionResult(
        source_documents=documents,
        pages=[PageExtraction(source_document=doc, page_number=i + 1, text=text, extraction_method="pdf_text")
               for i, (doc, text) in enumerate(zip(documents, texts))],
        processing_status=processing_status,
        review_status="required" if processing_status != "completed" else "not_required",
        warnings=["Extraction incomplete."] if processing_status != "completed" else [],
    )
    source = normalize_qpa_fields(identify_qpa_fields(extraction), QPAAmountNormalizationRules(decimal_separator="."))
    if partial_reference:
        fields = list(source.fields)
        position = next(i for i, field in enumerate(fields) if field.field_name == "qpa_amount")
        candidates = list(fields[position].candidates)
        candidates[-1] = candidates[-1].model_copy(update={"source_document": None})
        fields[position] = fields[position].model_copy(update={"candidates": candidates})
        source = source.model_copy(update={"fields": fields})
    return assemble_qpa_result(assess_qpa_evidence(validate_qpa_fields(source)), qpa_validation=core)


def pending_package():
    return prepare_qpa_review(assembled(COMPLETE, COMPLETE.replace("1250", "1300")), assessment_id="assessment-1")


def action(package, status="IN_REVIEW", reviewer_id="reviewer-1", occurred_at=ACTION_TIME, **overrides):
    disposition = {"IN_REVIEW": None, "COMPLETED": "REVIEWED", "NEEDS_MORE_INFORMATION": "NEEDS_MORE_INFORMATION"}.get(status)
    values = dict(
        assessment_id=package.assessment_id, assessment_digest=package.assessment_digest,
        reviewer_id=reviewer_id, occurred_at=occurred_at, status=status, disposition=disposition,
        rationale="  Original human rationale.  ", notes="Original reviewer notes.", evidence_refs=("doc-1",),
    )
    values.update(overrides)
    return QPAReviewEvent(**values)


def record(package, event, **overrides):
    auth = dict(authenticated_subject=event.reviewer_id, authorized_reviewer_ids=REVIEWERS)
    auth.update(overrides)
    return record_qpa_review_event(package, event, **auth)


def started_package():
    package = pending_package()
    return record(package, action(package))


def test_valid_assessment_does_not_fabricate_review_identity_time_or_decision():
    assessment = assembled()
    package = prepare_qpa_review(assessment, assessment_id="assessment-1")

    assert assessment.human_review_required is False
    assert package.status == QPAReviewStatus.NOT_REQUIRED
    assert package.history == ()
    assert package.assessment.status == "pass"
    assert package.assessment.review_reasons == []
    assert package.claim_number is None
    assert package.processing_id is None
    assert package.qpa_input is None
    assert "reviewer_id" not in package.model_dump()
    assert "occurred_at" not in package.model_dump()


def test_conflicting_amounts_prepare_pending_review_without_selecting_one():
    package = pending_package()

    assert package.status == QPAReviewStatus.PENDING
    assert package.assessment.status == "conflict"
    assert package.history == ()
    field = next(field for field in package.assessment.evidence_assessment.validation.fields if field.field_name == "qpa_amount")
    assert [candidate.normalized_value for candidate in field.candidates] == [Decimal("1250"), Decimal("1300")]
    assert package.assessment.review_reasons


@pytest.mark.parametrize("kind,expected", [
    ("missing_evidence_stage", None),
    ("missing_amount", "insufficient_evidence"),
    ("partial_references", "partially_supported"),
    ("insufficient_metadata", "insufficient_evidence"),
    ("unavailable_extraction", "unable_to_assess"),
])
def test_review_requirement_and_reasons_come_unchanged_from_stage6(kind, expected):
    if kind == "missing_evidence_stage":
        assessment = assemble_qpa_result(None)
    elif kind == "missing_amount":
        assessment = assembled(COMPLETE.replace("QPA: 1250\n", ""))
    elif kind == "partial_references":
        assessment = assembled(COMPLETE, COMPLETE, partial_reference=True)
    elif kind == "insufficient_metadata":
        assessment = assembled("QPA: 1250")
    else:
        assessment = assembled(processing_status="failed")
    package = prepare_qpa_review(assessment, assessment_id="assessment-1")

    assert package.status == QPAReviewStatus.PENDING
    assert package.assessment.human_review_required == assessment.human_review_required
    assert package.assessment.review_reasons == assessment.review_reasons
    assert package.assessment.status == assessment.status
    if expected is not None:
        assert expected in {field.outcome for field in package.assessment.evidence_assessment.fields}


def test_review_is_pending_even_for_pass_when_stage6_requires_it():
    core = QPAValidationOutput(status="pass", claim_number="CLM-1", validated_qpa=Decimal("1250"), evidence_refs=["doc-1"])
    package = prepare_qpa_review(assembled(core=core), assessment_id="assessment-1")

    assert package.assessment.status == "pass"
    assert package.status == QPAReviewStatus.PENDING
    assert package.claim_number == "CLM-1"


def test_package_contains_original_observations_context_findings_and_source_lineage():
    core = QPAValidationOutput(status="unknown", claim_number="CLM-1")
    assessment = assembled(COMPLETE, COMPLETE.replace("1250", "1300"), core=core)
    original = QPAValidationInput(
        claim=ClaimContext(claim_number="CLM-1", billed_amount=Decimal("2000.000")),
        observations=[QPAObservation(amount=Decimal("1250.00"), evidence_refs=["doc-1"]),
                      QPAObservation(amount=Decimal("1300.00"), evidence_refs=["doc-2"])],
    )
    package = prepare_qpa_review(assessment, assessment_id="assessment-1", processing_id="processing-42", qpa_input=original)

    assert package.claim_number == "CLM-1"
    assert package.processing_id == "processing-42"
    assert package.qpa_input == original
    assert package.qpa_input is not original
    assert package.assessment == assessment
    assert package.assessment is not assessment
    validation = package.assessment.evidence_assessment.validation
    assert validation.findings
    assert any(field.findings for field in package.assessment.evidence_assessment.fields)
    amount = next(field for field in validation.fields if field.field_name == "qpa_amount")
    assert [candidate.source_document.document_id for candidate in amount.candidates] == ["doc-1", "doc-2"]
    assert [candidate.page_number for candidate in amount.candidates] == [1, 2]
    assert all(candidate.extraction_method == "pdf_text" for candidate in amount.candidates)
    assert all(candidate.text_location.start_offset == 5 for candidate in amount.candidates)
    assert len(validation.normalization.identification.extraction.pages) == 2


def test_authorized_reviewer_can_record_completed_disposition_without_overwriting_assessment():
    package = started_package()
    before = package.assessment.model_dump(mode="python")
    event = action(package, "COMPLETED", occurred_at=ACTION_TIME + timedelta(minutes=5))
    completed = record(package, event)

    assert completed.status == QPAReviewStatus.COMPLETED
    assert completed.history[-1] == event
    assert event.disposition == QPAReviewDisposition.REVIEWED
    assert completed.assessment.status == "conflict"
    assert completed.assessment.human_review_required is True
    assert completed.assessment.model_dump(mode="python") == before
    assert completed.history[-1].rationale == "  Original human rationale.  "
    assert completed.history[-1].notes == "Original reviewer notes."
    assert completed.history[-1].occurred_at == ACTION_TIME + timedelta(minutes=5)
    assert package.status == QPAReviewStatus.IN_REVIEW
    assert len(package.history) == 1


@pytest.mark.parametrize("reviewer_id", ["", "   ", None, 123, True])
def test_invalid_reviewer_identifiers_are_rejected(reviewer_id):
    with pytest.raises(ValidationError):
        action(pending_package(), reviewer_id=reviewer_id)


@pytest.mark.parametrize("missing", ["reviewer_id", "occurred_at", "rationale", "assessment_id", "assessment_digest"])
def test_human_action_has_no_implicit_identity_timestamp_rationale_or_reference(missing):
    data = action(pending_package()).model_dump(mode="python")
    del data[missing]
    with pytest.raises(ValidationError):
        QPAReviewEvent.model_validate(data)


@pytest.mark.parametrize("auth", [
    {"authenticated_subject": "other-subject"},
    {"authenticated_subject": ""},
    {"authenticated_subject": None},
    {"authorized_reviewer_ids": frozenset()},
    {"authorized_reviewer_ids": frozenset({"reviewer-2"})},
])
def test_unauthorized_or_impersonated_actions_do_not_change_review(auth):
    package = pending_package()
    with pytest.raises(PermissionError):
        record(package, action(package), **auth)
    assert package.status == QPAReviewStatus.PENDING
    assert package.history == ()


@pytest.mark.parametrize("allowlist", [None, "reviewer-1", ["reviewer-1"], {""}, {1}])
def test_malformed_authorization_context_is_rejected(allowlist):
    package = pending_package()
    with pytest.raises(TypeError):
        record(package, action(package), authorized_reviewer_ids=allowlist)


def test_needs_information_and_resumption_keep_full_history_and_allow_new_active_reviewer():
    started = started_package()
    needs_info = record(started, action(started, "NEEDS_MORE_INFORMATION", occurred_at=ACTION_TIME + timedelta(minutes=1)))
    resumed = record(needs_info, action(needs_info, reviewer_id="reviewer-2", occurred_at=ACTION_TIME + timedelta(minutes=2)))
    completed = record(resumed, action(resumed, "COMPLETED", reviewer_id="reviewer-2", occurred_at=ACTION_TIME + timedelta(minutes=3)))

    assert [event.status for event in completed.history] == [
        QPAReviewStatus.IN_REVIEW, QPAReviewStatus.NEEDS_MORE_INFORMATION,
        QPAReviewStatus.IN_REVIEW, QPAReviewStatus.COMPLETED,
    ]
    assert needs_info.status == QPAReviewStatus.NEEDS_MORE_INFORMATION
    assert completed.status == QPAReviewStatus.COMPLETED
    assert completed.assessment == started.assessment
    assert completed.assessment_digest == started.assessment_digest
    assert completed.history[1].disposition == QPAReviewDisposition.NEEDS_MORE_INFORMATION


@pytest.mark.parametrize("source,target", [
    ("NOT_REQUIRED", "IN_REVIEW"), ("PENDING", "COMPLETED"),
    ("PENDING", "NEEDS_MORE_INFORMATION"), ("IN_REVIEW", "IN_REVIEW"),
    ("NEEDS_MORE_INFORMATION", "COMPLETED"), ("COMPLETED", "IN_REVIEW"),
    ("COMPLETED", "COMPLETED"),
])
def test_invalid_review_transitions_are_rejected(source, target):
    if source == "NOT_REQUIRED":
        package = prepare_qpa_review(assembled(), assessment_id="assessment-1")
    elif source == "PENDING":
        package = pending_package()
    else:
        package = started_package()
        if source in {"COMPLETED", "NEEDS_MORE_INFORMATION"}:
            package = record(package, action(package, source, occurred_at=ACTION_TIME + timedelta(minutes=1)))
    before = package.model_dump(mode="python")
    with pytest.raises(ValidationError, match="invalid review transition"):
        record(package, action(package, target, occurred_at=ACTION_TIME + timedelta(minutes=2)))
    assert package.model_dump(mode="python") == before


def test_other_authorized_reviewer_cannot_finish_active_review():
    package = started_package()
    with pytest.raises(ValidationError, match="active reviewer"):
        record(package, action(package, "COMPLETED", reviewer_id="reviewer-2"))


@pytest.mark.parametrize("updates", [
    {"status": "COMPLETED", "disposition": None},
    {"status": "IN_REVIEW", "disposition": "REVIEWED"},
    {"status": "COMPLETED", "disposition": "NEEDS_MORE_INFORMATION"},
    {"status": "PENDING", "disposition": None},
    {"status": "COMPLETED", "disposition": "APPROVED"},
    {"rationale": "  "},
    {"occurred_at": ACTION_TIME.replace(tzinfo=None)},
])
def test_invalid_action_content_or_naive_timestamp_is_rejected(updates):
    with pytest.raises(ValidationError):
        action(pending_package(), **updates)


def test_backdated_action_is_rejected():
    package = started_package()
    with pytest.raises(ValidationError, match="chronological"):
        record(package, action(package, "COMPLETED", occurred_at=ACTION_TIME - timedelta(seconds=1)))


@pytest.mark.parametrize("updates", [
    {"assessment_id": "other-assessment"},
    {"assessment_digest": "0" * 64},
    {"evidence_refs": ("invented-document",)},
])
def test_wrong_assessment_or_invented_evidence_reference_is_rejected(updates):
    package = pending_package()
    with pytest.raises(ValidationError):
        record(package, action(package, **updates))


def test_event_changed_with_unvalidated_model_copy_is_rechecked():
    package = pending_package()
    event = action(package).model_copy(update={"reviewer_id": " "})
    with pytest.raises(ValidationError):
        record(package, event)


def test_snapshots_are_isolated_from_caller_mutations_and_checksum_detects_later_changes():
    original = assembled("QPA: 1250")
    package = prepare_qpa_review(original, assessment_id="assessment-1")
    original.review_reasons.append("Caller changed the original result.")
    assert "Caller changed the original result." not in package.assessment.review_reasons

    package.assessment.review_reasons.append("Changed snapshot.")
    with pytest.raises(ValidationError, match="checksum"):
        record(package, action(package))


def test_history_cannot_be_dropped_while_retaining_completed_state():
    started = started_package()
    completed = record(started, action(started, "COMPLETED"))
    data = completed.model_dump(mode="python")
    data["history"] = []
    with pytest.raises(ValidationError, match="review status must match"):
        QPAHumanReviewPackage.model_validate(data)


def test_serialized_audit_history_preserves_reviewer_rationale_references_and_timestamps():
    package = started_package()
    completed = record(package, action(package, "COMPLETED", occurred_at=ACTION_TIME + timedelta(minutes=1)))
    restored = QPAHumanReviewPackage.model_validate_json(completed.model_dump_json())

    assert restored == completed
    assert len(restored.history) == 2
    assert restored.history[-1].reviewer_id == "reviewer-1"
    assert restored.history[-1].evidence_refs == ("doc-1",)
    assert restored.history[-1].assessment_id == restored.assessment_id
    assert restored.history[-1].assessment_digest == restored.assessment_digest
    assert restored.assessment.status == "conflict"


def test_decimal_precision_and_scale_survive_review_package_and_history_serialization():
    amount = Decimal("1234567890123456789012345.1234500")
    original_input = QPAValidationInput(claim=ClaimContext(claim_number="CLM-1"), observations=[QPAObservation(amount=amount)])
    core = QPAValidationOutput(status="pass", claim_number="CLM-1", validated_qpa=amount, evidence_refs=["doc-1"])
    assessment = assembled(COMPLETE.replace("1250", str(amount)), core=core)
    package = prepare_qpa_review(assessment, assessment_id="assessment-1", qpa_input=original_input)
    started = record(package, action(package))
    completed = record(started, action(started, "COMPLETED"))
    restored = QPAHumanReviewPackage.model_validate_json(completed.model_dump_json())

    assert restored == completed
    candidate = next(field for field in restored.assessment.evidence_assessment.validation.fields if field.field_name == "qpa_amount").candidates[0]
    assert candidate.normalized_value.as_tuple() == amount.as_tuple()
    assert restored.qpa_input.observations[0].amount.as_tuple() == amount.as_tuple()
    assert restored.assessment.qpa_validation.validated_qpa.as_tuple() == amount.as_tuple()


@pytest.mark.parametrize("kwargs", [
    {"assessment": None}, {"assessment": {}}, {"assessment": "malformed"},
    {"assessment": "use_valid", "qpa_input": {}},
])
def test_empty_or_wrong_service_inputs_are_rejected(kwargs):
    if kwargs["assessment"] == "use_valid":
        kwargs = dict(kwargs, assessment=assembled())
    with pytest.raises(TypeError):
        prepare_qpa_review(**kwargs, assessment_id="assessment-1")


@pytest.mark.parametrize("assessment_id", [None, "", "  ", 42])
def test_missing_or_malformed_assessment_identifier_is_rejected(assessment_id):
    with pytest.raises(ValidationError):
        prepare_qpa_review(assembled(), assessment_id=assessment_id)


def test_claim_context_mismatch_is_rejected_without_changing_assessment():
    core = QPAValidationOutput(status="unknown", claim_number="CLM-1")
    assessment = assembled(core=core)
    original = QPAValidationInput(claim=ClaimContext(claim_number="OTHER"))
    with pytest.raises(ValidationError, match="claim must match"):
        prepare_qpa_review(assessment, assessment_id="assessment-1", qpa_input=original)
    assert assessment.qpa_validation.claim_number == "CLM-1"


def test_prep_requires_caller_identifier_and_record_requires_explicit_auth_context():
    with pytest.raises(TypeError):
        prepare_qpa_review(assembled())
    package = pending_package()
    with pytest.raises(TypeError):
        record_qpa_review_event(package, action(package))
    with pytest.raises(TypeError):
        record_qpa_review_event({}, action(package), authenticated_subject="reviewer-1", authorized_reviewer_ids=REVIEWERS)


def test_frozen_review_models_prevent_direct_status_or_decision_replacement():
    package = pending_package()
    with pytest.raises(ValidationError):
        package.status = QPAReviewStatus.COMPLETED
    event = action(package)
    with pytest.raises(ValidationError):
        event.reviewer_id = "reviewer-2"
