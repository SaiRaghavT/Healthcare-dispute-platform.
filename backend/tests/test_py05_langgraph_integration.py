from decimal import Decimal

import fitz
import pytest

from app.modules.payer_preidr.document_ingestion import (
    QPAResultAssembly, assemble_qpa_result, assess_qpa_evidence, identify_qpa_fields,
    normalize_qpa_fields, validate_qpa_fields,
)
from app.modules.payer_preidr.agents.py05_qpa_validation import run_py05
from app.modules.payer_preidr.graph import orchestrator, py05
from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import AgentRunStatus, OrchestratorResponse
from app.modules.payer_preidr.graph.py05 import build_py05_graph
from app.modules.payer_preidr.graph.py05_schemas import PY05DocumentProcessingResult
from app.modules.payer_preidr.qpa_human_review_schemas import QPAReviewStatus
from app.modules.payer_preidr.qpa_schemas import QPAValidationInput, QPAValidationOutput


COMPLETE = "QPA: 1250\nCurrency: USD\nSource: payer file\nMethodology: supplied method\nMethodology Version: v1"
CLAIM = "CL-101"
DISPUTE = "00000000-0000-0000-0000-000000000101"


def pdf_bytes(*pages):
    with fitz.open() as pdf:
        for text in pages:
            pdf.new_page().insert_text((72, 72), text)
        return pdf.tobytes()


def core_input(amount=Decimal("1250"), **observation_overrides):
    observation = dict(amount=amount, currency="USD", source="payer file", methodology="supplied method", methodology_version="v1")
    observation.update(observation_overrides)
    return QPAValidationInput.model_validate({"claim": {"claim_number": CLAIM, "currency": "USD"}, "observations": [observation]})


def document_input(*texts):
    return {"assessment_id": "assessment-8", "processing_id": "processing-8", "amount_rules": {"decimal_separator": "."},
            "documents": [{"source_document": {"document_id": f"doc-{i + 1}", "filename": f"source-{i + 1}.pdf", "media_type": "application/pdf"},
                           "pdf_bytes": pdf_bytes(text)} for i, text in enumerate(texts or (COMPLETE,))]}


def invoke(*texts, payload=None, document_request=None):
    return build_py05_graph().invoke({"qpa_validation_input": payload or core_input(),
                                     "qpa_document_input": document_request if document_request is not None else document_input(*texts)})


def orchestrator_request(documents=None):
    context = {"dispute_id": DISPUTE, "correlation_id": "stage8-correlation"}
    request = {**context, "py05_input": core_input(), "py07_input": context, "py08_input": {**context, "events": []},
               "py11_input": {**context, "line_items": [{"line_item_id": "line-1"}]},
               "py12_input": {**context, "financials": {"currency": "USD"}, "scenarios": []},
               "py13_context": {**context, "claim_number": CLAIM}, "py15_context": {**context, "claim_number": CLAIM},
               "py16_context": context}
    if documents is not None:
        request["py05_document_input"] = documents
    return request


def test_complete_pdf_flow_returns_typed_assembly_and_supported_source_evidence():
    state = invoke()
    detail = state["qpa_document_result"]

    assert isinstance(detail, PY05DocumentProcessingResult)
    assert detail.assembly.status == "pass"
    assert state["qpa_validation_result"]["status"] == "pass"
    assert all(field.outcome == "supported" for field in detail.evidence_assessment.fields)
    assert detail.assembly.evidence_assessment is detail.evidence_assessment
    assert detail.evidence_assessment.validation is detail.validation
    assert detail.validation.normalization is detail.normalization
    assert detail.normalization.identification is detail.identification
    assert detail.identification.extraction is detail.extraction
    assert detail.assessment_id == "assessment-8"
    assert detail.processing_id == "processing-8"
    assert detail.claim_number == CLAIM
    assert detail.review_package is None
    assert detail.human_review_required is False
    assert state["human_review_required"] is False
    assert detail.errors == []


