"""Synthetic, database-free independent claim/remittance/A02/A03 contracts."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects import postgresql

from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service as canonical
from backend.app.modules.provider_preidr.services.A02_claim_analysis import a02_remittance_snapshot as remittance
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import get_independent_snapshot
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import canonicalize_snapshot
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import UnderpaymentService
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import InMemoryContractualBenchmarkRepository
from backend.app.modules.provider_preidr.schemas.underpayment import VerifiedContractBenchmark
from backend.app.modules.provider_preidr.models.underpayment import UnderpaymentAssessment
from tests.unit.provider_preidr.test_a03_underpayment_service import _make_staged_snapshot_with_remittance


@pytest.fixture
def independent(monkeypatch):
    claim_id, provider, payer = uuid4(), uuid4(), uuid4()
    staged, _, _ = _make_staged_snapshot_with_remittance(payer_id=str(payer))
    for line in staged["lines"]:
        line["place_of_service"] = None
    section = staged["accepted_remittance"]
    target = {"source_type": "CANONICAL_CLAIM", "canonical_claim_id": str(claim_id)}
    for name in ("adjudications", "active_adjudications"):
        for item in section[name]:
            item["matching"]["accepted_target"] = target
    monkeypatch.setattr(remittance, "accepted_remittance_snapshot", lambda *a, **kw: deepcopy(section))
    data = {"provider_organization_id": str(provider), "payer_organization_id": str(payer),
            "source_claim_id": "SYNTHETIC-INDEPENDENT", "currency": "USD", "billed_amount": "250.00",
            "allowed_amount": None, "paid_amount": None, "lines": staged["lines"]}
    claim = SimpleNamespace(canonical_claim_id=claim_id, provider_organization_id=provider, normalized_claim=data)
    db = MagicMock(); db.execute.return_value.fetchall.return_value = []
    result = canonical.compute_canonical_analysis(claim, db)
    row = SimpleNamespace(analysis_id=uuid4(), canonical_claim_id=claim_id, analysis_version=3,
        source_snapshot_hash=result["source_snapshot_hash"], result=result, created_at=datetime.now(timezone.utc))
    def reader():
        session = MagicMock(); session.scalar.side_effect = [row, None, claim]
        return session
    benchmark = VerifiedContractBenchmark(benchmark_id=uuid4(), benchmark_version=1,
        source_type="PAYER_CONTRACT", verification_status="VERIFIED", source_document_id=uuid4(),
        source_document_hash="b"*64, payer_identifier=str(payer), service_code="99213", modifiers=(),
        effective_from=date(2026,1,1), currency="USD", expected_allowed_amount=Decimal("200.00"),
        expected_amount_basis="PER_SERVICE_LINE")
    return SimpleNamespace(row=row, claim=claim, reader=reader, benchmark=benchmark)


def test_exact_independent_handoff_preserves_snapshot_and_decimal_findings(independent):
    c = independent
    original = deepcopy(c.row.result)
    snapshot = get_independent_snapshot(c.reader(), c.row.analysis_id)
    service = UnderpaymentService(benchmark_repository=InMemoryContractualBenchmarkRepository([c.benchmark]))
    db = c.reader()
    response = service.assess_by_analysis_id(db, analysis_id=c.row.analysis_id,
        analysis_kind="CANONICAL_CLAIM", include_puf_references=False)
    assert response.analysis_id == c.row.analysis_id
    assert response.analysis_version == 3
    assert response.source_snapshot_hash == c.row.source_snapshot_hash
    assert response.findings[0].potential_underpayment_amount == Decimal("50.00")
    assert response.findings[0].actual_allowed_amount == Decimal("150.00")
    assert snapshot.lines[0].line_analysis_id is None
    assert snapshot.lines[0].line_details["snapshot_line_ref"] == f"{c.row.analysis_id}:1"
    assert c.row.result == original
    assert response.federal_idr_eligibility_assessed is False


def test_a02_executes_and_replays_against_a_persisted_fixture(independent):
    provider_id = independent.claim.provider_organization_id
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = []
    db.scalar.side_effect = [independent.claim, None]
    # Provider-sourced amounts must not enter the calculation as payer evidence.
    independent.claim.normalized_claim.update(allowed_amount="777.00", paid_amount="888.00")
    execution = dict(canonical_claim_id=independent.claim.canonical_claim_id,
                     provider_id=provider_id, user_id=uuid4())
    result = canonical.analyze_registered_claim(db, **execution)
    assert result.analysis_version == 1
    assert result.result["financial"]["allowed_amount_effective"] == "150.00"
    assert result.result["financial"]["paid_amount_effective"] == "120.00"
    assert result.source_snapshot_hash == result.result["source_snapshot_hash"]
    assert db.commit.call_count == 1
    db.scalar.side_effect = [independent.claim, result]
    assert canonical.analyze_registered_claim(db, **execution) is result


def test_agent_entry_points_publish_separate_operations():
    from backend.app.a02 import app as a02
    from backend.app.a03 import app as a03

    a02_paths = a02.openapi()["paths"]
    a03_paths = a03.openapi()["paths"]
    assert "post" in a02_paths["/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis"]
    assert "post" in a03_paths["/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment"]
    assert not (a02_paths.keys() & a03_paths.keys())


@pytest.mark.parametrize("change", ["hash", "version_contract", "owner", "claim", "target", "lines", "canonical"])
def test_independent_source_tampering_fails_closed(independent, change):
    c = independent
    source = c.row.result["source_snapshot"]
    if change == "hash": c.row.source_snapshot_hash = "0"*64
    elif change == "version_contract": c.row.result.pop("snapshot_contract_version")
    elif change == "owner": source["claim"]["provider_organization_id"] = str(uuid4())
    elif change == "claim": source["claim"]["canonical_claim_id"] = str(uuid4())
    elif change == "target":
        source["accepted_remittance"]["adjudications"][0]["matching"]["accepted_target"]["canonical_claim_id"] = str(uuid4())
    elif change == "lines": source["lines"][0]["service_code"] = "WRONG"
    elif change == "canonical": c.row.result["source_snapshot_canonical"] += " "
    # Even a newly consistent digest cannot bypass canonical claim/target binding.
    if change in {"target", "lines"}:
        source, canonical_text, digest = canonicalize_snapshot(source)
        c.row.result.update(source_snapshot=source, source_snapshot_canonical=canonical_text, source_snapshot_hash=digest)
        c.row.source_snapshot_hash = digest
    with pytest.raises(ValueError): get_independent_snapshot(c.reader(), c.row.analysis_id)


def test_analysis_uuid_collision_has_no_legacy_fallback(independent):
    c = independent; db = MagicMock(); db.scalar.side_effect = [c.row, c.row.analysis_id]
    with pytest.raises(ValueError, match="Ambiguous"): get_independent_snapshot(db, c.row.analysis_id)


def test_missing_benchmark_is_insufficient_evidence(independent):
    c = independent
    service = UnderpaymentService(benchmark_repository=InMemoryContractualBenchmarkRepository([]))
    response = service.assess_by_analysis_id(c.reader(), analysis_id=c.row.analysis_id,
        analysis_kind="CANONICAL_CLAIM", include_puf_references=False)
    assert response.status.value == "INSUFFICIENT_DATA"
    assert response.findings[0].potential_underpayment_amount is None


def test_both_analysis_parent_foreign_keys_are_real():
    ddl = str(CreateTable(UnderpaymentAssessment.__table__).compile(dialect=postgresql.dialect()))
    assert "FOREIGN KEY(legacy_analysis_id) REFERENCES public.claim_analysis" in ddl
    assert "FOREIGN KEY(canonical_analysis_id) REFERENCES public.canonical_claim_analysis" in ddl
    assert "chk_underpayment_assessment_analysis_kind" in ddl
