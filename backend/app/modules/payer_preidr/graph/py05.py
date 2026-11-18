"""Backward-compatible PY-05 graph with an opt-in document-processing path."""

from typing import TypedDict

from pydantic import ValidationError

from ..agents.py05_qpa_validation import run_py05
from ..document_ingestion import (
    QPAExtractionResult, QPAFieldIdentificationResult, QPAFieldNormalizationResult,
    QPAFieldValidationResult, QPAEvidenceAssessmentResult, QPAResultAssembly,
    extract_pdf_text, identify_qpa_fields, normalize_qpa_fields, validate_qpa_fields,
    assess_qpa_evidence, assemble_qpa_result,
)
from ..qpa_human_review_schemas import QPAHumanReviewPackage
from ..services.qpa_human_review_service import prepare_qpa_review
from .py05_schemas import PY05DocumentInput, PY05DocumentProcessingResult
from ..qpa_schemas import (
    PY05GraphError,
    DEFAULT_PY05_RULE_VERSION,
    QPAFinding,
    QPAValidationConfig,
    QPAValidationInput,
    QPAValidationOutput,
)

class PY05State(TypedDict, total=False):
    qpa_validation_input: QPAValidationInput | dict[str, object]
    qpa_validation_config: QPAValidationConfig | dict[str, object]
    qpa_validation_result: dict[str, object]
    error: dict[str, str] | None
    qpa_document_input: PY05DocumentInput | dict[str, object] | None
    document_request: PY05DocumentInput | None
    validated_qpa_input: QPAValidationInput | None
    validated_qpa_config: QPAValidationConfig | None
    core_qpa_result: QPAValidationOutput
    extraction: QPAExtractionResult | None
    identification: QPAFieldIdentificationResult | None
    normalization: QPAFieldNormalizationResult | None
    validation: QPAFieldValidationResult | None
    evidence_assessment: QPAEvidenceAssessmentResult | None
    assembly: QPAResultAssembly | None
    review_package: QPAHumanReviewPackage | None
    processing_errors: list[PY05GraphError]
    human_review_required: bool
    qpa_document_result: PY05DocumentProcessingResult


def _failure_result(code: str, message: str, rule_version: str = DEFAULT_PY05_RULE_VERSION) -> dict[str, object]:
    return QPAValidationOutput(
        status="unknown",
        claim_number="",
        findings=[QPAFinding(code=code, status="unknown", message=message)],
        human_review_required=True,
        rule_version=rule_version,
    ).model_dump(mode="json")


def _validate_node(state: PY05State) -> PY05State:
    try:
        payload = QPAValidationInput.model_validate(state["qpa_validation_input"])
        config = QPAValidationConfig.model_validate(state.get("qpa_validation_config", {}))
    except (KeyError, ValidationError):
        return {
            "qpa_validation_result": _failure_result(
                "input_invalid", "PY-05 input or configuration failed schema validation."
            ),
            "error": PY05GraphError(
                category="validation_error", message="PY-05 input or configuration failed schema validation."
            ).model_dump(),
        }

    try:
        output = QPAValidationOutput.model_validate(run_py05(payload, config))
        if "qpa_document_input" in state and output.claim_number != payload.claim.claim_number:
            raise ValueError("core result identity differs from the supplied claim")
        result = output.model_dump(mode="json")
        update = {"qpa_validation_result": result}
        if "qpa_document_input" in state:
            update["error"] = None
        return update
    except Exception:
        return {
            "qpa_validation_result": _failure_result(
                "system_error", "PY-05 could not complete validation; human review is required.", config.rule_version
            ),
            "error": PY05GraphError(
                category="system_error", message="PY-05 could not complete validation; human review is required."
            ).model_dump(),
        }


def _stage_error(stage, exception):
    category = "validation_error" if isinstance(exception, (ValidationError, TypeError, ValueError, KeyError)) else "system_error"
    return PY05GraphError(category=category, message=f"PY-05 {stage} could not complete; human review is required.")