def test_nodes_execute_in_dependency_order_using_existing_functions(monkeypatch):
    called = []
    names = ["extract_pdf_text", "identify_qpa_fields", "normalize_qpa_fields", "validate_qpa_fields",
             "assess_qpa_evidence", "assemble_qpa_result", "prepare_qpa_review"]
    for name in names:
        original = getattr(py05, name)

        def wrapper(*args, _name=name, _original=original, **kwargs):
            called.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(py05, name, wrapper)
    invoke(COMPLETE, COMPLETE.replace("1250", "1300"))
    assert called == [names[0], names[0], *names[1:]]


def test_graph_outputs_match_standalone_stage_results_without_redefining_rules():
    detail = invoke()["qpa_document_result"]
    identified = identify_qpa_fields(detail.extraction)
    normalized = normalize_qpa_fields(identified, py05.PY05DocumentInput.model_validate(document_input()).amount_rules)
    validation = validate_qpa_fields(normalized)
    evidence = assess_qpa_evidence(validation)

    assert detail.identification == identified
    assert detail.normalization == normalized
    assert detail.validation == validation
    assert detail.evidence_assessment == evidence
    assert detail.assembly == assemble_qpa_result(evidence, qpa_validation=run_py05(core_input()))


def test_source_lineage_and_decimal_precision_survive_graph_and_result_serialization():
    amount = Decimal("1234567890123456789012345.1234500")
    detail = invoke(COMPLETE.replace("1250", str(amount)), payload=core_input(amount))["qpa_document_result"]
    restored = PY05DocumentProcessingResult.model_validate_json(detail.model_dump_json())

    assert restored == detail
    field = next(field for field in restored.validation.fields if field.field_name == "qpa_amount")
    candidate = field.candidates[0]
    assert candidate.normalized_value.as_tuple() == amount.as_tuple()
    assert restored.assembly.qpa_validation.validated_qpa.as_tuple() == amount.as_tuple()
    assert candidate.source_document.document_id == "doc-1"
    assert candidate.page_number == 1
    assert candidate.extraction_method == "pdf_text"
    assert restored.extraction.pages[0].text[candidate.text_location.start_offset:candidate.text_location.end_offset] == str(amount)
    assert candidate.raw_value == str(amount)
    assert "pdf_bytes" not in detail.model_dump_json()
    assert "password" not in detail.model_dump_json()


@pytest.mark.parametrize("text", ["QPA: 1250", COMPLETE.replace("QPA: 1250\n", ""), "No explicitly labeled fields."])
def test_missing_fields_prepare_pending_review_without_inventing_values(text):
    state = invoke(text)
    detail = state["qpa_document_result"]

    assert detail.assembly.status == "unknown"
    assert detail.review_package.status == QPAReviewStatus.PENDING
    assert detail.review_package.history == ()
    assert detail.review_package.assessment == detail.assembly
    assert detail.review_package.qpa_input == core_input()
    assert state["qpa_validation_result"]["validated_qpa"] is None
    assert detail.errors == []


def test_conflicting_documents_override_core_pass_for_downstream_contract():
    detail_state = invoke(COMPLETE, COMPLETE.replace("1250", "1300"))
    detail = detail_state["qpa_document_result"]

    assert detail.assembly.qpa_validation.status == "pass"
    assert detail.assembly.status == "conflict"
    assert detail_state["qpa_validation_result"]["status"] == "conflict"
    assert detail_state["qpa_validation_result"]["validated_qpa"] is None
    assert detail.review_package.status == QPAReviewStatus.PENDING
    assert detail.review_package.history == ()
    amount = next(field for field in detail.validation.fields if field.field_name == "qpa_amount")
    assert [item.normalized_value for item in amount.candidates] == [Decimal("1250"), Decimal("1300")]
    assert detail.validation.findings
    assert any(field.findings for field in detail.evidence_assessment.fields)


def test_core_observation_conflicts_and_findings_are_retained():
    payload = core_input()
    second = payload.observations[0].model_copy(update={"amount": Decimal("1300"), "evidence_refs": ["doc-2"]})
    payload = payload.model_copy(update={"observations": [*payload.observations, second]})
    detail = invoke(payload=payload)["qpa_document_result"]

    assert detail.assembly.status == "conflict"
    assert any(finding.code == "qpa_values_conflict" for finding in detail.assembly.qpa_validation.findings)
    assert detail.review_package.qpa_input.observations == payload.observations


