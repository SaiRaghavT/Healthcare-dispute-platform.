from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.explanation import explain_financials
from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import (
    ClaimFinancialReference,
    FinancialConsolidationRequest,
    SavedFinancialConsolidation,
)
from backend.app.modules.provider_preidr.schemas.snapshot_integrity import canonicalize_snapshot
from backend.app.modules.provider_preidr.services.A12_financial_analysis import service


@pytest.fixture
def consolidation(monkeypatch):
    organization = uuid4()
    source, canonical, digest = canonicalize_snapshot(
        {"snapshot_schema_version": "1.0", "claim": {"example": True}}
    )
    references = tuple(
        ClaimFinancialReference(
            claim_id=uuid4(), analysis_id=uuid4(), analysis_version=2,
            source_snapshot_hash=digest, assessment_id=uuid4(), assessment_version=3,
        )
        for _ in range(2)
    )
    assessments = {
        ref.assessment_id: SimpleNamespace(
            analysis_id=ref.analysis_id, analysis_version=2, assessment_version=3,
            source_snapshot_hash=digest, is_latest=True, assessment_status="COMPLETED",
            analysis_kind="LEGACY", legacy_analysis_id=ref.analysis_id,
            currency="USD", total_potential_underpayment=Decimal("10.11"),
            findings=[SimpleNamespace(
                finding_type="POTENTIAL_UNDERPAYMENT", finding_id=uuid4(), line_number=1,
                analysis_id=ref.analysis_id, analysis_version=2, source_snapshot_hash=digest,
                currency="USD", benchmark_id=uuid4(), benchmark_version=1,
                potential_underpayment_amount=Decimal("10.11"),
            )],
        )
        for ref in references
    }
    snapshot = SimpleNamespace(
        analysis_status="COMPLETED", analysis_version=2, source_snapshot_hash=digest,
        source_snapshot=source, source_snapshot_canonical=canonical,
        currency="USD", currency_consistent=True, is_latest=True,
        effective_billed_amount=Decimal("100.10"), effective_allowed_amount=Decimal("80.20"),
        effective_paid_amount=Decimal("50.30"), lines=[SimpleNamespace(line_number=1)],
    )

    def assessment_for_org(db, *, assessment_id, authorized_organization_id):
        return assessments.get(assessment_id) if authorized_organization_id == organization else None

    monkeypatch.setattr(service, "get_underpayment_assessment_by_id", assessment_for_org)
    monkeypatch.setattr(service, "_duplicate_source_claims", lambda *args, **kwargs: set())
    monkeypatch.setattr(service, "resolve_analysis_owner", lambda *args, **kwargs: organization)
    monkeypatch.setattr(service, "get_a02_analysis_snapshot", lambda *args, **kwargs: snapshot)
    monkeypatch.setattr(
        service, "find_analysis_source",
        lambda db, *, analysis_id: SimpleNamespace(
            dispute_claim_id=next(ref.claim_id for ref in references if ref.analysis_id == analysis_id),
            intake_id=None,
        ),
    )
    request = FinancialConsolidationRequest(
        claims=references, currency="USD", administrative_fees="1.10",
        arbitration_costs="2.20", recovery_fractions={"half": "0.5", "none": "0"},
    )
    return organization, request, assessments[references[0].assessment_id], snapshot


def test_aggregates_persisted_totals_and_explicit_costs(consolidation):
    org, request, _, _ = consolidation
    result = service.consolidate_financials(None, request=request, authorized_organization_id=org)
    assert result.total_billed_exposure == Decimal("200.20")
    assert result.total_allowed == Decimal("160.40")
    assert result.total_paid == Decimal("100.60")
    assert result.total_underpayment_exposure == Decimal("20.22")
    assert result.net_projected_recovery == Decimal("16.92")
    assert result.scenario_projections["half"].net_projected_recovery == Decimal("6.81")
    assert result.scenario_projections["none"].net_projected_recovery == Decimal("-3.30")
    assert tuple(claim.reference for claim in result.claims) == request.claims
    assert result.claims[0].underpayment_lines[0].benchmark_version == 1


def test_run_persists_exact_references_and_rejects_duplicate_version(consolidation, monkeypatch):
    org, request, _, _ = consolidation
    actor, result_id = uuid4(), uuid4()
    captured = []

    def append(db, **kwargs):
        captured.append(kwargs)
        if len(captured) == 1:
            return SavedFinancialConsolidation(
                consolidation_id=kwargs["consolidation_id"], version=kwargs["version"],
                created_by=kwargs["created_by"], created_at=datetime.now(timezone.utc), result=kwargs["result"],
            )
        return None

    monkeypatch.setattr(service, "append_consolidation", append)
    inputs = dict(request=request, organization_id=org, created_by=actor, consolidation_id=result_id, version=2)
    saved = service.run_financial_consolidation(None, **inputs)
    assert (saved.consolidation_id, saved.version, saved.created_by) == (result_id, 2, actor)
    assert tuple(claim.reference for claim in saved.result.claims) == request.claims
    assert captured[0]["organization_id"] == org
    with pytest.raises(service.FinancialConsolidationBlocked, match="version already exists"):
        service.run_financial_consolidation(None, **inputs)


