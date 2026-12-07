from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import (
    InMemoryContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import resolve_benchmarks
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import ContractPricingAgent
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.claim_pricing import ClaimPricingService
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import ClaimBenchmarkVerificationRequest
from backend.app.modules.provider_preidr.services.A09_document_intelligence.word_extractor import DOCX_MIME


@pytest.fixture
def pricing():
    claim_id, organization_id, document_id, payer_id = (uuid4() for _ in range(4))
    db = Mock()
    db.scalar.return_value = SimpleNamespace(normalized_claim={
        "payer_organization_id": str(payer_id),
        "lines": [{"service_code": "99214", "currency": "USD", "service_date": "2026-10-21"}],
    })
    service = ClaimPricingService(db, organization_id)
    service.documents = Mock()
    file = BytesIO()
    with ZipFile(file, "w") as archive:
        archive.writestr("word/document.xml", """
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:body><w:p><w:r><w:t>99214 reimbursement rate: $150.00</w:t></w:r></w:p></w:body>
            </w:document>
        """)
    content = file.getvalue()
    checksum = sha256(content).hexdigest()
    service.documents.repository.find_by_claim_id.return_value = [{
        "document_id": document_id, "document_type": "CONTRACT_DOCUMENT",
        "document_name": "contract.docx", "content_sha256": checksum,
    }]
    service.documents.retrieve_document.return_value = {
        "document_id": str(document_id), "filename": "contract.docx", "mime_type": DOCX_MIME,
        "checksum": checksum, "file_bytes": content,
    }
    service.benchmarks = InMemoryContractualBenchmarkRepository()
    candidate, = service.analyze(claim_id).candidates
    request = ClaimBenchmarkVerificationRequest(
        candidate_id=candidate.candidate_id, source_document_id=document_id,
        source_type="PAYER_CONTRACT", payer_identifier=str(payer_id),
        payer_wide_applicability_confirmed=True, service_code="99214",
        effective_from="2026-01-01", currency="USD", expected_allowed_amount="150.00",
        expected_amount_basis="PER_SERVICE_LINE",
    )
    return service, claim_id, request


def test_verifies_claim_linked_contract_without_dispute(pricing):
    service, claim_id, request = pricing
    reviewer = uuid4()
    benchmark = service.verify(claim_id, request, reviewer)
    assert benchmark.verified_by == reviewer
    assert benchmark.organization_id == service.organization_id
    assert benchmark.source_document_id == request.source_document_id
    assert benchmark.source_page is None
    assert benchmark.expected_allowed_amount == request.expected_allowed_amount
    assert service.verify(claim_id, request, reviewer) == benchmark
    result = service.analyze(claim_id)
    assert result.candidates[0].review_status == "VERIFIED"
    assert result.verified_benchmarks == [benchmark]


def test_rejects_changed_source_file(pricing):
    service, claim_id, request = pricing
    service.documents.retrieve_document.return_value["file_bytes"] = b"changed"
    with pytest.raises(ValueError, match="checksum"):
        service.verify(claim_id, request, uuid4())
    assert service.benchmarks.get_benchmark_by_id(request.candidate_id) is None


def test_rejects_unsupported_benchmark_basis(pricing):
    service, claim_id, request = pricing
    request = request.model_copy(update={"expected_amount_basis": "Per unit"})
    with pytest.raises(ValueError, match="complete service line"):
        service.verify(claim_id, request, uuid4())
    assert service.benchmarks.get_benchmark_by_id(request.candidate_id) is None


def test_does_not_relabel_per_unit_source_as_whole_line(pricing):
    service, claim_id, _ = pricing
    candidate, = service.analyze(claim_id).candidates
    per_unit = candidate.model_copy(update={"source_text": candidate.source_text + " per unit"})
    with pytest.raises(ValueError, match="per-unit rate"):
        ContractPricingAgent._require_line_basis(per_unit, "PER_SERVICE_LINE")


def test_whole_line_benchmark_resolves_alongside_legacy_per_unit_rate(pricing):
    service, claim_id, request = pricing
    benchmark = service.verify(claim_id, request, uuid4())
    legacy = benchmark.model_copy(update={"benchmark_id": uuid4(), "expected_amount_basis": "Per unit"})
    result = resolve_benchmarks(
        payer_identifier=benchmark.payer_identifier, service_code=benchmark.service_code,
        service_date=benchmark.effective_from, currency=benchmark.currency,
        provider_identifier=None, modifiers=(), benchmarks=[legacy, benchmark],
    )
    assert result.benchmark == benchmark


def test_shows_shared_verified_rate_without_claim_linked_contract(pricing):
    service, claim_id, request = pricing
    benchmark = service.verify(claim_id, request, uuid4())
    service.documents.repository.find_by_claim_id.return_value = []
    service.documents.repository.find_by_id.return_value = {"document_name": "contract.docx"}

    result = service.analyze(uuid4())

    assert result.candidates == []
    assert result.verified_benchmarks == [benchmark]
    assert result.benchmark_source_names == {benchmark.source_document_id: "contract.docx"}
    assert result.line_benchmarks[0].benchmark == benchmark
    assert result.limitations == []
    assert service.list_benchmark_sources(uuid4()) == {benchmark.source_document_id: "contract.docx"}


def test_rejects_out_of_scope_document(pricing):
    service, claim_id, request = pricing
    service.documents.retrieve_document.reset_mock()
    service.documents.repository.find_by_claim_id.return_value = []
    with pytest.raises(LookupError, match="not linked"):
        service.verify(claim_id, request, uuid4())
    service.documents.retrieve_document.assert_not_called()


def test_corrects_verified_rate_by_appending_a_version(pricing):
    service, claim_id, request = pricing
    version_one = service.verify(claim_id, request, uuid4())
    changed = request.model_copy(update={"modifiers": ("25",)})
    with pytest.raises(ValueError, match="Refresh the pricing candidates"):
        service.verify(claim_id, changed, uuid4())

    correction = changed.model_copy(update={"supersedes_version": 1})
    version_two = service.verify(claim_id, correction, uuid4())
    assert version_two.benchmark_id == version_one.benchmark_id
    assert version_two.benchmark_version == 2
    assert version_two.modifiers == ("25",)
    assert service.benchmarks.get_benchmark_by_id(version_one.benchmark_id, version=1) == version_one
    assert service.verify(claim_id, correction, uuid4()) == version_two


def test_claim_pricing_reports_modifier_mismatch(pricing):
    service, claim_id, request = pricing
    service.verify(claim_id, request, uuid4())
    line = service.db.scalar.return_value.normalized_claim["lines"][0]
    line["modifier_concepts"] = ["25"]
    readiness, = service.analyze(claim_id).line_benchmarks
    assert readiness.modifiers == ("25",)
    assert readiness.status == "Modifier mismatch"
    assert readiness.benchmark is None