def _document_setup(state):
    errors = [PY05GraphError.model_validate(state["error"])] if state.get("error") else []
    # Do not accept caller-injected artifacts or review decisions in graph state.
    update = {name: None for name in (
        "document_request", "validated_qpa_input", "validated_qpa_config", "extraction", "identification",
        "normalization", "validation", "evidence_assessment", "assembly", "review_package",
    )}
    update["core_qpa_result"] = QPAValidationOutput.model_validate(state["qpa_validation_result"])
    try:
        update["validated_qpa_input"] = QPAValidationInput.model_validate(state.get("qpa_validation_input"))
    except ValidationError:
        pass  # The existing core node already returned its explicit safe error.
    try:
        update["validated_qpa_config"] = QPAValidationConfig.model_validate(state.get("qpa_validation_config", {}))
    except ValidationError:
        pass  # Preserve the core configuration error without inventing expectations.
    try:
        update["document_request"] = PY05DocumentInput.model_validate(state["qpa_document_input"]).model_copy(deep=True)
    except (ValidationError, TypeError, ValueError) as exception:
        errors.append(_stage_error("document input validation", exception))
    update["processing_errors"] = errors
    return update


def _extract_documents(state):
    request = state.get("document_request")
    if request is None:
        return {}
    results = []
    errors = list(state["processing_errors"])
    for item in request.documents:
        try:
            result = QPAExtractionResult.model_validate(extract_pdf_text(
                item.source_document, item.pdf_bytes,
                item.password.get_secret_value() if item.password is not None else None,
            ))
            if result.source_documents != [item.source_document] or any(
                page.source_document != item.source_document for page in result.pages
            ):
                raise ValueError("extraction provenance differs from the supplied PDF")
        except Exception as exception:
            errors.append(_stage_error("PDF extraction", exception))
            result = QPAExtractionResult(
                source_documents=[item.source_document], processing_status="failed", review_status="required",
                warnings=["PDF extraction could not complete for this supplied document."],
            )
        results.append(result)
    statuses = {result.processing_status for result in results}
    processing = "completed" if statuses == {"completed"} else "failed" if statuses == {"failed"} else "partial"
    return {"extraction": QPAExtractionResult(
        source_documents=[item.source_document for item in request.documents],
        pages=[page for result in results for page in result.pages],
        candidates=[candidate for result in results for candidate in result.candidates],
        processing_status=processing,
        review_status="required" if any(result.review_status == "required" for result in results) else "not_required",
        warnings=[warning for result in results for warning in result.warnings],
    ), "processing_errors": errors}


def _stage_node(stage, input_key, output_key, schema, function):
    def node(state):
        source = state.get(input_key)
        if source is None:
            return {}  # A dependency failed; retain prior artifacts and root errors.
        try:
            return {output_key: schema.model_validate(function(source, state))}
        except Exception as exception:
            return {output_key: None, "processing_errors": [*state["processing_errors"], _stage_error(stage, exception)]}
    return node


def _assemble_documents(state):
    try:
        result = QPAResultAssembly.model_validate(assemble_qpa_result(
            state.get("evidence_assessment"), qpa_validation=state["core_qpa_result"],
            upstream_errors=state["processing_errors"],
            qpa_input=state.get("validated_qpa_input"), qpa_config=state.get("validated_qpa_config"),
        ))
        return {"assembly": result}
    except Exception as exception:
        return {"assembly": None, "processing_errors": [*state["processing_errors"], _stage_error("result assembly", exception)]}


def _prepare_review(state):
    request = state.get("document_request")
    if request is None:
        return {}  # No valid assessment reference exists; never fabricate one.
    try:
        package = QPAHumanReviewPackage.model_validate(prepare_qpa_review(
            state["assembly"], assessment_id=request.assessment_id,
            processing_id=request.processing_id, qpa_input=state.get("validated_qpa_input"),
        ))
        return {"review_package": package}
    except Exception as exception:
        return {"review_package": None, "processing_errors": [*state["processing_errors"], _stage_error("human review preparation", exception)]}