@pytest.mark.parametrize(
    ("target", "field", "value", "message"),
    [
        ("assessment", "assessment_version", 4, "requested input versions"),
        ("assessment", "is_latest", False, "current, completed"),
        ("assessment", "assessment_status", "PARTIAL", "current, completed"),
        ("assessment", "currency", "EUR", "requested currency"),
        ("assessment", "total_potential_underpayment", None, "required financial amount"),
        ("assessment", "total_potential_underpayment", Decimal("99.99"), "does not reconcile"),
        ("snapshot", "is_latest", False, "newer A02"),
        ("snapshot", "effective_paid_amount", None, "required financial amount"),
        ("snapshot", "source_snapshot_canonical", "{}", "requested completed result"),
    ],
)
def test_fails_closed_for_invalid_upstream_results(consolidation, target, field, value, message):
    org, request, assessment, snapshot = consolidation
    setattr(assessment if target == "assessment" else snapshot, field, value)
    with pytest.raises(service.FinancialConsolidationBlocked, match=message):
        service.consolidate_financials(None, request=request, authorized_organization_id=org)


def test_blocks_duplicate_claims_lines_and_cross_tenant_reads(consolidation):
    org, request, assessment, _ = consolidation
    duplicate = request.model_copy(update={"claims": (request.claims[0], request.claims[0])})
    with pytest.raises(service.FinancialConsolidationBlocked, match="double-count"):
        service.consolidate_financials(None, request=duplicate, authorized_organization_id=org)
    with pytest.raises(service.FinancialConsolidationBlocked, match="unavailable"):
        service.consolidate_financials(None, request=request, authorized_organization_id=uuid4())
    assessment.findings += assessment.findings
    with pytest.raises(service.FinancialConsolidationBlocked, match="duplicate or unmatched"):
        service.consolidate_financials(None, request=request, authorized_organization_id=org)


def test_blocks_different_ids_for_same_source_claim(consolidation, monkeypatch):
    org, request, _, _ = consolidation
    legacy_id, canonical_id = (ref.claim_id for ref in request.claims)

    def find_duplicates(db, *, organization_id, claim_ids):
        assert organization_id == org and claim_ids == {legacy_id, canonical_id}
        return {legacy_id, canonical_id}

    monkeypatch.setattr(service, "_duplicate_source_claims", find_duplicates)
    with pytest.raises(service.FinancialConsolidationBlocked, match="same source claim"):
        service.consolidate_financials(None, request=request, authorized_organization_id=org)


def test_rejects_float_costs(consolidation):
    _, request, _, _ = consolidation
    with pytest.raises(ValidationError, match="decimal string or integer"):
        FinancialConsolidationRequest.model_validate(request.model_dump() | {"administrative_fees": 0.1})


def test_saved_result_freshness_checks_inputs_and_benchmarks(consolidation, monkeypatch):
    org, request, assessment, _ = consolidation
    result = service.consolidate_financials(None, request=request, authorized_organization_id=org)
    saved = SavedFinancialConsolidation(
        consolidation_id=uuid4(), version=1, created_by=uuid4(),
        created_at=datetime.now(timezone.utc), result=result,
    )
    versions = {
        (line.benchmark_id, line.benchmark_version)
        for claim in result.claims for line in claim.underpayment_lines
    }

    def current_benchmarks(db, *, organization_id, currency, references):
        assert organization_id == org and currency == "USD"
        return references & versions

    monkeypatch.setattr(service, "_current_benchmarks", current_benchmarks)
    check = lambda: service.check_consolidation_freshness(
        None, saved=saved, authorized_organization_id=org,
    )
    assert check().status == "CURRENT"

    first_line = result.claims[0].underpayment_lines[0]
    versions.remove((first_line.benchmark_id, first_line.benchmark_version))
    assessment.is_latest = False
    stale = check()
    assert stale.status == "STALE"
    assert [issue.code for issue in stale.issues] == ["UPSTREAM_RESULT_CHANGED", "BENCHMARK_UNAVAILABLE"]
    assert stale.issues[1].benchmark_id == first_line.benchmark_id
    assert saved.result == result
    with pytest.raises(service.FinancialConsolidationBlocked, match="unavailable"):
        service.check_consolidation_freshness(None, saved=saved, authorized_organization_id=uuid4())


@pytest.mark.parametrize("valid_order", [True, False])
def test_explanation_renders_calculated_facts_and_falls_back_on_invalid_model_output(
    consolidation, monkeypatch, valid_order
):
    import langchain_ollama

    org, request, _, _ = consolidation
    result = service.consolidate_financials(None, request=request, authorized_organization_id=org)
    topics = '["net_recovery","underpayment","costs","scenarios"]'
    if not valid_order:
        topics = '["underpayment","underpayment","costs","scenarios"]'

    def invoke(prompt):
        assert str(org) not in prompt
        assert "16.92" not in prompt
        return SimpleNamespace(content='{"topics":' + topics + "}")

    monkeypatch.setenv("OLLAMA_MODEL", "test-model")
    monkeypatch.setattr(langchain_ollama, "ChatOllama", lambda **kwargs: SimpleNamespace(invoke=invoke))
    explanation = explain_financials(result)
    assert len(explanation.paragraphs) == 4
    if valid_order:
        assert explanation.model == "test-model"
        assert "USD 16.92" in explanation.paragraphs[0]
    else:
        assert explanation.model is None
        assert "USD 20.22" in explanation.paragraphs[0]
