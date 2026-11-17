from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from backend.app.modules.payer_preidr.schemas.document_ocr import (
    OCRCodeDescription,
    OCRFieldConflict,
    OCRResult,
    OCRSourceReference,
)


FIXTURE_MARKER_PREFIX = b"MOCK_OCR_FIXTURE="
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
_SIMULATED_DESCRIPTION = (
    "Synthetic fixture reference only; not an official code description."
)


class MockOCRFixtureNotFound(ValueError):
    """Raised when an upload does not explicitly select a registered fixture."""


class OCRAdapter(Protocol):
    def extract(
        self,
        filename: str,
        content: bytes,
        *,
        document_id: str,
    ) -> OCRResult: ...


@dataclass(frozen=True)
class OCRFixture:
    fixture_id: str
    filename: str
    extension: str
    document_type: str
    pages: tuple[str, ...]
    fields: dict[str, Any]
    required_fields: tuple[str, ...]
    field_pages: dict[str, int]
    field_confidence: dict[str, float]
    conflicting_candidates: dict[str, tuple[tuple[str, int], ...]]
    carc_codes: tuple[str, ...] = ()
    rarc_codes: tuple[str, ...] = ()
    unreadable: bool = False


_FIXTURES = (
    OCRFixture(
        fixture_id="scanned-eob",
        filename="mock-ocr-eob.pdf",
        extension=".pdf",
        document_type="EOB",
        pages=(
            "SIMULATED EXPLANATION OF BENEFITS\n"
            "Claim Number: MOCK-CLM-EOB-1001\n"
            "Member ID: MOCK-MEMBER-1001\n"
            "Provider: Synthetic Clinic\n"
            "Date of Service: 2026-10-15\n"
            "Billed Amount: 1500.00\n"
            "Allowed Amount: 1200.00",
            "Paid Amount: 900.00\n"
            "Adjustment Amount: 300.00\n"
            "CARC: 45\n"
            "RARC: N1",
        ),
        fields={
            "claim_id": "MOCK-CLM-EOB-1001",
            "member_id": "MOCK-MEMBER-1001",
            "provider_name": "Synthetic Clinic",
            "service_date": date(2026, 10, 15),
            "billed_amount": Decimal("1500.00"),
            "allowed_amount": Decimal("1200.00"),
            "paid_amount": Decimal("900.00"),
            "adjustment_amount": Decimal("300.00"),
            "diagnosis_codes": ("J18.9",),
            "procedure_codes": ("99213",),
        },
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={
            "claim_id": 1,
            "member_id": 1,
            "provider_name": 1,
            "service_date": 1,
            "billed_amount": 1,
            "allowed_amount": 1,
            "paid_amount": 2,
            "adjustment_amount": 2,
            "diagnosis_codes": 1,
            "procedure_codes": 1,
            "carc_codes": 2,
            "rarc_codes": 2,
        },
        field_confidence={},
        conflicting_candidates={},
        carc_codes=("45",),
        rarc_codes=("N1",),
    ),
    OCRFixture(
        fixture_id="era-remittance",
        filename="mock-ocr-era.png",
        extension=".png",
        document_type="ERA",
        pages=(
            "SIMULATED ELECTRONIC REMITTANCE ADVICE\n"
            "Claim Number: MOCK-CLM-ERA-2001\n"
            "Date of Service: 2026-09-10\n"
            "Billed Amount: 880.00\n"
            "Allowed Amount: 700.00\n"
            "Paid Amount: 650.00\n"
            "Adjustment Amount: 50.00\n"
            "CARC: 1\n"
            "RARC: N2",
        ),
        fields={
            "claim_id": "MOCK-CLM-ERA-2001",
            "service_date": date(2026, 9, 10),
            "billed_amount": Decimal("880.00"),
            "allowed_amount": Decimal("700.00"),
            "paid_amount": Decimal("650.00"),
            "adjustment_amount": Decimal("50.00"),
        },
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={
            "claim_id": 1,
            "service_date": 1,
            "billed_amount": 1,
            "allowed_amount": 1,
            "paid_amount": 1,
            "adjustment_amount": 1,
            "carc_codes": 1,
            "rarc_codes": 1,
        },
        field_confidence={},
        conflicting_candidates={},
        carc_codes=("1",),
        rarc_codes=("N2",),
    ),
    OCRFixture(
        fixture_id="denial-letter",
        filename="mock-ocr-denial-letter.jpg",
        extension=".jpg",
        document_type="DENIAL_LETTER",
        pages=(
            "SIMULATED DENIAL LETTER\n"
            "Claim Number: MOCK-CLM-DENIAL-3001\n"
            "Member ID: MOCK-MEMBER-3001\n"
            "Date of Service: 2026-08-03\n"
            "Reason: Synthetic fixture denial reason for demonstration.",
        ),
        fields={
            "claim_id": "MOCK-CLM-DENIAL-3001",
            "member_id": "MOCK-MEMBER-3001",
            "service_date": date(2026, 8, 3),
        },
        required_fields=("claim_id",),
        field_pages={"claim_id": 1, "member_id": 1, "service_date": 1},
        field_confidence={},
        conflicting_candidates={},
    ),
    OCRFixture(
        fixture_id="missing-fields",
        filename="mock-ocr-missing-fields.pdf",
        extension=".pdf",
        document_type="EOB",
        pages=(
            "SIMULATED EXPLANATION OF BENEFITS\n"
            "Claim Number: MOCK-CLM-MISSING-4001",
        ),
        fields={"claim_id": "MOCK-CLM-MISSING-4001"},
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={"claim_id": 1},
        field_confidence={},
        conflicting_candidates={},
    ),
    OCRFixture(
        fixture_id="conflicting-values",
        filename="mock-ocr-conflicting-values.png",
        extension=".png",
        document_type="ERA",
        pages=(
            "SIMULATED ELECTRONIC REMITTANCE ADVICE\n"
            "Claim Number: MOCK-CLM-CONFLICT-5001\n"
            "Date of Service: 2026-07-14\n"
            "Billed Amount: 1250.00",
            "Billed Amount: 1520.00\n"
            "Allowed Amount: 1000.00\n"
            "Paid Amount: 900.00",
        ),
        fields={
            "claim_id": "MOCK-CLM-CONFLICT-5001",
            "service_date": date(2026, 7, 14),
            "allowed_amount": Decimal("1000.00"),
            "paid_amount": Decimal("900.00"),
        },
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={
            "claim_id": 1,
            "service_date": 1,
            "billed_amount": 1,
            "allowed_amount": 2,
            "paid_amount": 2,
        },
        field_confidence={},
        conflicting_candidates={
            "billed_amount": (("1250.00", 1), ("1520.00", 2))
        },
    ),
    OCRFixture(
        fixture_id="low-confidence",
        filename="mock-ocr-low-confidence.jpg",
        extension=".jpg",
        document_type="EOB",
        pages=(
            "SIMULATED EXPLANATION OF BENEFITS\n"
            "Claim Number: MOCK-CLM-LOW-6001\n"
            "Date of Service: 2026-06-02\n"
            "Billed Amount: 500.00",
        ),
        fields={
            "claim_id": "MOCK-CLM-LOW-6001",
            "service_date": date(2026, 6, 2),
            "billed_amount": Decimal("500.00"),
        },
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={"claim_id": 1, "service_date": 1, "billed_amount": 1},
        field_confidence={"claim_id": 0.38, "service_date": 0.54},
        conflicting_candidates={},
    ),
    OCRFixture(
        fixture_id="unreadable",
        filename="mock-ocr-unreadable.pdf",
        extension=".pdf",
        document_type="UNKNOWN",
        pages=(),
        fields={},
        required_fields=(
            "claim_id",
            "service_date",
            "billed_amount",
            "allowed_amount",
            "paid_amount",
        ),
        field_pages={},
        field_confidence={},
        conflicting_candidates={},
        unreadable=True,
    ),
)