@pytest.mark.parametrize("bad_pdf", [b"", b"not a PDF"])
def test_unavailable_document_text_remains_explicit_and_requires_review(bad_pdf):
    request = document_input()
    request["documents"][0]["pdf_bytes"] = bad_pdf
    detail = invoke(document_request=request)["qpa_document_result"]

    assert detail.extraction.processing_status == "failed"
    assert detail.extraction.pages == []
    assert detail.extraction.warnings
    assert detail.assembly.status == "unknown"
    assert all(field.outcome == "unable_to_assess" for field in detail.evidence_assessment.fields)
    assert detail.review_package.status == QPAReviewStatus.PENDING


def test_one_unreadable_pdf_does_not_discard_the_other_documents_evidence():
    request = document_input(COMPLETE, COMPLETE)
    request["documents"][1]["pdf_bytes"] = b"corrupt PDF"
    detail = invoke(document_request=request)["qpa_document_result"]

    assert detail.extraction.processing_status == "partial"
    assert len(detail.extraction.pages) == 1
    assert len(detail.extraction.source_documents) == 2
    assert next(field for field in detail.evidence_assessment.fields if field.field_name == "qpa_amount").outcome == "partially_supported"
    assert detail.assembly.status == "unknown"


def test_pdf_extraction_exception_is_isolated_per_document_without_exposing_exception_text(monkeypatch):
    original = py05.extract_pdf_text

    def fail_one(document, *args):
        if document.document_id == "doc-1":
            raise RuntimeError("secret-password-do-not-expose")
        return original(document, *args)

    monkeypatch.setattr(py05, "extract_pdf_text", fail_one)
    detail = invoke(COMPLETE, COMPLETE)["qpa_document_result"]
    assert detail.extraction.processing_status == "partial"
    assert detail.extraction.pages[0].source_document.document_id == "doc-2"
    assert detail.errors[0].category == "system_error"
    assert detail.assembly.upstream_errors == detail.errors
    assert "secret-password" not in detail.model_dump_json()


