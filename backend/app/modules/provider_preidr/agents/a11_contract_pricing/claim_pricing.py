"""Review contract rates on canonical claims before a dispute exists."""

from datetime import date, datetime, timezone
from hashlib import sha256
import json
import logging
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.benchmark_resolver import resolve_benchmarks
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
    DatabaseContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import EvidenceDocumentInput
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.agent import ContractPricingAgent
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    ClaimBenchmarkVerificationRequest,
    ClaimLineBenchmarkReadiness,
    ClaimPricingResponse,
    PricingCandidateReviewStatus,
    PricingTermCandidate,
)
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkVerificationStatus,
    VerifiedContractBenchmark,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.pdf_extractor import PDFExtractor
from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service import DocumentRetrievalService
from backend.app.modules.provider_preidr.services.A09_document_intelligence.word_extractor import (
    DOC_MIME,
    DOCX_MIME,
    extract_word,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_matcher import RetrievedEvidenceChunk


logger = logging.getLogger(__name__)


class ClaimPricingService:
    def __init__(self, db: Session, organization_id: UUID):
        self.db = db
        self.organization_id = organization_id
        self.documents = DocumentRetrievalService()
        self.benchmarks = DatabaseContractualBenchmarkRepository(db, organization_id)

    def _claim(self, claim_id: UUID, *, lock: bool = False) -> CanonicalClaim:
        statement = select(CanonicalClaim).where(
            CanonicalClaim.canonical_claim_id == claim_id,
            CanonicalClaim.provider_organization_id == self.organization_id,
        )
        claim = self.db.scalar(statement.with_for_update() if lock else statement)
        if claim is None:
            raise LookupError("Claim not found in the selected provider organization.")
        return claim

    def _contract_documents(self, claim_id: UUID) -> list[dict]:
        return [
            record
            for record in self.documents.repository.find_by_claim_id(
                str(claim_id), str(self.organization_id)
            )
            if record.get("document_type") in {
                "CONTRACT_DOCUMENT", "CONTRACT", "PROVIDER_CONTRACT", "CONTRACT_AMENDMENT"
            }
        ]

    def _read_candidates(
        self, claim_id: UUID, record: dict
    ) -> tuple[str, dict[UUID, PricingTermCandidate]]:
        document_id = str(record["document_id"])
        document = self.documents.retrieve_document(document_id, str(self.organization_id))
        checksum = sha256(document["file_bytes"]).hexdigest()
        if checksum != record["content_sha256"] or checksum != document["checksum"]:
            raise ValueError("The original file does not match the registered checksum.")

        try:
            if document["mime_type"] == "application/pdf":
                pages = PDFExtractor().extract(document["file_bytes"], document_id, document["filename"])
            elif document["mime_type"] in {DOC_MIME, DOCX_MIME}:
                pages = extract_word(document)
            else:
                raise ValueError("Pricing extraction supports PDF and Word contracts.")
        except ValueError:
            raise
        except Exception as error:
            logger.exception("Could not extract contract document %s", document_id)
            raise ValueError("Could not extract text from this contract.") from error

        source = EvidenceDocumentInput(document_id=UUID(document_id), file_name=document["filename"])
        candidates = {}
        for page in pages:
            if not page.page_content.strip() or page.metadata.get("format") == "raw_text":
                continue
            chunk = RetrievedEvidenceChunk(
                document_id=document_id,
                page_number=page.metadata.get("page_number") if document["mime_type"] == "application/pdf" else None,
                text=page.page_content,
            )
            for candidate in ContractPricingAgent._extract_candidates(source, chunk):
                identity = json.dumps([
                    str(claim_id), document_id, checksum, candidate.page_number,
                    candidate.term_kind, candidate.source_text,
                ])
                candidate_id = uuid5(NAMESPACE_URL, "claim-contract-pricing:" + identity)
                candidates[candidate_id] = candidate.model_copy(update={"candidate_id": candidate_id})
        return checksum, candidates

    def analyze(self, claim_id: UUID) -> ClaimPricingResponse:
        claim = self._claim(claim_id)
        documents = self._contract_documents(claim_id)
        candidates = []
        benchmarks = {}
        source_names = {}
        limitations = []
        for document in documents:
            try:
                _, extracted = self._read_candidates(claim_id, document)
            except FileNotFoundError:
                limitations.append(f'{document["document_name"]}: Original file is unavailable.')
                continue
            except ValueError as error:
                limitations.append(f'{document["document_name"]}: {error}')
                continue
            if not extracted:
                limitations.append(f'{document["document_name"]}: No pricing passages were extracted.')
            for candidate_id, candidate in extracted.items():
                benchmark = self.benchmarks.get_benchmark_by_id(candidate_id)
                status = PricingCandidateReviewStatus.PENDING_REVIEW
                if benchmark is not None:
                    if benchmark.verification_status == BenchmarkVerificationStatus.VERIFIED:
                        status = PricingCandidateReviewStatus.VERIFIED
                        benchmarks[benchmark.benchmark_id] = benchmark
                        source_names[candidate.document_id] = document["document_name"]
                    else:
                        status = PricingCandidateReviewStatus.STALE
                candidates.append(candidate.model_copy(update={"review_status": status}))
        line_benchmarks = self._resolve_claim_lines(claim)
        shared_matches = [line.benchmark for line in line_benchmarks if line.benchmark is not None]
        for benchmark in shared_matches:
            benchmarks[benchmark.benchmark_id] = benchmark
        source_names.update(self._source_names({b.source_document_id for b in shared_matches} - source_names.keys()))
        if not documents and not shared_matches:
            limitations.append("No verified rate matched this claim. Upload a contract document to review pricing.")
        return ClaimPricingResponse(
            payer_identifier=claim.normalized_claim.get("payer_organization_id"),
            candidates=candidates,
            verified_benchmarks=list(benchmarks.values()),
            line_benchmarks=line_benchmarks,
            benchmark_source_names=source_names,
            limitations=limitations,
        )

    def list_benchmark_sources(self, claim_id: UUID) -> dict[UUID, str]:
        claim = self._claim(claim_id)
        return self._source_names({
            line.benchmark.source_document_id
            for line in self._resolve_claim_lines(claim) if line.benchmark is not None
        })

    def _source_names(self, document_ids: set[UUID]) -> dict[UUID, str]:
        names = {}
        for document_id in sorted(document_ids):
            document = self.documents.repository.find_by_id(
                document_id=str(document_id),
                organization_id=str(self.organization_id),
            )
            if document:
                names[document_id] = document["document_name"]
        return names

    def _resolve_claim_lines(self, claim: CanonicalClaim) -> list[ClaimLineBenchmarkReadiness]:
        payer = claim.normalized_claim.get("payer_organization_id")
        return [self._line_benchmark(payer, line) for line in claim.normalized_claim.get("lines", [])]

    def _line_benchmark(self, payer: str | None, line: dict) -> ClaimLineBenchmarkReadiness:
        codes = (
            item.get("selected", {}).get("code") if isinstance(item, dict) else item
            for item in line.get("modifier_concepts") or ()
        )
        modifiers = tuple(sorted({code.strip().upper() for code in codes if isinstance(code, str) and code.strip()}))
        code, day, currency = line.get("service_code"), line.get("service_date"), line.get("currency")
        identity = dict(line_number=line.get("line_number"), service_code=code, modifiers=modifiers)
        if not all((payer, code, day, currency)):
            return ClaimLineBenchmarkReadiness(**identity, status="Claim pricing details missing")
        try:
            service_date = date.fromisoformat(day)
        except (TypeError, ValueError):
            return ClaimLineBenchmarkReadiness(**identity, status="Service date unavailable")
        context = dict(
            payer_identifier=payer, service_code=code, service_date=service_date,
            currency=currency, provider_identifier=None,
        )
        candidates = self.benchmarks.get_candidate_benchmarks(**context)
        result = resolve_benchmarks(candidates, modifiers=modifiers, **context)
        if result.benchmark is not None:
            status = "Applicable rate verified"
        elif result.status == "AMBIGUOUS":
            status = "Multiple applicable rates"
        elif candidates and not any(tuple(sorted(b.modifiers)) == modifiers for b in candidates):
            status = "Modifier mismatch"
        elif candidates:
            status = "Rate basis or terms do not apply"
        else:
            status = "Verified rate missing"
        return ClaimLineBenchmarkReadiness(**identity, status=status, benchmark=result.benchmark)

    def verify(
        self, claim_id: UUID, request: ClaimBenchmarkVerificationRequest, reviewer_id: UUID
    ) -> VerifiedContractBenchmark:
        claim = self._claim(claim_id, lock=True)
        document = next(
            (record for record in self._contract_documents(claim_id)
             if record["document_id"] == request.source_document_id),
            None,
        )
        if document is None:
            raise LookupError("Contract document is not linked to this claim.")
        checksum, candidates = self._read_candidates(claim_id, document)
        candidate = candidates.get(request.candidate_id)
        if candidate is None:
            raise ValueError("The source passage changed. Find pricing candidates again before verifying.")

        ContractPricingAgent._require_line_basis(candidate, request.expected_amount_basis)
        ContractPricingAgent._require_source_amount(candidate, request.expected_allowed_amount)
        if request.provider_identifier is not None or not request.payer_wide_applicability_confirmed:
            raise ValueError("Verify only terms whose payer-wide applicability you have confirmed.")
        payer_identifier = claim.normalized_claim.get("payer_organization_id")
        if not payer_identifier or request.payer_identifier.upper() != str(payer_identifier).strip().upper():
            raise ValueError("The payer identifier must match the payer on the canonical claim.")
        if request.currency != "USD":
            raise ValueError("Claim pricing verification currently supports explicit USD amounts.")
        if not re.search(r"(?<![A-Za-z0-9])" + re.escape(request.service_code) + r"(?![A-Za-z0-9])",
                         candidate.source_text, re.IGNORECASE):
            raise ValueError("The service code must appear in the source passage.")
        if not any(self._matches_line(line, request) for line in claim.normalized_claim["lines"]):
            raise ValueError("The service code, currency and effective dates must match a claim service line.")

        existing = self.benchmarks.get_benchmark_by_id(request.candidate_id)
        terms = request.model_dump(exclude={
            "candidate_id", "source_document_id", "payer_wide_applicability_confirmed", "supersedes_version"
        })
        if existing is not None:
            if (existing.verification_status == BenchmarkVerificationStatus.VERIFIED
                    and all(getattr(existing, key) == value for key, value in terms.items())):
                return existing
            if request.supersedes_version != existing.benchmark_version:
                raise ValueError("This benchmark has changed. Refresh the pricing candidates before correcting it.")
            if existing.verification_status != BenchmarkVerificationStatus.VERIFIED:
                raise ValueError("Only a verified benchmark can be corrected from this screen.")
        elif request.supersedes_version is not None:
            raise ValueError("The benchmark version to correct was not found.")
        benchmark = VerifiedContractBenchmark(
            **terms,
            benchmark_id=request.candidate_id,
            benchmark_version=existing.benchmark_version + 1 if existing else 1,
            organization_id=self.organization_id,
            verified_by=reviewer_id,
            verified_at=datetime.now(timezone.utc),
            source_page=candidate.page_number,
            source_document_id=candidate.document_id,
            source_document_hash=checksum,
            source_text=candidate.source_text,
            verification_status=BenchmarkVerificationStatus.VERIFIED,
        )
        self.benchmarks.add_benchmark(benchmark)
        return benchmark

    @staticmethod
    def _matches_line(line: dict, request: ClaimBenchmarkVerificationRequest) -> bool:
        service_date = line.get("service_date")
        if not service_date:
            return False
        try:
            day = date.fromisoformat(service_date)
        except (TypeError, ValueError):
            return False
        return (
            str(line.get("service_code") or "").upper() == request.service_code.upper()
            and line.get("currency") == request.currency
            and request.effective_from <= day
            and (request.effective_to is None or day <= request.effective_to)
        )