def _finish_documents(state):
    assembly = state.get("assembly")
    core = state["core_qpa_result"]
    errors = state["processing_errors"]
    review_required = bool(errors) or assembly is None or assembly.human_review_required
    # Project summary status, never extracted amounts, into the established
    # downstream contract. The unmodified core result remains in the assembly.
    status = assembly.status if assembly is not None else "unknown"
    if errors and status == "pass":
        status = "unknown"
    findings = list(core.findings)
    if assembly is not None:
        findings.extend(assembly.findings)
    if status != "pass":
        findings.append(QPAFinding(code="document_processing_assessment", status=status,
                                   message="Document processing requires review; see the detailed PY-05 result."))
    payload = state.get("validated_qpa_input")
    compatibility = QPAValidationOutput(
        claim_number=payload.claim.claim_number if payload is not None else core.claim_number,
        status=status, validated_qpa=core.validated_qpa if status == "pass" else None,
        findings=findings, evidence_refs=core.evidence_refs, evidence_verification=core.evidence_verification,
        human_review_required=review_required or core.human_review_required, rule_version=core.rule_version,
    )
    request = state.get("document_request")
    detail = PY05DocumentProcessingResult(
        assessment_id=request.assessment_id if request is not None else None,
        processing_id=request.processing_id if request is not None else None,
        claim_number=compatibility.claim_number or None,
        qpa_input=payload, core_result=core,
        **{name: state.get(name) for name in (
            "extraction", "identification", "normalization", "validation", "evidence_assessment", "assembly", "review_package",
        )}, errors=errors, human_review_required=compatibility.human_review_required,
    )
    return {"qpa_document_result": detail, "qpa_validation_result": compatibility.model_dump(mode="json"),
            "human_review_required": detail.human_review_required,
            "error": errors[0].model_dump() if errors else None}


def build_py05_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY05State)
    graph.add_node("py05_qpa_validation", _validate_node)
    graph.add_edge(START, "py05_qpa_validation")
    graph.add_conditional_edges("py05_qpa_validation", lambda state: "documents" if "qpa_document_input" in state else "legacy",
                                {"documents": "validate_document_input", "legacy": END})
    graph.add_node("validate_document_input", _document_setup)
    graph.add_node("extract_pdf", _extract_documents)
    specs = (
        ("identify_fields", "extraction", "identification", QPAFieldIdentificationResult, lambda source, _: identify_qpa_fields(source)),
        ("normalize_fields", "identification", "normalization", QPAFieldNormalizationResult,
         lambda source, state: normalize_qpa_fields(source, state["document_request"].amount_rules)),
        ("validate_fields", "normalization", "validation", QPAFieldValidationResult, lambda source, _: validate_qpa_fields(source)),
        ("assess_evidence", "validation", "evidence_assessment", QPAEvidenceAssessmentResult, lambda source, _: assess_qpa_evidence(source)),
    )
    for stage, input_key, output_key, schema, function in specs:
        graph.add_node(stage, _stage_node(stage, input_key, output_key, schema, function))
    graph.add_node("assemble_result", _assemble_documents)
    graph.add_node("prepare_human_review", _prepare_review)
    graph.add_node("finish_documents", _finish_documents)
    order = ["validate_document_input", "extract_pdf", *(spec[0] for spec in specs), "assemble_result"]
    for before, after in zip(order, order[1:]):
        graph.add_edge(before, after)
    graph.add_conditional_edges("assemble_result",
        lambda state: "review" if state.get("assembly") is not None and state["assembly"].human_review_required else "finish",
        {"review": "prepare_human_review", "finish": "finish_documents"})
    graph.add_edge("prepare_human_review", "finish_documents")
    graph.add_edge("finish_documents", END)
    return graph.compile()
