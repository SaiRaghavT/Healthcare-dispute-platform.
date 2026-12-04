"""Regression and generalization tests for dynamic, evidence-grounded A04 CARC/RARC Intelligence."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.agent import (
    CarcRarcIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.assessment_repository import (
    CarcRarcAssessmentRepository,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.evidence_gating import (
    build_claim_evidence_bundle,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.llm_rebuttal import (
    CarcRarcLLMRebuttalService,
    contains_unsupported_assertions,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    CarcRarcInterpretationRequest,
)


def _offline_agent(llm_caller=None) -> CarcRarcIntelligenceAgent:
    svc = CarcRarcLLMRebuttalService(llm_caller=llm_caller)
    svc._ollama_checked = True
    svc._ollama_is_online = False
    if llm_caller is None:
        svc.is_available = lambda: False  # type: ignore[method-assign]
    return CarcRarcIntelligenceAgent(rebuttal_service=svc, repository=CarcRarcAssessmentRepository())


def test_1_no_carc_or_rarc_codes_returns_insufficient_evidence():
    agent = _offline_agent()
    req = CarcRarcInterpretationRequest(claim_id=uuid4(), organization_id=uuid4())
    out = agent.interpret(req)

    assert out.execution_status == "INSUFFICIENT_EVIDENCE"
    assert out.assessment_status == "INSUFFICIENT_EVIDENCE"
    assert out.recommended_dispute_arguments == []
    assert out.confidence == Decimal("0.00")
    assert "no carc or rarc" in out.clinical_rebuttal.lower()
    assert "medically necessary" not in out.clinical_rebuttal.lower()


@pytest.mark.parametrize(
    "carcs,rarcs,expected_count",
    [
        (["CO-45"], [], 1),
        ([], ["N56"], 1),
        (["CO-150", "CO-45"], ["N56", "MA01"], 4),
    ],
)
def test_2_3_4_carc_only_rarc_only_and_multiple_codes(carcs, rarcs, expected_count):
    agent = _offline_agent()
    req = CarcRarcInterpretationRequest(
        claim_id=uuid4(),
        organization_id=uuid4(),
        carc_codes=carcs,
        rarc_codes=rarcs,
        procedure_code="99284",
        clinical_summary="Emergency encounter with acute chest pain evaluation.",
    )
    out = agent.interpret(req)

    assert out.execution_status == "COMPLETED"
    assert out.assessment_status == "EVIDENCE_GROUNDED"
    assert len(out.claim_level_codes) == expected_count


def test_5_codes_with_persisted_claim_remittance_a02_and_a09_evidence(monkeypatch):
    org_id = uuid4()
    claim_id = uuid4()
    analysis_id = uuid4()
    doc_id = uuid4()

    claim_row = SimpleNamespace(
        canonical_claim_id=claim_id,
        provider_organization_id=org_id,
        source_claim_id="SYN-CLM-A",
        registration_version=1,
        normalized_claim={
            "billed_amount": "1200.00",
            "date_of_service": "2026-11-20",
            "payer_organization_id": str(uuid4()),
            "lines": [{"line_number": 1, "service_code": "99285", "units": 1, "source_net_amount": "1200.00"}],
        },
    )
    a02_row = SimpleNamespace(
        analysis_id=analysis_id,
        analysis_version=1,
        source_snapshot_hash="sha256:test-hash-a02",
        result={"financial": {"billed_amount_effective": "1200.00", "allowed_amount_effective": "800.00", "paid_amount_effective": "640.00"}},
    )

    class FakeDB:
        def scalar(self, stmt):
            s = str(stmt)
            if "canonical_claim_analysis" in s:
                return a02_row
            if "canonical_claim" in s:
                return claim_row
            return None

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot.accepted_remittance_snapshot",
        lambda db, *, source_type, source_id, lock_for_share=False: {
            "active_adjudications": [{
                "adjudication": {
                    "adjudication_id": "ADJ-100",
                    "evidence": {
                        "payer_reported_allowed_amount": {"amount": "800.00"},
                        "payer_paid_amount": {"amount": "640.00"},
                        "adjustments": [{"group_code": "CO", "reason_code": "50"}],
                        "rarcs": ["N115"],
                    },
                }
            }]
        },
    )

    from backend.app.modules.provider_preidr.services.A08_document_processing import document_service as doc_mod
    monkeypatch.setattr(
        doc_mod.DocumentService,
        "list_claim_documents",
        lambda self, *, claim_id, organization_id: [
            SimpleNamespace(
                document_id=doc_id,
                metadata_json={"a09_intelligence": {"extracted_entities": [{"field_name": "clinical_summary", "extracted_value": "Acute trauma stabilization."}]}},
            )
        ],
    )

    agent = _offline_agent()
    out = agent.interpret(CarcRarcInterpretationRequest(claim_id=claim_id, organization_id=org_id), db=FakeDB(), persist=False)

    assert out.execution_status == "COMPLETED"
    assert out.assessment_status == "EVIDENCE_GROUNDED"
    assert {c.code for c in out.claim_level_codes} == {"50", "N115"}
    ref_types = {r["source_type"] for r in out.evidence_references}
    assert {"CANONICAL_CLAIM", "REMITTANCE_ADJUDICATION", "A02_ANALYSIS", "A09_DOCUMENT_INTELLIGENCE"} <= ref_types


def test_6_missing_or_conflicting_evidence_gates_output():
    agent = _offline_agent()

    # Missing clinical & procedure context -> LIMITED_INTERPRETATION
    limited = agent.interpret(
        CarcRarcInterpretationRequest(claim_id=uuid4(), organization_id=uuid4(), carc_codes=["CO-50"])
    )
    assert limited.assessment_status == "LIMITED_INTERPRETATION"
    assert limited.missing_evidence
    assert "medically necessary" not in limited.clinical_rebuttal.lower()

    # Conflicting paid > allowed -> NEEDS_REVIEW
    conflicting = agent.interpret(
        CarcRarcInterpretationRequest(
            claim_id=uuid4(),
            organization_id=uuid4(),
            carc_codes=["CO-45"],
            procedure_code="85025",
            allowed_amount=Decimal("50.00"),
            paid_amount=Decimal("90.00"),
            clinical_summary="CBC lab panel.",
        )
    )
    assert conflicting.execution_status == "NEEDS_REVIEW"
    assert conflicting.assessment_status == "NEEDS_REVIEW"
    assert any("exceeds allowed amount" in lim for lim in conflicting.limitations)


def test_7_8_two_claims_isolated_and_distinct_evidence(monkeypatch):
    org_id = uuid4()
    claim_a = uuid4()
    claim_b = uuid4()

    claims = {
        claim_a: SimpleNamespace(
            canonical_claim_id=claim_a,
            provider_organization_id=org_id,
            source_claim_id="CLM-A",
            registration_version=1,
            normalized_claim={"billed_amount": "500.00", "lines": [{"line_number": 1, "service_code": "99283"}]},
        ),
        claim_b: SimpleNamespace(
            canonical_claim_id=claim_b,
            provider_organization_id=org_id,
            source_claim_id="CLM-B",
            registration_version=1,
            normalized_claim={"billed_amount": "900.00", "lines": [{"line_number": 1, "service_code": "80053"}]},
        ),
    }

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot.accepted_remittance_snapshot",
        lambda db, *, source_type, source_id, lock_for_share=False: {
            "active_adjudications": [{
                "adjudication": {
                    "adjudication_id": f"ADJ-{source_id}",
                    "evidence": {
                        "adjustments": [{"group_code": "CO", "reason_code": "16" if source_id == claim_a else "45"}],
                    },
                }
            }]
        },
    )

    from backend.app.modules.provider_preidr.services.A08_document_processing import document_service as doc_mod
    monkeypatch.setattr(doc_mod.DocumentService, "list_claim_documents", lambda self, *, claim_id, organization_id: [])

    class ScopedDB:
        def scalar(self, stmt):
            if "canonical_claim_analysis" in str(stmt):
                return None
            compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
            for cid, obj in claims.items():
                if str(cid) in compiled or cid.hex in compiled:
                    return obj
            return None

    bundle_a = build_claim_evidence_bundle(claim_a, org_id, db=ScopedDB())
    bundle_b = build_claim_evidence_bundle(claim_b, org_id, db=ScopedDB())

    assert bundle_a.carc_codes == ["CO-16"]
    assert bundle_a.procedure_codes == ["99283"]
    assert bundle_b.carc_codes == ["CO-45"]
    assert bundle_b.procedure_codes == ["80053"]
    assert "80053" not in bundle_a.procedure_codes
    assert "99283" not in bundle_b.procedure_codes


def test_9_unsupported_llm_assertions_are_rejected():
    assert contains_unsupported_assertions(
        "This proves underpayment and qualifies for federal IDR as an in-network provider.",
        has_carc_or_rarc=True,
        has_clinical_summary=True,
    ) is True

    # Mock LLM returns unsupported assertion -> agent falls back to grounded deterministic output
    agent = _offline_agent(
        llm_caller=lambda prompt: json.dumps({
            "rebuttal_text": "This claim qualifies for federal IDR and proves underpayment with patient consent.",
            "dispute_arguments": ["Proves underpayment."],
            "confidence": 0.99,
        })
    )
    out = agent.interpret(
        CarcRarcInterpretationRequest(
            claim_id=uuid4(),
            organization_id=uuid4(),
            carc_codes=["CO-45"],
            procedure_code="85025",
            clinical_summary="CBC test ordered for anemia workup.",
        )
    )
    assert out.llm_enhanced is False
    assert "qualifies for federal idr" not in out.clinical_rebuttal.lower()


def test_10_11_allowed_to_paid_not_underpayment_and_missing_qpa_stays_none():
    bundle = build_claim_evidence_bundle(
        uuid4(),
        uuid4(),
        request=CarcRarcInterpretationRequest(
            claim_id=uuid4(),
            carc_codes=["CO-45"],
            procedure_code="85025",
            billed_amount=Decimal("200.00"),
            allowed_amount=Decimal("100.00"),
            paid_amount=Decimal("80.00"),
            clinical_summary="CBC ordered for diagnostic evaluation.",
        ),
    )
    assert bundle.qpa_amount is None

    agent = _offline_agent()
    out = agent.interpret(
        CarcRarcInterpretationRequest(
            claim_id=bundle.claim_id,
            organization_id=bundle.organization_id,
            carc_codes=["CO-45"],
            procedure_code="85025",
            billed_amount=Decimal("200.00"),
            allowed_amount=Decimal("100.00"),
            paid_amount=Decimal("80.00"),
            clinical_summary="CBC ordered for diagnostic evaluation.",
        )
    )
    assert "proves underpayment" not in out.clinical_rebuttal.lower()
    assert "eligible for idr" not in out.clinical_rebuttal.lower()


def test_12_existing_unsupported_assessment_marked_stale_unsupported():
    repo = CarcRarcAssessmentRepository()
    legacy_row = SimpleNamespace(
        assessment_id=uuid4(),
        claim_id=uuid4(),
        provider_organization_id=uuid4(),
        input_hash="legacy-hash",
        claim_version=1,
        created_at=datetime.now(timezone.utc),
        carc_codes=[],
        rarc_codes=[],
        claim_level_codes=[],
        line_level_codes={},
        primary_disallowance_reason="No specific adjustment reason codes provided.",
        overall_denial_category="OTHER",
        is_downcoded=False,
        clinical_rebuttal="Generic unsupported rebuttal.",
        recommended_dispute_arguments=["Generic arg"],
        rule_or_model_version="CMS_X12_835_2026_V1",
        llm_enhanced=True,
        confidence=Decimal("0.95"),
        source_artifacts={"carc_count": "0", "rarc_count": "0"},
    )
    saved = repo._record_to_saved(legacy_row)
    assert saved.result.execution_status == "NEEDS_REVIEW"
    assert saved.result.assessment_status == "STALE_UNSUPPORTED"
    assert saved.result.limitations