@pytest.mark.parametrize("stage,retained,missing", [
    ("identify_qpa_fields", "extraction", "identification"),
    ("normalize_qpa_fields", "identification", "normalization"),
    ("validate_qpa_fields", "normalization", "validation"),
    ("assess_qpa_evidence", "validation", "evidence_assessment"),
])
def test_failed_stage_preserves_prior_artifacts_and_skips_dependent_stages(stage, retained, missing, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("sensitive internal details")

    monkeypatch.setattr(py05, stage, fail)
    detail = invoke()["qpa_document_result"]
    assert getattr(detail, retained) is not None
    assert getattr(detail, missing) is None
    assert detail.assembly.status == "unknown"
    assert detail.assembly.upstream_errors == detail.errors
    assert detail.review_package.status == QPAReviewStatus.PENDING
    assert "sensitive internal" not in detail.model_dump_json()


def test_malformed_stage_output_is_classified_as_validation_failure(monkeypatch):
    monkeypatch.setattr(py05, "normalize_qpa_fields", lambda *args: {"not": "a normalized result"})
    detail = invoke()["qpa_document_result"]

    assert detail.normalization is None
    assert detail.identification is not None
    assert detail.errors[0].category == "validation_error"
    assert detail.assembly.status == "unknown"


@pytest.mark.parametrize("stage", ["assemble_qpa_result", "prepare_qpa_review"])
def test_assembly_or_review_service_failure_returns_explicit_error_without_automatic_completion(stage, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("internal secret")

    monkeypatch.setattr(py05, stage, fail)
    state = invoke("QPA: 1250")
    detail = state["qpa_document_result"]

    assert detail.review_package is None
    assert detail.human_review_required
    assert state["qpa_validation_result"]["status"] == "unknown"
    assert detail.errors[-1].category == "system_error"
    assert detail.validation is not None
    assert "internal secret" not in detail.model_dump_json()


@pytest.mark.parametrize("document_request", [None, {}, {"assessment_id": "a", "documents": []},
    {"assessment_id": "a", "documents": [{"source_document": {"document_id": "d"}, "pdf_bytes": "not bytes"}]},
    {"assessment_id": " ", "documents": []},
])
def test_malformed_document_requests_are_not_treated_as_legacy_pass(document_request):
    state = build_py05_graph().invoke({"qpa_validation_input": core_input(), "qpa_document_input": document_request})
    detail = state["qpa_document_result"]

    assert detail.extraction is None
    assert detail.assembly.status == "unknown"
    assert detail.review_package is None  # No valid caller assessment ID exists.
    assert detail.human_review_required
    assert state["qpa_validation_result"]["status"] == "unknown"
    assert detail.errors[0].category == "validation_error"


def test_duplicate_document_ids_are_rejected_instead_of_merging_page_identities():
    request = document_input(COMPLETE, COMPLETE)
    request["documents"][1]["source_document"]["document_id"] = "doc-1"
    detail = invoke(document_request=request)["qpa_document_result"]

    assert detail.extraction is None
    assert detail.errors[0].category == "validation_error"


@pytest.mark.parametrize("payload", [None, {}, {"claim": {"claim_number": " "}}, {"claim": {"claim_number": CLAIM}, "observations": "bad"}])
def test_invalid_core_context_retains_document_evidence_and_original_safe_error(payload):
    state = build_py05_graph().invoke({"qpa_validation_input": payload, "qpa_document_input": document_input()})
    detail = state["qpa_document_result"]

    assert detail.extraction is not None
    assert detail.assembly.status == "unknown"
    assert detail.assembly.upstream_errors[0].category == "validation_error"
    assert detail.review_package.status == QPAReviewStatus.PENDING
    assert detail.review_package.qpa_input is None


def test_caller_injected_artifacts_and_decisions_are_reset(monkeypatch):
    previous = invoke("QPA: 1250")

    def fail(*args):
        raise RuntimeError("identification failed")

    monkeypatch.setattr(py05, "identify_qpa_fields", fail)
    previous["qpa_document_input"] = document_input()
    state = build_py05_graph().invoke(previous)
    detail = state["qpa_document_result"]

    assert detail.evidence_assessment is None
    assert detail.validation is None
    assert detail.review_package.history == ()
    assert len(detail.errors) == 1


def test_no_review_preparation_is_called_for_a_stage6_result_that_needs_no_review(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("review must not run")

    monkeypatch.setattr(py05, "prepare_qpa_review", unexpected)
    detail = invoke()["qpa_document_result"]
    assert detail.review_package is None
    assert detail.errors == []


def test_legacy_graph_and_run_entry_point_keep_the_original_contract():
    payload = core_input()
    state = build_py05_graph().invoke({"qpa_validation_input": payload})
    expected = run_py05(payload)

    assert QPAValidationOutput.model_validate(state["qpa_validation_result"]) == expected
    assert "qpa_document_result" not in state
    assert "error" not in state
    assert isinstance(expected, QPAValidationOutput)


def test_shared_orchestrator_opt_in_passes_typed_compatible_result_to_existing_consumers(monkeypatch):
    received = {}
    for name, key in (("py13", "py05_qpa_context"), ("py15", "py05_qpa_context"), ("py16", "py05_qpa_result")):
        original = getattr(orchestrator, f"run_{name}")

        def spy(payload, config, _name=name, _key=key, _original=original):
            received[_name] = getattr(payload, _key)
            return _original(payload, config)

        monkeypatch.setattr(orchestrator, f"run_{name}", spy)
    result = run_payer_orchestrator(orchestrator_request(document_input(COMPLETE, COMPLETE.replace("1250", "1300"))))

    assert result.py05_result.status == "conflict"
    assert result.py05_result.validated_qpa is None
    assert result.py05_document_result.assembly.status == "conflict"
    assert result.py05_document_result.review_package.status == QPAReviewStatus.PENDING
    assert result.py05_document_result.review_package.history == ()
    assert all(value == result.py05_result for value in received.values())
    assert all(isinstance(value, QPAValidationOutput) for value in received.values())
    assert result.correlation_id == "stage8-correlation"
    assert result.dispute_id == DISPUTE
    assert not result.agent_errors
    assert OrchestratorResponse.model_validate_json(result.model_dump_json()) == result


def test_shared_orchestrator_preserves_independent_agents_and_skips_dependents_after_stage_error(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("stage error")

    monkeypatch.setattr(py05, "assess_qpa_evidence", fail)
    result = run_payer_orchestrator(orchestrator_request(document_input()))

    assert result.py05_document_result.validation is not None
    assert result.py05_result.status == "unknown"
    assert result.py07_result is not None and result.py08_result is not None
    assert result.py11_result is not None and result.py12_result is not None
    assert result.py13_result is None and result.py15_result is None and result.py16_result is None
    assert any(error.category == AgentRunStatus.EXECUTION_EXCEPTION for error in result.agent_errors)
    assert result.overall_execution_status == "PARTIAL"


def test_shared_orchestrator_legacy_path_has_no_document_processing_side_effects(monkeypatch):
    def unexpected():
        raise AssertionError("document graph should not run")

    monkeypatch.setattr(orchestrator, "build_py05_graph", unexpected)
    result = run_payer_orchestrator(orchestrator_request())
    assert result.py05_document_result is None
    assert result.py05_result == run_py05(core_input())
    assert result.py13_result is not None


def test_core_claim_mismatch_cannot_be_hidden_by_document_compatibility_projection(monkeypatch):
    monkeypatch.setattr(py05, "run_py05", lambda *args: QPAValidationOutput(
        status="pass", claim_number="OTHER-CLAIM", validated_qpa=Decimal("1250")))
    state = invoke()
    detail = state["qpa_document_result"]

    assert state["qpa_validation_result"]["claim_number"] == CLAIM
    assert state["qpa_validation_result"]["status"] == "unknown"
    assert detail.errors[0].category == "system_error"
    assert detail.assembly.status == "unknown"
    assert detail.review_package.qpa_input.claim.claim_number == CLAIM


def test_extractor_cannot_attach_pages_to_a_different_document(monkeypatch):
    original = py05.extract_pdf_text

    def wrong_document(document, *args):
        return original(document.model_copy(update={"document_id": "wrong-document"}), *args)

    monkeypatch.setattr(py05, "extract_pdf_text", wrong_document)
    detail = invoke()["qpa_document_result"]
    assert detail.extraction.source_documents[0].document_id == "doc-1"
    assert detail.extraction.pages == []
    assert detail.errors[0].category == "validation_error"
    assert detail.assembly.status == "unknown"


def test_core_values_and_observations_remain_available_if_assembly_fails(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("assembly unavailable")

    monkeypatch.setattr(py05, "assemble_qpa_result", fail)
    detail = invoke()["qpa_document_result"]
    assert detail.assembly is None
    assert detail.core_result == run_py05(core_input())
    assert detail.qpa_input == core_input()
    assert detail.core_result.validated_qpa == Decimal("1250")
    assert detail.human_review_required


def test_core_review_requirement_produces_pending_package_even_when_assembly_passes():
    detail = invoke(payload=core_input(evidence_refs=["doc-1"]))["qpa_document_result"]
    assert detail.assembly.status == "pass"
    assert detail.review_package.status == QPAReviewStatus.PENDING
    assert detail.review_package.history == ()
    assert detail.review_package.assessment == detail.assembly
    assert detail.core_result.evidence_verification.status == "unavailable"


def test_shared_orchestrator_reports_validation_errors_and_preserves_healthy_agents(monkeypatch):
    monkeypatch.setattr(py05, "normalize_qpa_fields", lambda *args: None)
    result = run_payer_orchestrator(orchestrator_request(document_input()))
    assert result.py05_document_result.errors[0].category == "validation_error"
    assert any(error.category == AgentRunStatus.VALIDATION_FAILURE for error in result.agent_errors)
    assert result.py07_result is not None and result.py12_result is not None
    assert result.py13_result is None


def test_missing_core_input_key_still_returns_explicit_error_and_retains_document_processing():
    state = build_py05_graph().invoke({"qpa_document_input": document_input()})
    detail = state["qpa_document_result"]
    assert detail.extraction.processing_status == "completed"
    assert detail.qpa_input is None
    assert detail.assembly.status == "unknown"
    assert detail.errors[0].category == "validation_error"
    assert detail.review_package.status == QPAReviewStatus.PENDING
