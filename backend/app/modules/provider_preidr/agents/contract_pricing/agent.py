from __future__ import annotations

import re
from uuid import UUID

from langchain_core.documents import Document
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.contract_pricing.schemas import (
    ClaimLinePricingMatchStatus,
    ClaimLinePricingReview,
    ContractDocumentAssessment,
    ContractPricingRequest,
    ContractPricingResponse,
    ContractPricingResultStatus,
    PricingTermCandidate,
)
from backend.app.modules.provider_preidr.services.document_intelligence.document_classifier import (
    DocumentClassifier,
)
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalService,
)
from backend.app.modules.provider_preidr.services.contract_pricing.claim_line_repository import (
    DisputeClaimLineRepository,
)


class ContractPricingAgent:
    """Find source-backed pricing text in dispute contract documents."""

    _PRICING_TERMS = (
        ("REIMBURSEMENT", r"\breimbursement\b"),
        ("FEE_SCHEDULE", r"\bfee\s+schedule\b"),
        ("CONTRACT_RATE", r"\bcontract\s+rate\b"),
        ("PAYMENT_RATE", r"\bpayment\s+rate\b"),
        ("ALLOWED_AMOUNT", r"\ballowed\s+amount\b"),
        ("PER_DIEM", r"\bper\s+diem\b"),
        ("PERCENTAGE", r"\bpercentage\b"),
        ("DISCOUNT", r"\bdiscount\b"),
        ("RATE", r"\brate\b"),
    )
    _CONTRACT_DOCUMENT_TYPES = {
        "CONTRACT",
        "PROVIDER_CONTRACT",
        "CONTRACT_AMENDMENT",
    }

    # Values are captured as they appear in the source. They are not parsed
    # into numeric amounts or treated as verified contractual terms.
    _VALUE_PATTERN = (
        r"(?:\$\s?\d[\d,]*(?:\.\d{1,2})?|"
        r"\d+(?:\.\d+)?\s?%)"
    )

    def __init__(self, retrieval_service: EvidenceRetrievalService | None = None):
        self.retrieval_service = retrieval_service
        self.classifier = DocumentClassifier()

    def analyze_dispute(
        self,
        *,
        request: ContractPricingRequest,
        organization_id: UUID,
        db: Session,
    ) -> ContractPricingResponse:
        retrieval = self.retrieval_service or EvidenceRetrievalService()
        try:
            documents, chunks = retrieval.retrieve_evidence(
                dispute_id=request.dispute_id,
                organization_id=organization_id,
            )
            self._validate_scope(request.dispute_id, documents)
            document_by_id = {str(doc.document_id): doc for doc in documents}
            chunks_by_document: dict[str, list] = {}
            for chunk in chunks:
                if chunk.document_id in document_by_id:
                    chunks_by_document.setdefault(chunk.document_id, []).append(chunk)

            contract_ids: set[str] = set()
            contract_document_assessments: list[ContractDocumentAssessment] = []
            for document_id, doc_chunks in chunks_by_document.items():
                classification = self.classifier.classify(
                    [Document(page_content=chunk.text) for chunk in doc_chunks]
                ) if doc_chunks else None
                stored_type = (document_by_id[document_id].document_type or "").strip()
                stored_type_normalized = stored_type.upper()
                stored_says_contract = stored_type_normalized in self._CONTRACT_DOCUMENT_TYPES
                classifier_type = (
                    classification.get("document_type") if classification else None
                )
                classifier_says_contract = classifier_type == "CONTRACT"
                is_contract_candidate = stored_says_contract or classifier_says_contract
                classification_conflict = (
                    classification is not None
                    and stored_type_normalized != ""
                    and stored_says_contract != classifier_says_contract
                )
                review_recommended = (
                    classification is None
                    or classification.get("requires_review", True)
                    or classification_conflict
                )
                contract_document_assessments.append(
                    ContractDocumentAssessment(
                        document_id=document_by_id[document_id].document_id,
                        file_name=document_by_id[document_id].file_name,
                        stored_document_type=stored_type or None,
                        classifier_document_type=classifier_type,
                        classifier_method=(
                            classification.get("classification_method")
                            if classification else None
                        ),
                        classifier_confidence=(
                            classification.get("confidence")
                            if classification else None
                        ),
                        classifier_requires_review=(
                            classification.get("requires_review")
                            if classification else None
                        ),
                        is_contract_candidate=is_contract_candidate,
                        classification_conflict=classification_conflict,
                        review_recommended=review_recommended,
                    )
                )
                if is_contract_candidate:
                    contract_ids.add(document_id)

            # Documents without chunks still need an explicit assessment so
            # their stored metadata does not disappear from the response.
            assessed_document_ids = {
                str(assessment.document_id)
                for assessment in contract_document_assessments
            }
            for document_id, doc in document_by_id.items():
                if document_id in assessed_document_ids:
                    continue
                stored_type = (doc.document_type or "").strip()
                stored_says_contract = stored_type.upper() in self._CONTRACT_DOCUMENT_TYPES
                contract_document_assessments.append(
                    ContractDocumentAssessment(
                        document_id=doc.document_id,
                        file_name=doc.file_name,
                        stored_document_type=stored_type or None,
                        is_contract_candidate=stored_says_contract,
                        review_recommended=True,
                    )
                )
                if stored_says_contract:
                    contract_ids.add(document_id)

            candidates: list[PricingTermCandidate] = []
            for document_id in sorted(contract_ids):
                source_doc = document_by_id[document_id]
                for chunk in chunks_by_document.get(document_id, []):
                    candidates.extend(self._extract_candidates(source_doc, chunk))

            claim_line_rows = DisputeClaimLineRepository(db).find_for_dispute(
                request.dispute_id
            )
            claim_line_reviews = self._match_claim_lines(
                claim_line_rows,
                candidates,
            )

            if not documents or not chunks:
                status = ContractPricingResultStatus.INSUFFICIENT_DATA
            elif candidates:
                status = ContractPricingResultStatus.CANDIDATES_FOUND
            else:
                status = ContractPricingResultStatus.NO_CANDIDATES

            limitations = [
                "Results are text candidates only and require human review against the complete contract.",
                "No rate is verified as applicable, and no reimbursement or eligibility decision is made.",
                "A09 rule-based document classification and extracted chunks may omit context, tables, amendments, or scanned text.",
                "Claim matching only detects an exact service-code mention in a candidate passage. It does not confirm contract applicability, effective dates, payer or product scope, place-of-service rules, modifiers, or payment amounts.",
            ]
            if not contract_ids:
                limitations.append(
                    "No associated document was identified as a contract by its stored type or A09 classifier."
                )
            if not claim_line_reviews:
                limitations.append(
                    "No canonical claim service lines are currently associated with this dispute."
                )

            return ContractPricingResponse(
                dispute_id=request.dispute_id,
                status=status,
                contract_document_assessments=contract_document_assessments,
                candidates=candidates,
                claim_line_reviews=claim_line_reviews,
                evaluated_document_ids=[doc.document_id for doc in documents],
                limitations=limitations,
            )
        finally:
            if self.retrieval_service is None:
                retrieval.close()

    @classmethod
    def _extract_candidates(cls, source_doc, chunk) -> list[PricingTermCandidate]:
        output: list[PricingTermCandidate] = []
        # Keep a table heading with its following row, or a service-code line
        # with a pricing line. Avoid pulling a neighboring priced row into the
        # excerpt when the current row already contains a value.
        lines = [line.strip() for line in chunk.text.splitlines() if line.strip()]
        if len(lines) > 1:
            passage_terms: dict[str, set[str]] = {}
            for index, line in enumerate(lines):
                kinds = {
                    kind
                    for kind, pattern in cls._PRICING_TERMS
                    if re.search(pattern, line, flags=re.IGNORECASE)
                }
                if not kinds:
                    continue
                current_has_value = bool(
                    re.search(cls._VALUE_PATTERN, line, flags=re.IGNORECASE)
                )
                context = [line]
                if current_has_value:
                    if index > 0 and not re.search(
                        cls._VALUE_PATTERN,
                        lines[index - 1],
                        flags=re.IGNORECASE,
                    ):
                        context.insert(0, lines[index - 1])
                elif index + 1 < len(lines):
                    context.append(lines[index + 1])
                passage = re.sub(r"\s+", " ", " ".join(context)).strip()[:1200]
                passage_terms.setdefault(passage, set()).update(kinds)
            passages = list(passage_terms.items())
        else:
            text = lines[0] if lines else chunk.text
            passages = []
            for sentence in re.split(r"(?<=[.!?;])\s+", text):
                sentence = re.sub(r"\s+", " ", sentence).strip()[:1200]
                kinds = {
                    kind
                    for kind, pattern in cls._PRICING_TERMS
                    if re.search(pattern, sentence, flags=re.IGNORECASE)
                }
                if kinds:
                    passages.append((sentence, kinds))
        for text, kinds in passages:
            if not text:
                continue
            # Only report values found in the same source passage as the
            # pricing language; retain the passage so a person can review it.
            values = re.findall(cls._VALUE_PATTERN, text, flags=re.IGNORECASE)
            output.append(
                PricingTermCandidate(
                    document_id=source_doc.document_id,
                    file_name=source_doc.file_name,
                    page_number=chunk.page_number,
                    chunk_id=chunk.chunk_id,
                    chunk_index=chunk.chunk_index,
                    term_kind=", ".join(sorted(kinds)),
                    candidate_value="; ".join(dict.fromkeys(values)) or None,
                    source_text=text,
                )
            )
        return output

    @staticmethod
    def _match_claim_lines(
        claim_line_rows: list[dict],
        candidates: list[PricingTermCandidate],
    ) -> list[ClaimLinePricingReview]:
        reviews: list[ClaimLinePricingReview] = []
        for row in claim_line_rows:
            raw_service_code = row.get("service_code")
            service_code = (
                str(raw_service_code).strip()
                if raw_service_code is not None
                else None
            )
            service_code = service_code or None
            if service_code and candidates:
                code_pattern = (
                    r"(?<![A-Za-z0-9])"
                    + re.escape(str(service_code).strip())
                    + r"(?![A-Za-z0-9])"
                )
                matched_terms = [
                    candidate
                    for candidate in candidates
                    if re.search(
                        code_pattern,
                        candidate.source_text,
                        flags=re.IGNORECASE,
                    )
                ]
                status = (
                    ClaimLinePricingMatchStatus.POSSIBLE_CODE_MATCH
                    if matched_terms
                    else ClaimLinePricingMatchStatus.NO_EXPLICIT_CODE_MATCH
                )
                explanation = (
                    "The exact service code appears in this pricing passage; a person must verify that the term applies to this claim line."
                    if matched_terms
                    else "No candidate pricing passage contains this exact service code. This does not establish that the contract has no applicable term."
                )
            elif not candidates:
                matched_terms = []
                status = ClaimLinePricingMatchStatus.NO_CONTRACT_CANDIDATES
                explanation = "No candidate contract pricing passages were available to compare with this claim line."
            else:
                matched_terms = []
                status = ClaimLinePricingMatchStatus.INSUFFICIENT_LINE_DATA
                explanation = "The claim line has no service code for exact-code matching."

            reviews.append(
                ClaimLinePricingReview(
                    line_item_id=row["line_item_id"],
                    dispute_claim_id=row["dispute_claim_id"],
                    line_number=row["line_number"],
                    service_code_system=row.get("service_code_system"),
                    service_code=service_code,
                    service_description=row.get("service_description"),
                    service_date=row.get("service_date"),
                    place_of_service=row.get("place_of_service"),
                    units=row.get("units"),
                    currency=row.get("currency"),
                    status=status,
                    matched_terms=matched_terms,
                    explanation=explanation,
                )
            )
        return reviews

    @staticmethod
    def _validate_scope(dispute_id: UUID, documents: list) -> None:
        for document in documents:
            if document.dispute_id != dispute_id:
                raise ValueError(
                    f"Document {document.document_id} is outside the requested dispute scope."
                )
