from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from langchain_core.documents import Document
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    ClaimLinePricingMatchStatus,
    BenchmarkVerificationRequest,
    BenchmarkVerificationResponse,
    ClaimLinePricingReview,
    ContractDocumentAssessment,
    ContractPricingRequest,
    ContractPricingResponse,
    ContractPricingResultStatus,
    PricingTermCandidate,
    PricingCandidateQueueResponse,
    PricingCandidateReviewResponse,
    PricingCandidateReviewStatus,
    PricingExtractionSummary,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.candidate_repository import (
    ContractPricingCandidateRepository,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.pricing_candidate_extractor import (
    PricingCandidateExtractor,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier import (
    DocumentClassifier,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalService,
)
from backend.app.modules.provider_preidr.services.A11_contract_pricing.claim_line_repository import (
    DisputeClaimLineRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
    DatabaseContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
    DocumentRepository,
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

    def __init__(
        self,
        retrieval_service: EvidenceRetrievalService | None = None,
        candidate_extractor: PricingCandidateExtractor | None = None,
    ):
        self.retrieval_service = retrieval_service
        self.classifier = DocumentClassifier()
        self.candidate_extractor = candidate_extractor or PricingCandidateExtractor()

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
            extraction_runs: list[dict[str, object]] = []
            for document_id in sorted(contract_ids):
                source_doc = document_by_id[document_id]
                for chunk in chunks_by_document.get(document_id, []):
                    extracted, extraction_metadata = self.candidate_extractor.extract(
                        source_doc=source_doc,
                        chunk=chunk,
                        deterministic_fallback=self._extract_candidates,
                    )
                    candidates.extend(extracted)
                    extraction_runs.append(extraction_metadata)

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
                extraction=PricingExtractionSummary(
                    ai_used=any(bool(run.get("used_ai")) for run in extraction_runs),
                    provider=(
                        "OLLAMA"
                        if any(bool(run.get("used_ai")) for run in extraction_runs)
                        else None
                    ),
                    model=(
                        self.candidate_extractor.model
                        if any(bool(run.get("used_ai")) for run in extraction_runs)
                        else None
                    ),
                    prompt_version=(
                        extraction_runs[0].get("prompt_version")
                        if extraction_runs
                        and any(bool(run.get("used_ai")) for run in extraction_runs)
                        else None
                    ),
                    fallback_used=any(
                        bool(run.get("fallback_used")) for run in extraction_runs
                    ),
                    fallback_reasons=sorted(
                        {
                            str(run["fallback_reason"])
                            for run in extraction_runs
                            if run.get("fallback_reason")
                        }
                    ),
                ),
            )
        finally:
            if self.retrieval_service is None:
                retrieval.close()

    def analyze_and_persist_candidates(
        self, *, request: ContractPricingRequest, organization_id: UUID, db: Session,
    ) -> ContractPricingResponse:
        """Run pricing discovery and persist candidates in the caller's transaction."""
        analysis = self.analyze_dispute(request=request, organization_id=organization_id, db=db)
        return self.persist_analysis_candidates(response=analysis, organization_id=organization_id, db=db)

    @staticmethod
    def persist_analysis_candidates(
        *,
        response: ContractPricingResponse,
        organization_id: UUID,
        db: Session,
    ) -> ContractPricingResponse:
        """Persist candidates generated by a successful API analysis."""
        source_hashes: dict[UUID, str] = {}
        document_repository = DocumentRepository()
        for document_id in set(response.evaluated_document_ids):
            record = document_repository.find_by_id(
                document_id=str(document_id),
                organization_id=str(organization_id),
            )
            if (
                record is None
                or str(record.get("dispute_id")) != str(response.dispute_id)
            ):
                raise ValueError(
                    "A candidate source document is outside the authorized dispute."
                )
            source_hash = record.get("content_sha256")
            if not isinstance(source_hash, str) or not re.fullmatch(
                r"[a-fA-F0-9]{64}", source_hash
            ):
                raise ValueError(
                    f"Source document {document_id} has no valid SHA-256 checksum."
                )
            source_hashes[document_id] = source_hash

        candidate_repository = ContractPricingCandidateRepository(db, organization_id)
        candidate_repository.mark_stale_candidates(
            dispute_id=response.dispute_id,
            current_source_hashes=source_hashes,
        )
        candidates = candidate_repository.persist_candidates(
            dispute_id=response.dispute_id,
            candidates=response.candidates,
            source_hashes=source_hashes,
        ) if response.candidates else []
        persisted_by_identity = {
            ContractPricingAgent._candidate_identity(candidate): candidate
            for candidate in candidates
        }
        claim_line_reviews = [
            review.model_copy(
                update={
                    "matched_terms": [
                        persisted_by_identity.get(
                            ContractPricingAgent._candidate_identity(candidate),
                            candidate,
                        )
                        for candidate in review.matched_terms
                    ]
                }
            )
            for review in response.claim_line_reviews
        ]
        return response.model_copy(
            update={
                "candidates": candidates,
                "claim_line_reviews": claim_line_reviews,
            }
        )

    @staticmethod
    def _candidate_identity(candidate: PricingTermCandidate) -> tuple:
        return (
            candidate.document_id,
            candidate.page_number,
            candidate.chunk_id,
            candidate.chunk_index,
            candidate.term_kind,
            candidate.candidate_value,
            candidate.source_text,
        )

    @staticmethod
    def _require_line_basis(candidate: PricingTermCandidate, basis: str) -> None:
        if basis != "PER_SERVICE_LINE":
            raise ValueError("A03 requires an expected allowed amount for the complete service line.")
        if re.search(r"\bper\s+(?:service\s+)?unit\b", candidate.source_text, re.IGNORECASE):
            raise ValueError("The source passage states a per-unit rate. Use a source that states the complete service-line amount.")

    @staticmethod
    def _require_source_amount(candidate: PricingTermCandidate, amount: Decimal) -> None:
        dollar_amount = r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?"
        source_amounts = {
            match.group() for match in re.finditer(
                rf"(?<![\w$−-]){dollar_amount}(?![\w%]|[.,]\d)",
                candidate.source_text,
            )
        }
        for value in (candidate.candidate_value or "").split(";"):
            value = value.strip()
            if value in source_amounts and Decimal(value[1:].strip().replace(",", "")) == amount:
                return
        raise ValueError("The approved amount must match an explicit dollar amount in the candidate source passage.")

    def verify_candidate(
        self,
        *,
        request: BenchmarkVerificationRequest,
        organization_id: UUID,
        reviewer_id: UUID,
        db: Session,
    ) -> BenchmarkVerificationResponse:
        """Persist a human-confirmed pricing benchmark for A03 consumption."""
        candidate_repository = ContractPricingCandidateRepository(
            db, organization_id
        )
        stored_record = candidate_repository.get_candidate_for_update(
            dispute_id=request.dispute_id,
            candidate_id=request.candidate_id,
        )
        if stored_record is None:
            raise ValueError("The pricing candidate was not found in this dispute.")
        if stored_record.review_status != "PENDING_REVIEW":
            raise ValueError("Only pending pricing candidates can be verified.")
        stored_candidate = PricingTermCandidate.model_validate(
            stored_record.candidate_data
        )

        analysis = self.analyze_dispute(
            request=ContractPricingRequest(dispute_id=request.dispute_id),
            organization_id=organization_id,
            db=db,
        )

        candidate = next(
            (
                item
                for item in analysis.candidates
                if item.document_id == stored_candidate.document_id
                and item.page_number == stored_candidate.page_number
                and item.chunk_id == stored_candidate.chunk_id
                and item.chunk_index == stored_candidate.chunk_index
                and item.term_kind == stored_candidate.term_kind
                and item.candidate_value == stored_candidate.candidate_value
                and item.source_text == stored_candidate.source_text
            ),
            None,
        )
        if candidate is None:
            raise ValueError(
                "The submitted pricing candidate is not present in the current "
                "A09 results for this dispute. Re-run analysis and review the "
                "current source passage."
            )

        self._require_line_basis(candidate, request.expected_amount_basis)
        self._require_source_amount(candidate, request.expected_allowed_amount)

        if request.provider_identifier is not None:
            raise ValueError(
                "A03's current A02 snapshot does not contain provider identity. "
                "Provider-specific terms cannot yet be handed off safely."
            )

        if not request.payer_wide_applicability_confirmed:
            raise ValueError(
                "Confirm that this rate is payer-wide before registering it "
                "for A03. Provider-specific applicability is not available "
                "in the current A02 snapshot."
            )

        matched_claim_line = any(
            line.service_code == request.service_code
            and candidate in line.matched_terms
            for line in analysis.claim_line_reviews
        )
        if not matched_claim_line:
            raise ValueError(
                "The selected service code must match a canonical dispute "
                "claim line in this source passage."
            )

        source_document = DocumentRepository().find_by_id(
            document_id=str(candidate.document_id),
            organization_id=str(organization_id),
        )
        if (
            source_document is None
            or str(source_document.get("dispute_id")) != str(request.dispute_id)
            or source_document.get("content_sha256") != stored_record.source_document_hash
        ):
            raise ValueError(
                "The candidate source document is outside the authorized dispute."
            )

        source_hash = source_document.get("content_sha256")
        if not isinstance(source_hash, str) or not re.fullmatch(
            r"[a-fA-F0-9]{64}", source_hash
        ):
            raise ValueError(
                "The source document has no valid SHA-256 checksum."
            )

        verified_at = datetime.now(timezone.utc)
        benchmark = VerifiedContractBenchmark(
            benchmark_id=uuid4(),
            benchmark_version=1,
            organization_id=organization_id,
            verified_by=reviewer_id,
            verified_at=verified_at,
            source_page=candidate.page_number,
            source_chunk_id=candidate.chunk_id,
            source_text=candidate.source_text,
            source_type=request.source_type,
            verification_status=BenchmarkVerificationStatus.VERIFIED,
            source_document_id=candidate.document_id,
            source_document_hash=source_hash,
            payer_identifier=request.payer_identifier,
            provider_identifier=request.provider_identifier,
            service_code=request.service_code,
            modifiers=request.modifiers,
            effective_from=request.effective_from,
            effective_to=request.effective_to,
            currency=request.currency,
            expected_allowed_amount=request.expected_allowed_amount,
            expected_amount_basis=request.expected_amount_basis,
        )
        DatabaseContractualBenchmarkRepository(
            db,
            organization_id=organization_id,
        ).add_benchmark(benchmark)
        candidate_repository.mark_verified(
            stored_record,
            reviewer_id=reviewer_id,
            benchmark_id=benchmark.benchmark_id,
            benchmark_version=benchmark.benchmark_version,
        )

        return BenchmarkVerificationResponse(
            dispute_id=request.dispute_id,
            benchmark=benchmark,
            candidate=candidate.model_copy(
                update={
                    "candidate_id": stored_record.candidate_id,
                    "review_status": PricingCandidateReviewStatus.VERIFIED,
                }
            ),
        )

    @staticmethod
    def list_candidates(
        *,
        dispute_id: UUID,
        organization_id: UUID,
        db: Session,
        review_status: PricingCandidateReviewStatus | None = None,
    ) -> PricingCandidateQueueResponse:
        records = ContractPricingCandidateRepository(db, organization_id).list_candidates(
            dispute_id=dispute_id,
            review_status=review_status.value if review_status else None,
        )
        candidates = [
            PricingTermCandidate.model_validate(record.candidate_data).model_copy(
                update={
                    "candidate_id": record.candidate_id,
                    "review_status": PricingCandidateReviewStatus(record.review_status),
                }
            )
            for record in records
        ]
        return PricingCandidateQueueResponse(
            dispute_id=dispute_id,
            candidates=candidates,
        )

    @staticmethod
    def reject_candidate(
        *,
        dispute_id: UUID,
        candidate_id: UUID,
        organization_id: UUID,
        reviewer_id: UUID,
        db: Session,
    ) -> PricingCandidateReviewResponse:
        repository = ContractPricingCandidateRepository(db, organization_id)
        record = repository.get_candidate_for_update(
            dispute_id=dispute_id,
            candidate_id=candidate_id,
        )
        if record is None:
            raise ValueError("The pricing candidate was not found in this dispute.")
        repository.mark_rejected(record, reviewer_id=reviewer_id)
        candidate = PricingTermCandidate.model_validate(record.candidate_data).model_copy(
            update={
                "candidate_id": record.candidate_id,
                "review_status": PricingCandidateReviewStatus.REJECTED,
            }
        )
        return PricingCandidateReviewResponse(
            dispute_id=dispute_id,
            candidate=candidate,
        )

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
