from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from backend.app.modules.provider_preidr.agents.a11_contract_pricing import agent as agent_module
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import (
    ContractPricingAgent,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    ClaimLinePricingMatchStatus,
    ContractPricingRequest,
    PricingTermCandidate,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceDocumentInput,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_matcher import (
    RetrievedEvidenceChunk,
)


DISPUTE_ID = UUID("22222222-2222-4222-8222-222222222222")
ORG_ID = UUID("33333333-3333-4333-8333-333333333333")
DOC_ID = UUID("11111111-1111-4111-8111-111111111111")
CLAIM_ID = UUID("44444444-4444-4444-8444-444444444444")
LINE_ID = UUID("55555555-5555-4555-8555-555555555555")


def make_document(*, document_type=None):
    return EvidenceDocumentInput(
        document_id=DOC_ID,
        dispute_id=DISPUTE_ID,
        file_name="provider-contract.pdf",
        document_type=document_type,
    )


def make_chunk(text):
    return RetrievedEvidenceChunk(
        document_id=str(DOC_ID),
        page_number=4,
        chunk_id="qdrant-point-4",
        chunk_index=3,
        text=text,
    )


def make_candidate(source_text="CPT 99213 reimbursement rate: $150.00 per unit"):
    return PricingTermCandidate(
        document_id=DOC_ID,
        file_name="provider-contract.pdf",
        page_number=4,
        chunk_id="qdrant-point-4",
        chunk_index=3,
        term_kind="REIMBURSEMENT, RATE",
        candidate_value="$150.00",
        source_text=source_text,
    )


def make_claim_line(service_code="99213"):
    return {
        "line_item_id": LINE_ID,
        "dispute_claim_id": CLAIM_ID,
        "line_number": 1,
        "service_code_system": "http://www.ama-assn.org/go/cpt",
        "service_code": service_code,
        "service_description": "Office/outpatient visit",
        "service_date": date(2026, 10, 12),
        "place_of_service": "11",
        "units": 1,
        "currency": "USD",
    }


@pytest.mark.parametrize(
    ("source_value", "candidate_value", "approved_amount", "matches"),
    [
        ("$1,250.50", "$1,250.50; 90%", "1250.50", True),
        ("$150.00", "$150.00", "200.00", False),
        ("$150.00", "$200.00", "200.00", False),
        ("$150.005", "$150.00", "150.00", False),
        ("90%", "90%", "90", False),
    ],
)
def test_benchmark_approval_requires_an_explicit_source_amount(
    source_value, candidate_value, approved_amount, matches
):
    candidate = make_candidate(
        source_text=f"CPT 99213 reimbursement rate: {source_value}."
    ).model_copy(update={"candidate_value": candidate_value})
    if matches:
        ContractPricingAgent._require_source_amount(candidate, Decimal(approved_amount))
    else:
        with pytest.raises(ValueError, match="explicit dollar amount"):
            ContractPricingAgent._require_source_amount(candidate, Decimal(approved_amount))


def test_candidate_keeps_table_heading_row_and_source_reference_together():
    document = make_document()
    chunk = make_chunk(
        "CPT / HCPCS fee schedule\n"
        "99213 reimbursement rate: $150.00 per unit\n"
        "99214 reimbursement rate: $200.00 per unit"
    )

    candidates = ContractPricingAgent._extract_candidates(document, chunk)

    assert len(candidates) == 2
    first = candidates[0]
    assert "fee schedule" in first.source_text.lower()
    assert "99213" in first.source_text
    assert first.candidate_value == "$150.00"
    assert first.page_number == 4
    assert first.chunk_id == "qdrant-point-4"


def test_keyword_inside_another_word_is_not_a_pricing_hit():
    candidates = ContractPricingAgent._extract_candidates(
        make_document(),
        make_chunk("This is a separate clause about contract administration."),
    )

    assert candidates == []


def test_exact_code_match_is_only_a_possible_match_for_human_review():
    reviews = ContractPricingAgent._match_claim_lines(
        [make_claim_line()],
        [make_candidate()],
    )

    assert len(reviews) == 1
    assert reviews[0].status == ClaimLinePricingMatchStatus.POSSIBLE_CODE_MATCH
    assert reviews[0].requires_human_review is True
    assert len(reviews[0].matched_terms) == 1
    assert reviews[0].service_date == date(2026, 10, 12)
    assert "verify" in reviews[0].explanation


def test_no_exact_code_match_does_not_claim_no_contract_term_applies():
    reviews = ContractPricingAgent._match_claim_lines(
        [make_claim_line("99214")],
        [make_candidate("CPT 99213 reimbursement rate: $150.00")],
    )

    assert reviews[0].status == ClaimLinePricingMatchStatus.NO_EXPLICIT_CODE_MATCH
    assert "does not establish" in reviews[0].explanation


def test_missing_claim_code_is_reported_as_insufficient_line_data():
    reviews = ContractPricingAgent._match_claim_lines(
        [make_claim_line(None)],
        [make_candidate()],
    )

    assert reviews[0].status == ClaimLinePricingMatchStatus.INSUFFICIENT_LINE_DATA
    assert reviews[0].matched_terms == []


class FakeRetrieval:
    def __init__(self, documents, chunks):
        self.documents = documents
        self.chunks = chunks
        self.closed = False

    def retrieve_evidence(self, *, dispute_id, organization_id):
        assert dispute_id == DISPUTE_ID
        assert organization_id == ORG_ID
        return self.documents, self.chunks

    def close(self):
        self.closed = True


def test_analyze_and_persist_candidates_uses_the_same_request_and_transaction(monkeypatch):
    agent = ContractPricingAgent()
    request = ContractPricingRequest(dispute_id=DISPUTE_ID)
    db, analysis, saved = object(), object(), object()

    def analyze(**kwargs):
        assert kwargs == {"request": request, "organization_id": ORG_ID, "db": db}
        return analysis

    def persist(**kwargs):
        assert kwargs == {"response": analysis, "organization_id": ORG_ID, "db": db}
        return saved

    monkeypatch.setattr(agent, "analyze_dispute", analyze)
    monkeypatch.setattr(agent, "persist_analysis_candidates", persist)
    assert agent.analyze_and_persist_candidates(request=request, organization_id=ORG_ID, db=db) is saved


def test_agent_exposes_a09_classification_and_claim_line_match(monkeypatch):
    retrieval = FakeRetrieval(
        [make_document()],
        [
            make_chunk(
                "Provider agreement fee schedule\n"
                "CPT 99213 reimbursement rate: $150.00 per unit"
            )
        ],
    )

    class FakeClaimLineRepository:
        def __init__(self, db):
            assert db is not None

        def find_for_dispute(self, dispute_id):
            assert dispute_id == DISPUTE_ID
            return [make_claim_line()]

    monkeypatch.setattr(
        agent_module,
        "DisputeClaimLineRepository",
        FakeClaimLineRepository,
    )
    response = ContractPricingAgent(retrieval_service=retrieval).analyze_dispute(
        request=ContractPricingRequest(dispute_id=DISPUTE_ID),
        organization_id=ORG_ID,
        db=object(),
    )

    assert response.contract_document_assessments[0].classifier_document_type == "CONTRACT"
    assert response.contract_document_assessments[0].classifier_method == "RULE_BASED"
    assert response.contract_document_assessments[0].classifier_confidence == 0.75
    assert response.contract_document_assessments[0].classifier_requires_review is False
    assert len(response.candidates) == 1
    assert response.claim_line_reviews[0].status == ClaimLinePricingMatchStatus.POSSIBLE_CODE_MATCH
    assert retrieval.closed is False  # injected service remains caller-owned


def test_agent_handles_dispute_with_no_claim_lines(monkeypatch):
    retrieval = FakeRetrieval([make_document(document_type="CONTRACT")], [make_chunk("Fee schedule rate: $100")])

    class FakeClaimLineRepository:
        def __init__(self, db):
            pass

        def find_for_dispute(self, dispute_id):
            return []

    monkeypatch.setattr(
        agent_module,
        "DisputeClaimLineRepository",
        FakeClaimLineRepository,
    )
    response = ContractPricingAgent(retrieval_service=retrieval).analyze_dispute(
        request=ContractPricingRequest(dispute_id=DISPUTE_ID),
        organization_id=ORG_ID,
        db=object(),
    )

    assert response.claim_line_reviews == []
    assert any("No canonical claim service lines" in item for item in response.limitations)