FIXTURES_BY_FILENAME = {fixture.filename: fixture for fixture in _FIXTURES}
FIXTURES_BY_ID = {fixture.fixture_id: fixture for fixture in _FIXTURES}


def fixture_marker(fixture_id: str) -> bytes:
    if fixture_id not in FIXTURES_BY_ID:
        raise MockOCRFixtureNotFound("Unknown mock OCR fixture.")
    return FIXTURE_MARKER_PREFIX + fixture_id.encode("ascii")


def _validate_fixture_upload(
    fixture: OCRFixture,
    content: bytes,
) -> None:
    if fixture.extension == ".pdf":
        has_expected_signature = content.lstrip().startswith(b"%PDF-")
    elif fixture.extension in {".jpg", ".jpeg"}:
        has_expected_signature = content.startswith(b"\xff\xd8\xff")
    else:
        has_expected_signature = content.startswith(b"\x89PNG\r\n\x1a\n")

    if not has_expected_signature or fixture_marker(fixture.fixture_id) not in content:
        raise MockOCRFixtureNotFound(
            "Upload does not match the selected mock OCR fixture."
        )


def _field_value_text(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (tuple, list)):
        return ", ".join(str(item) for item in value)
    return str(value)


class MockOCRAdapter:
    """Deterministic OCR simulation selected only by registered fixture filename."""

    def extract(
        self,
        filename: str,
        content: bytes,
        *,
        document_id: str,
    ) -> OCRResult:
        normalized_filename = Path(filename).name.casefold()
        fixture = FIXTURES_BY_FILENAME.get(normalized_filename)
        if fixture is None:
            raise MockOCRFixtureNotFound(
                "No registered mock OCR fixture matches this filename."
            )
        _validate_fixture_upload(fixture, content)

        source_references: list[OCRSourceReference] = []
        field_confidence: dict[str, float] = {}
        extracted_fields = dict(fixture.fields)
        if fixture.carc_codes:
            extracted_fields["carc_codes"] = fixture.carc_codes
        if fixture.rarc_codes:
            extracted_fields["rarc_codes"] = fixture.rarc_codes
        for field_name, value in extracted_fields.items():
            page_number = fixture.field_pages[field_name]
            confidence = fixture.field_confidence.get(field_name, 0.94)
            field_confidence[field_name] = confidence
            source_references.append(
                OCRSourceReference(
                    field_name=field_name,
                    page_number=page_number,
                    source_snippet=f"{field_name}: {_field_value_text(value)}",
                    value=_field_value_text(value),
                    source_type="MOCK_FIXTURE",
                )
            )

        conflicts: list[OCRFieldConflict] = []
        for field_name, values in fixture.conflicting_candidates.items():
            conflict_sources = [
                OCRSourceReference(
                    field_name=field_name,
                    page_number=page_number,
                    source_snippet=f"{field_name}: {value}",
                    value=value,
                    source_type="MOCK_FIXTURE",
                )
                for value, page_number in values
            ]
            conflicts.append(
                OCRFieldConflict(
                    field_name=field_name,
                    candidates=conflict_sources,
                )
            )
            source_references.extend(conflict_sources)
            field_confidence[field_name] = 0.25

        for required_field in fixture.required_fields:
            field_confidence.setdefault(required_field, 0.0)

        missing_fields = [
            field_name
            for field_name in fixture.required_fields
            if field_name not in fixture.fields
            and field_name not in fixture.conflicting_candidates
        ]
        if fixture.unreadable:
            extraction_status = "UNREADABLE"
            missing_fields = list(fixture.required_fields)
        elif missing_fields or conflicts or any(
            confidence < 0.60 for confidence in field_confidence.values()
        ):
            extraction_status = "PARTIAL"
        else:
            extraction_status = "SUCCESS"

        code_descriptions = [
            OCRCodeDescription(
                code_system="CARC",
                code=code,
                description=_SIMULATED_DESCRIPTION,
                reference_source="MOCK_FIXTURE",
            )
            for code in fixture.carc_codes
        ] + [
            OCRCodeDescription(
                code_system="RARC",
                code=code,
                description=_SIMULATED_DESCRIPTION,
                reference_source="MOCK_FIXTURE",
            )
            for code in fixture.rarc_codes
        ]
        return OCRResult(
            document_id=document_id,
            document_type=fixture.document_type,
            extraction_provider="MOCK_OCR",
            extraction_mode="MOCK_OCR",
            extracted_text="\n".join(fixture.pages),
            page_texts=list(fixture.pages),
            claim_id=fixture.fields.get("claim_id"),
            member_id=fixture.fields.get("member_id"),
            provider_name=fixture.fields.get("provider_name"),
            service_date=fixture.fields.get("service_date"),
            billed_amount=fixture.fields.get("billed_amount"),
            allowed_amount=fixture.fields.get("allowed_amount"),
            paid_amount=fixture.fields.get("paid_amount"),
            adjustment_amount=fixture.fields.get("adjustment_amount"),
            diagnosis_codes=list(fixture.fields.get("diagnosis_codes", ())),
            procedure_codes=list(fixture.fields.get("procedure_codes", ())),
            carc_codes=list(fixture.carc_codes),
            rarc_codes=list(fixture.rarc_codes),
            code_descriptions=code_descriptions,
            field_confidence=field_confidence,
            page_number=1 if fixture.pages else None,
            page_count=len(fixture.pages) if fixture.pages else None,
            source_references=source_references,
            missing_fields=missing_fields,
            conflicting_fields=conflicts,
            extraction_status=extraction_status,
        )


mock_ocr_adapter = MockOCRAdapter()
