import asyncio
import base64
import struct
import zlib
from io import BytesIO
from unittest.mock import patch

from pypdf import PdfWriter

from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    document_intelligence_agent,
)
from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)
from backend.app.modules.payer_preidr.agents.payment_validation_agent import (
    payment_validation_agent,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow
from backend.app.modules.payer_preidr.services.claim_reconciliation_service import (
    reconcile_claim,
)
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    FIXTURES_BY_ID,
    fixture_marker,
)


_ONE_PIXEL_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////"
    "2wBDAf//////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQ"
    "AAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAH/"
    "xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAE/AKf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA"
    "/9oACAEDAQE/AKf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAECAQE/AKf/2Q=="
)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    payload = chunk_type + data
    return (
        struct.pack(">I", len(data))
        + payload
        + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)
    )


def _fixture_content(fixture_id: str) -> bytes:
    fixture = FIXTURES_BY_ID[fixture_id]
    marker = fixture_marker(fixture_id)
    if fixture.extension == ".pdf":
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buffer = BytesIO()
        writer.write(buffer)
        return buffer.getvalue() + b"\n" + marker
    if fixture.extension == ".png":
        image = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + _png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + _png_chunk(b"IEND", b"")
        )
        return image + marker
    return _ONE_PIXEL_JPEG + marker


def test_py02_multiple_documents_preserve_identity_and_feed_py03():
    eob_content = _fixture_content("scanned-eob")
    era_content = _fixture_content("era-remittance")
    state = {
        "filename": "mock-ocr-eob.pdf",
        "content": eob_content,
        "document_id": "doc-workflow-eob",
        "uploaded_documents": [
            {
                "document_id": "doc-workflow-era",
                "filename": "mock-ocr-era.png",
                "content_base64": base64.b64encode(era_content).decode("ascii"),
            }
        ],
        "agent_status": {},
    }

    async def analyze(filename: str, content: bytes):
        document_id = (
            "doc-workflow-eob"
            if filename == "mock-ocr-eob.pdf"
            else "doc-workflow-era"
        )
        return document_intelligence_agent.process_document(
            filename,
            content,
            document_id=document_id,
        )

    with patch.object(workflow, "_analyze_document_isolated", side_effect=analyze):
        py02_result = asyncio.run(workflow.run_py02(state))

    document_results = py02_result["document_results"]
    assert [item["document_id"] for item in document_results] == [
        "doc-workflow-eob",
        "doc-workflow-era",
    ]
    assert [item["ocr_result"]["document_id"] for item in document_results] == [
        "doc-workflow-eob",
        "doc-workflow-era",
    ]
    assert str(document_results[0]["extracted_fields"]["billed_amount"]) == "1500.00"
    assert document_results[1]["extracted_fields"]["carc_codes"] == ["1"]

    dispute = {
        "id": "PD-MOCK-OCR-INTEGRATION",
        "claimId": "MOCK-CLM-EOB-1001",
        "provider": "Synthetic Clinic",
        "member": "Synthetic Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "900.00",
        "adjustments": "300.00",
        "memberResponsibility": "0.00",
        "claim": {
            "diagnosisCodes": ["J18.9"],
            "procedureCodes": ["99213"],
        },
    }
    py03_result = reconcile_claim(dispute, document_results[0])

    assert py03_result["comparisons"]["claim_id"]["status"] == "MATCH"
    assert py03_result["comparisons"]["billed_amount"]["status"] == "MATCH"
    assert py03_result["comparisons"]["paid_amount"]["evidence"][0]["location"] == {
        "page": 2
    }

    py04_result = data_validation_agent.validate(
        dispute,
        document_results[0],
        py03_result,
    )
    py06_result = payment_validation_agent.validate(
        dispute,
        document_results[0],
        py03_result,
        py04_result,
    )

    assert "conflict.billed_amount_matches_document" in {
        item["rule_id"] for item in py04_result["rule_details"]
    }
    assert py06_result["comparisons"]["billed_amount"]["status"] == "MATCH"
