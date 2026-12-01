"""Synthetic, in-process end-to-end checks across graph, consumers, review and HTTP.

These tests use no patient information, external database, live server or durable
checkpoint. Stage 8 helpers supply PDF bytes and the existing orchestrator shape.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import fitz
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

# Reuse the existing API client setup, which forces an in-memory DATABASE_URL.
from test_payer_preidr_api import client as api_client
from test_py05_langgraph_integration import COMPLETE, document_input, orchestrator_request, pdf_bytes

from app.modules.payer_preidr import db
from app.modules.payer_preidr.agents.py05_qpa_validation import run_py05
from app.modules.payer_preidr.graph import py05
from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import OrchestratorRequest, OrchestratorResponse
from app.modules.payer_preidr.graph.py05 import build_py05_graph
from app.modules.payer_preidr.models import Dispute
from app.modules.payer_preidr.qpa_human_review_schemas import QPAHumanReviewPackage, QPAReviewEvent
from app.modules.payer_preidr.qpa_schemas import ClaimContext, QPAValidationOutput
from app.modules.payer_preidr.services.qpa_human_review_service import record_qpa_review_event
from app.modules.payer_preidr.services.qpa_validation_service import validate_qpa


CLAIM = "SYNTHETIC-CLAIM-009"
CORRELATION = "SYNTHETIC-CORRELATION-009"


def synthetic_request(scenario="valid", amount=Decimal("1250.00")):
    header = f"SYNTHETIC TEST ONLY\nClaim: {CLAIM}\nService Date: 2026-11-01\nProcedure Code: 99213\n"
    text = header + COMPLETE.replace("1250", str(amount))
    documents = document_input(text)
    if scenario == "missing_amount":
        documents = document_input(text.replace(f"QPA: {amount}\n", ""))
    elif scenario == "document_conflict":
        documents = document_input(text, text.replace(f"QPA: {amount}", "QPA: 1300.00"))
    elif scenario == "currency_conflict":
        documents = document_input(text, text.replace("Currency: USD", "Currency: EUR"))
    elif scenario == "malformed_pdf":
        documents["documents"][0]["pdf_bytes"] = b"synthetic corrupt PDF input"
    elif scenario == "partial_pdf_failure":
        documents = document_input(text, text)
        documents["documents"][1]["pdf_bytes"] = b"synthetic corrupt second PDF"
    elif scenario == "blank_pdf":
        documents["documents"][0]["pdf_bytes"] = pdf_bytes("")
    documents.update(assessment_id=f"SYNTHETIC-ASSESSMENT-009-{scenario}", processing_id="SYNTHETIC-PROCESSING-009")
    request = orchestrator_request(documents)
    request["correlation_id"] = CORRELATION
    payload = request["py05_input"]
    observations = [payload.observations[0].model_copy(update={"amount": amount})]
    if scenario == "missing_amount":
        observations[0] = observations[0].model_copy(update={"amount": None})
    elif scenario == "observation_conflict":
        observations.append(observations[0].model_copy(update={"amount": Decimal("1300.00")}))
    claim = ClaimContext(claim_number=CLAIM, service_date="2026-11-01", currency="USD", billed_amount=Decimal("5000.00"))
    request["py05_input"] = payload.model_copy(update={"claim": claim, "observations": observations})
    for key in ("py13_context", "py15_context"):
        request[key]["claim_number"] = CLAIM
    return request


@pytest.fixture
def forbid_graph_database(monkeypatch):
    def unexpected_connection(*args, **kwargs):
        raise AssertionError("in-process PY-05 execution must not open a database session")

    monkeypatch.setattr(db, "SessionLocal", unexpected_connection)


def assert_downstream_status(result, expected):
    assert isinstance(result.py05_result, QPAValidationOutput)
    assert result.py05_result.status == expected
    assert result.py15_result.py05_qpa_context == result.py05_result
    triage = next(item for item in result.py13_result.dimensions if item.dimension == "qpa_validation_risk")
    assert triage.category == expected
    readiness = next(item for item in result.py16_result.upstream_agent_statuses if item.agent == "PY-05")
    assert readiness.present
    assert readiness.status.lower() == expected
    assert result.is_legal_determination is False
    assert result.is_submission_authorization is False


@pytest.mark.parametrize("scenario,expected,review_required", [
    ("valid", "pass", False),
    ("missing_amount", "unknown", True),
    ("observation_conflict", "conflict", True),
    ("document_conflict", "conflict", True),
    ("currency_conflict", "conflict", True),
    ("malformed_pdf", "unknown", True),
    ("partial_pdf_failure", "unknown", True),
    ("blank_pdf", "unknown", True),
])
def test_synthetic_claim_through_shared_graph_consumers_and_serialized_result(
    scenario, expected, review_required, forbid_graph_database
):
    request = OrchestratorRequest.model_validate(synthetic_request(scenario))
    original = request.model_copy(deep=True)
    result = run_payer_orchestrator(request)
    restored = OrchestratorResponse.model_validate_json(result.model_dump_json())
    assert restored == result
    detail = restored.py05_document_result

    assert restored.overall_execution_status == "COMPLETED"  # Execution completion is distinct from QPA status.
    assert restored.agent_errors == []
    assert_downstream_status(restored, expected)
    assert detail.assembly.status == expected
    assert detail.claim_number == CLAIM
    assert detail.assessment_id == request.py05_document_input.assessment_id
    assert detail.processing_id == "SYNTHETIC-PROCESSING-009"
    assert restored.correlation_id == CORRELATION
    assert restored.dispute_id == request.dispute_id
    assert detail.qpa_input == original.py05_input
    assert detail.core_result == run_py05(original.py05_input)
    assert request == original
    assert detail.human_review_required == review_required
    assert detail.errors == []  # Corrupt PDFs report extraction outcomes/warnings, not execution exceptions.
    if expected != "pass":
        assert restored.py05_result.validated_qpa is None
    if review_required:
        package = detail.review_package
        assert package.status == "PENDING"
        assert package.history == ()
        assert package.assessment == detail.assembly
        assert package.qpa_input == original.py05_input
        assert package.assessment.review_reasons == detail.assembly.review_reasons
    else:
        assert detail.review_package is None
        assert all(item.outcome == "supported" for item in detail.evidence_assessment.fields)
    assert detail.assembly.evidence_assessment.validation.findings == detail.validation.findings
    pages = {(page.source_document.document_id, page.page_number): page for page in detail.extraction.pages}
    for field in detail.validation.fields:
        for candidate in field.candidates:
            page = pages[(candidate.source_document.document_id, candidate.page_number)]
            location = candidate.text_location
            assert location.page_number == page.page_number
            assert page.text[location.start_offset:location.end_offset] == candidate.raw_value
            assert candidate.extraction_method == page.extraction_method
    if scenario == "partial_pdf_failure":
        assert detail.extraction.processing_status == "partial"
        assert [page.source_document.document_id for page in detail.extraction.pages] == ["doc-1"]
        assert [doc.document_id for doc in detail.extraction.source_documents] == ["doc-1", "doc-2"]
        assert detail.extraction.warnings


def test_observation_only_service_agent_graph_and_shared_entry_points_agree(forbid_graph_database):
    request = synthetic_request()
    del request["py05_document_input"]
    payload = request["py05_input"]
    expected = validate_qpa(payload)
    graph_result = build_py05_graph().invoke({"qpa_validation_input": payload})
    shared = run_payer_orchestrator(request)

    assert expected == run_py05(payload)
    assert QPAValidationOutput.model_validate(graph_result["qpa_validation_result"]) == expected
    assert shared.py05_result == expected
    assert shared.py05_document_result is None
    assert "qpa_document_result" not in graph_result
    assert_downstream_status(shared, "pass")


def test_high_precision_decimal_reaches_consumers_and_review_snapshot_without_rounding(forbid_graph_database):
    amount = Decimal("1234567890123456789012345.1234500")
    request = synthetic_request(amount=amount)
    request["py05_input"].observations[0].evidence_refs.append("doc-1")
    result = run_payer_orchestrator(request)
    restored = OrchestratorResponse.model_validate_json(result.model_dump_json())
    detail = restored.py05_document_result
    candidate = next(field for field in detail.validation.fields if field.field_name == "qpa_amount").candidates[0]
    values = [restored.py05_result.validated_qpa, restored.py15_result.py05_qpa_context.validated_qpa,
              candidate.normalized_value, detail.review_package.qpa_input.observations[0].amount]

    assert all(isinstance(value, Decimal) and value.as_tuple() == amount.as_tuple() for value in values)
    assert detail.review_package.status == "PENDING"
    assert detail.review_package.history == ()
    assert candidate.raw_value == str(amount)


@pytest.mark.parametrize("reference", [None, {"filename": "synthetic.pdf"}, {"document_id": " "}])
def test_incomplete_document_references_are_rejected_at_both_supported_boundaries(reference, forbid_graph_database):
    request = synthetic_request()
    request["py05_document_input"]["documents"][0]["source_document"] = reference
    with pytest.raises(ValidationError):
        run_payer_orchestrator(request)
    state = build_py05_graph().invoke({"qpa_validation_input": request["py05_input"],
                                      "qpa_document_input": request["py05_document_input"]})
    assert state["qpa_validation_result"]["status"] == "unknown"
    assert state["qpa_validation_result"]["validated_qpa"] is None
    assert state["qpa_document_result"].extraction is None
    assert state["qpa_document_result"].errors[0].category == "validation_error"


def test_unavailable_observation_reference_remains_unverified_and_needs_human_review(forbid_graph_database):
    request = synthetic_request()
    request["py05_input"].observations[0].evidence_refs = ["synthetic-document-not-supplied"]
    result = run_payer_orchestrator(request)
    detail = result.py05_document_result

    assert result.py05_result.evidence_verification.status == "unavailable"
    assert result.py05_result.evidence_refs == ["synthetic-document-not-supplied"]
    assert detail.core_result.evidence_refs == result.py05_result.evidence_refs
    assert detail.review_package.status == "PENDING"
    assert detail.review_package.history == ()
    assert all(doc.document_id != "synthetic-document-not-supplied" for doc in detail.extraction.source_documents)
    # Field text support does not authenticate observation-level reference strings.
    assert all(item.outcome == "supported" for item in detail.evidence_assessment.fields)


def test_real_stage_failure_is_visible_and_independent_agents_finish(monkeypatch, forbid_graph_database):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic internal failure details")

    monkeypatch.setattr(py05, "normalize_qpa_fields", fail)
    result = run_payer_orchestrator(synthetic_request())
    detail = result.py05_document_result

    assert result.py05_result.status == "unknown"
    assert result.py05_result.validated_qpa is None
    assert detail.identification is not None and detail.normalization is None
    assert detail.assembly.upstream_errors == detail.errors
    assert detail.review_package.status == "PENDING"
    assert detail.review_package.history == ()
    assert result.overall_execution_status == "PARTIAL"
    assert all(getattr(result, f"{name}_result") is not None for name in ("py07", "py08", "py11", "py12"))
    assert all(getattr(result, f"{name}_result") is None for name in ("py13", "py15", "py16"))
    metadata = {item.agent.value: item.status.value for item in result.agent_execution}
    assert metadata["PY-05"] == "EXECUTION_EXCEPTION"
    assert all(metadata[name] == "SKIPPED" for name in ("PY-13", "PY-15", "PY-16"))
    assert "synthetic internal failure details" not in result.model_dump_json()


@pytest.mark.parametrize("password,expected", [("synthetic-pdf-password", "pass"), ("wrong-password", "unknown")])
def test_encrypted_multipage_pdf_uses_explicit_password_and_preserves_page_lineage(password, expected, forbid_graph_database):
    request = synthetic_request()
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "SYNTHETIC cover page; no QPA fields")
        pdf.new_page().insert_text((72, 72), COMPLETE.replace("1250", "1250.00"))
        content = pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,
                              owner_pw="synthetic-owner-password", user_pw="synthetic-pdf-password")
    request["py05_document_input"]["documents"][0].update(pdf_bytes=content, password=password)
    result = run_payer_orchestrator(request)
    detail = result.py05_document_result

    assert_downstream_status(result, expected)
    if expected == "pass":
        candidate = next(field for field in detail.validation.fields if field.field_name == "qpa_amount").candidates[0]
        assert candidate.page_number == 2
        assert candidate.text_location.page_number == 2
        assert candidate.source_document.document_id == "doc-1"
    else:
        assert detail.extraction.processing_status == "failed"
        assert detail.review_package.status == "PENDING"
    assert "synthetic-pdf-password" not in result.model_dump_json()
    assert "pdf_bytes" not in result.model_dump_json()


def test_serialized_review_can_record_explicit_synthetic_actions_but_rerun_is_not_durable_resume(forbid_graph_database):
    request = synthetic_request("document_conflict")
    result = run_payer_orchestrator(request)
    original = result.py05_document_result.review_package
    package = QPAHumanReviewPackage.model_validate_json(original.model_dump_json())
    original_assessment = package.assessment.model_dump(mode="python")
    for minute, status, disposition in ((0, "IN_REVIEW", None), (1, "COMPLETED", "REVIEWED")):
        event = QPAReviewEvent(
            assessment_id=package.assessment_id, assessment_digest=package.assessment_digest,
            reviewer_id="synthetic-reviewer-009", occurred_at=datetime(2026, 11, 17, 10, minute, tzinfo=timezone.utc),
            status=status, disposition=disposition, rationale="Synthetic test review action; no legal determination.",
            evidence_refs=("doc-1", "doc-2"),
        )
        package = record_qpa_review_event(package, event, authenticated_subject="synthetic-reviewer-009",
                                          authorized_reviewer_ids=frozenset({"synthetic-reviewer-009"}))
    assert package.status == "COMPLETED"
    assert len(package.history) == 2
    assert package.assessment.model_dump(mode="python") == original_assessment
    assert package.assessment.status == "conflict"
    assert original.status == "PENDING" and original.history == ()
    rerun = run_payer_orchestrator(request)
    assert rerun.py05_document_result.review_package.status == "PENDING"
    assert rerun.py05_document_result.review_package.history == ()
    assert build_py05_graph().checkpointer is None


@pytest.fixture
def isolated_api_database():
    """Create existing models only in a private SQLite database, never PostgreSQL."""
    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool,
                           connect_args={"check_same_thread": False},
                           execution_options={"schema_translate_map": {"pre_idr_payer": None}})
    db.Base.metadata.create_all(engine)

    def session_override():
        with Session(engine) as session:
            yield session

    app = api_client.app
    previous = app.dependency_overrides.get(db.get_db)
    app.dependency_overrides[db.get_db] = session_override
    try:
        yield api_client, engine
    finally:
        if previous is None:
            app.dependency_overrides.pop(db.get_db, None)
        else:
            app.dependency_overrides[db.get_db] = previous
        engine.dispose()


def test_http_contract_does_not_expose_graph_or_review_inputs(isolated_api_database):
    client, engine = isolated_api_database
    schema = client.get("/openapi.json").json()
    assert "PY05DocumentInput" not in schema["components"]["schemas"]
    assert "QPAHumanReviewPackage" not in schema["components"]["schemas"]
    assert not any(any(term in path.lower() for term in ("qpa", "review", "orchestrat")) for path in schema["paths"])
    body = {"qpa_validation_input": synthetic_request()["py05_input"].model_dump(mode="json"),
            "qpa_document_input": {"assessment_id": "synthetic-http-009", "documents": []}}
    response = client.post("/api/v1/disputes", json=body)
    assert response.status_code == 422
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Dispute)) == 0


def test_dispute_crud_stores_scalar_qpa_and_ignores_extra_pipeline_fields(isolated_api_database, monkeypatch):
    client, engine = isolated_api_database

    def must_not_process(*args, **kwargs):
        raise AssertionError("dispute CRUD must not be mistaken for PDF workflow execution")

    monkeypatch.setattr(py05, "extract_pdf_text", must_not_process)
    body = dict(claim_number=CLAIM, provider="Synthetic Provider", payer="Synthetic Payer",
                service_date="2026-11-01", billed_amount="5000.00", paid_amount="900.00",
                disputed_amount="4100.00", qpa="1250.25", source_system="synthetic-e2e-test",
                py05_document_input={"assessment_id": "ignored-synthetic-assessment", "documents": []})
    response = client.post("/api/v1/disputes", json=body)
    assert response.status_code == 201
    created = response.json()
    assert "py05_document_input" not in created
    assert "py05_document_result" not in created
    assert "review_package" not in created
    loaded = client.get(f"/api/v1/disputes/{created['id']}")
    assert loaded.status_code == 200
    assert loaded.json() == created
    with Session(engine) as session:
        stored = session.get(Dispute, UUID(created["id"]))
        assert stored.claim_number == CLAIM
        assert stored.qpa == Decimal("1250.25")
        assert not hasattr(stored, "review_package")
        assert not hasattr(stored, "py05_document_input")


def test_graph_execution_does_not_persist_assessments_or_review_packages(isolated_api_database):
    _, engine = isolated_api_database
    before_tables = inspect(engine).get_table_names()
    result = run_payer_orchestrator(synthetic_request("document_conflict"))
    assert result.py05_document_result.review_package.status == "PENDING"
    assert inspect(engine).get_table_names() == before_tables == ["disputes"]
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Dispute)) == 0
