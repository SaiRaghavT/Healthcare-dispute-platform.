"""Optional document-ingestion contracts for payer-side QPA workflows."""

from .qpa_extraction_schemas import (
    DocumentReference,
    ExtractionProcessingStatus,
    ExtractionReviewStatus,
    PageExtraction,
    QPAExtractionResult,
    QPAFieldCandidate,
    QPAFieldIdentificationResult,
    QPAIdentifiedField,
    QPAIdentifiedFieldCandidate,
    QPAIngestionResult,
    TextLocation,
)
from .qpa_field_identifier import identify_qpa_fields
from .qpa_field_normalizer import normalize_qpa_fields
from .qpa_field_validator import validate_qpa_fields
from .qpa_evidence_assessor import assess_qpa_evidence
from .qpa_evidence_assessment_schemas import (
    QPAEvidenceAssessmentResult,
    QPAFieldEvidenceAssessment,
)
from .qpa_normalization_schemas import (
    NormalizedFieldCandidate,
    NormalizedFieldResult,
    QPAAmountNormalizationRules,
    QPAFieldNormalizationResult,
)
from .qpa_field_validation_schemas import (
    QPAFieldValidationFinding,
    QPAFieldValidationResult,
    ValidatedQPAField,
    ValidatedQPAFieldCandidate,
)
from .qpa_pdf_extractor import extract_pdf_text
from .qpa_result_assembler import assemble_qpa_result
from .qpa_result_assembly_schemas import QPAResultAssembly

__all__ = [
    "DocumentReference",
    "ExtractionProcessingStatus",
    "ExtractionReviewStatus",
    "PageExtraction",
    "QPAExtractionResult",
    "QPAFieldCandidate",
    "QPAFieldIdentificationResult",
    "QPAIdentifiedField",
    "QPAIdentifiedFieldCandidate",
    "QPAIngestionResult",
    "NormalizedFieldCandidate",
    "NormalizedFieldResult",
    "QPAAmountNormalizationRules",
    "QPAFieldNormalizationResult",
    "QPAFieldValidationFinding",
    "QPAFieldValidationResult",
    "QPAEvidenceAssessmentResult",
    "QPAFieldEvidenceAssessment",
    "ValidatedQPAField",
    "ValidatedQPAFieldCandidate",
    "TextLocation",
    "identify_qpa_fields",
    "normalize_qpa_fields",
    "validate_qpa_fields",
    "assess_qpa_evidence",
    "extract_pdf_text",
    "assemble_qpa_result",
    "QPAResultAssembly",
]
