from datetime import date, datetime, timezone
from importlib import import_module
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.core.human_auth import get_current_principal
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import DeadlineIntelligenceAgent
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
    A06DeadlineRequest,
    ReviewedDeadlineFact,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence import persisted_batching, persisted_candidates
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.assessment_repository import BatchAssessmentRepository
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchReviewRequest, HumanReviewStatus, PersistedBatchRequest, PersistedCandidateSelection,
)
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context


router = import_module("backend.app.modules.provider_preidr.agents.a07_batching_intelligence.router")
app = FastAPI()
app.include_router(router.router, prefix="/api/v1/provider-preidr")


def _fact(event_date):
    return ReviewedDeadlineFact(
        event_id=uuid4(), event_date=event_date, document_id=uuid4(), document_version=1,
        document_sha256="a" * 64, reviewer_id=uuid4(), source_reference="synthetic test fixture",
        scope_key="claim",
    )


@pytest.fixture
def source(monkeypatch):
    organization, payer, reviewer = uuid4(), uuid4(), uuid4()
    start, receipt = _fact(date(2026, 7, 6)), _fact(date(2026, 7, 1))
    facts = {"remittance_date": receipt, "open_negotiation_notice_date": start}
    stamp = datetime(2026, 8, 18, tzinfo=timezone.utc)

    def fixture():
        claim = SimpleNamespace(
            canonical_claim_id=uuid4(), provider_organization_id=organization,
            intake_id=uuid4(), registration_version=1, source_payload_sha256="b" * 64,
            registered_at=datetime(2026, 6, 30, tzinfo=timezone.utc),
            normalized_claim={
                "payer_organization_id": str(payer), "patient_id": str(uuid4()),
                "lines": [{"line_number": 1, "service_code": "99285", "service_code_system": "CPT",
                           "service_date": "2026-06-25"}],
            },
        )
        inputs = A06DeadlineRequest(
            claim_id=claim.canonical_claim_id, organization_id=organization,
            remittance_date=receipt.event_date, open_negotiation_notice_date=start.event_date,
            receipt_evidence_ref=str(receipt.event_id), as_of_date=stamp.date(), state_of_service="TX",
        )
        deadline_result = DeadlineIntelligenceAgent().evaluate(inputs, evidence=facts)
        deadline = SimpleNamespace(
            assessment_id=uuid4(), input_hash="c" * 64, created_at=stamp,
            inputs=inputs.model_dump(mode="json"), result=deadline_result.model_dump(mode="json"),
        )
        eligibility = SimpleNamespace(
            determination_id=uuid4(), input_hash="d" * 64, created_at=stamp,
            claim_version=1, status="ELIGIBLE", statutory_regime="FEDERAL_NSA",
            is_eligible=True, unresolved_facts=[], exclusion_reasons=[], coverage_type="COMMERCIAL_FULLY_INSURED",
            evaluated_facts={"state_of_service": "TX"},
        )
        line = SimpleNamespace(
            line_number=1, intake_line_id=uuid4(), service_code="99285", service_code_system="CPT",
            service_date=date(2026, 6, 25),
        )
        return claim, eligibility, deadline, line

    fixtures = [fixture(), fixture()]
    as_of = max(date.fromisoformat(m["due_date"]) for m in fixtures[0][2].result["milestones"]
                if m["stage"] == "OPEN_NEGOTIATION_PERIOD")
    for _, _, deadline, _ in fixtures:
        deadline.result["as_of_date"] = as_of.isoformat()
        deadline.inputs["as_of_date"] = as_of.isoformat()
    monkeypatch.setattr(persisted_candidates, "resolve_workflow_events", lambda *_: {
        "deadline_reviewed_facts": {key: value.model_dump(mode="json") for key, value in facts.items()},
    })
    return fixtures, ProviderContext(organization, reviewer), as_of


class EvidenceSession:
    """Models returned by the repository queries, with no database connection."""

    def __init__(self, claim, eligibility, deadline, line):
        self.claim = claim
        self.line = line
        self.answers = iter([None, eligibility, deadline, None])
        self.evidence_is_current = True

    def scalar(self, statement, params=None):
        return next(self.answers)

    def scalars(self, statement):
        return [self.line]

    def get(self, model, identifier):
        return SimpleNamespace(provider_organization_id=self.claim.provider_organization_id, linked_dispute_id=None)

    def execute(self, statement, params):
        if "checksum" in params:
            return SimpleNamespace(scalar_one=lambda: self.evidence_is_current)
        return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: {"npi": "1992837465"}))


class AssessmentSession:
    def __init__(self):
        self.records = []
        self.commits = 0

    def add(self, row):
        self.records.append(row)

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def scalar(self, statement):
        params = statement.compile().params
        if statement.is_insert:
            if any(row.tenant_id == params["tenant_id"] and row.input_hash == params["input_hash"]
                   for row in self.records):
                return None
            from backend.app.modules.provider_preidr.models.batch_assessment import BatchAssessmentRecord
            row = BatchAssessmentRecord(**params)
            self.add(row)
            return row
        values = set(params.values())
        return next((row for row in self.records
                     if row.assessment_id in values and row.tenant_id in values), None)

    def scalars(self, statement):
        values = set(statement.compile().params.values())
        return SimpleNamespace(one=lambda: next(
            row for row in self.records if row.tenant_id in values and row.input_hash in values
        ))


def _select(fixture):
    claim, eligibility, deadline, _ = fixture
    return PersistedCandidateSelection(
        canonical_claim_id=claim.canonical_claim_id, a05_determination_id=eligibility.determination_id,
        a06_assessment_id=deadline.assessment_id,
    )


def _wire(monkeypatch, source):
    fixtures, provider, as_of = source
    by_id = {fixture[0].canonical_claim_id: fixture for fixture in fixtures}
    monkeypatch.setattr(router, "current_evaluation_date", lambda: as_of)
    monkeypatch.setattr(router, "load_owned_claim", lambda db, organization, claim_id: (
        by_id[claim_id][0] if claim_id in by_id and organization == provider.organization_id else None
    ))
    monkeypatch.setattr(router, "resolve_candidate", lambda db, claim, selection, day: (
        persisted_candidates.resolve_candidate(EvidenceSession(*by_id[claim.canonical_claim_id]), claim, selection, day)
    ))
    monkeypatch.setattr(router, "find_organization_membership", lambda *args, **kwargs: SimpleNamespace(
        is_active=True, role_name="PROVIDER_REVIEWER",
    ))
    for name in ("current_evaluation_date", "load_owned_claim", "resolve_candidate"):
        monkeypatch.setattr(persisted_batching, name, getattr(router, name))


def test_two_claim_assessment_review_and_repository_round_trip(monkeypatch, source):
    fixtures, provider, _ = source
    _wire(monkeypatch, source)
    db = AssessmentSession()
    result = router._run_batch(PersistedBatchRequest(candidates=list(map(_select, fixtures))), provider, db)
    assert not result.unresolved_claims
    assert len(result.proposed_batches) == 1
    group = result.proposed_batches[0]
    assert group.status == "ELIGIBLE"
    assert set(group.claim_ids) == {str(row[0].canonical_claim_id) for row in fixtures}
    assert set(group.line_item_ids) == {str(row[3].intake_line_id) for row in fixtures}
    assert result.human_review_status == "PENDING"
    assert BatchAssessmentRepository().get_assessment(str(provider.organization_id), result.assessment_id, db=db) == result

    reviewed = router.review_assessment(UUID(result.assessment_id), BatchReviewRequest(
        reviewer_decision=HumanReviewStatus.APPROVED,
    ), provider, db)
    assert reviewed.reviewed_by == str(provider.user_id)
    assert reviewed.proposed_batches[0].human_review_status == "APPROVED"
    assert BatchAssessmentRepository().get_assessment(str(provider.organization_id), result.assessment_id, db=db) == reviewed
    replay = router._run_batch(PersistedBatchRequest(candidates=list(map(_select, fixtures))), provider, db)
    assert replay == reviewed
    assert len(db.records) == 1
    with pytest.raises(HTTPException, match="cannot be reviewed"):
        router.review_assessment(UUID(result.assessment_id), BatchReviewRequest(
            reviewer_decision=HumanReviewStatus.REJECTED,
        ), provider, db)

    regenerated = router.regenerate_assessment(UUID(result.assessment_id), provider, db)
    assert regenerated.assessment_id != result.assessment_id
    assert regenerated.human_review_status == "PENDING"


def test_a07_rejects_superseded_a06_document(source):
    fixtures, _, as_of = source
    fixture = fixtures[0]
    session = EvidenceSession(*fixture)
    session.evidence_is_current = False
    with pytest.raises(persisted_candidates.CandidateUnresolved, match="source document changed"):
        persisted_candidates.resolve_candidate(session, fixture[0], _select(fixture), as_of)


def test_graph_a07_uses_the_persisted_batch_operation(monkeypatch, source):
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.persisted_batching import node_a07_batching_intelligence

    fixtures, provider, _ = source
    _wire(monkeypatch, source)
    db = AssessmentSession()
    ids = [fixture[0].canonical_claim_id for fixture in fixtures]
    result = node_a07_batching_intelligence({
        "run_batching_intelligence": True, "batching_claim_ids": ids,
        "organization_id": provider.organization_id, "db_session": db,
    })
    assert result["batching_status"] == "ELIGIBLE"
    assert result["batching_assessment_id"] == str(db.records[0].assessment_id)
    assert set(result["batched_groups"][0]["claim_ids"]) == set(map(str, ids))
    assert db.commits == 0


def test_stale_and_missing_pins_are_unresolved_and_reloaded(monkeypatch, source):
    fixtures, provider, _ = source
    _wire(monkeypatch, source)
    first, second = fixtures
    first[2].result["as_of_date"] = "2026-07-01"
    second[1].claim_version = 2
    db = AssessmentSession()
    result = router._run_batch(PersistedBatchRequest(candidates=list(map(_select, fixtures))), provider, db)
    assert not result.proposed_batches
    assert {item.reason.split()[0] for item in result.unresolved_claims} == {"A05", "A06"}
    assert BatchAssessmentRepository().get_assessment(str(provider.organization_id), result.assessment_id, db=db) == result

    claim, _, deadline, line = first
    with pytest.raises(persisted_candidates.CandidateUnresolved, match="A05 is missing"):
        persisted_candidates.resolve_candidate(EvidenceSession(claim, None, deadline, line), claim, _select(first), source[2])


def test_cross_tenant_candidate_and_assessment_reads_are_denied(monkeypatch, source):
    fixtures, provider, _ = source
    _wire(monkeypatch, source)
    outsider = ProviderContext(uuid4(), uuid4())
    db = AssessmentSession()
    request = PersistedBatchRequest(candidates=list(map(_select, fixtures)))
    with pytest.raises(HTTPException) as denied:
        router._run_batch(request, outsider, db)
    assert denied.value.status_code == 404 and not db.records
    result = router._run_batch(request, provider, db)
    assert BatchAssessmentRepository().get_assessment(str(outsider.organization_id), result.assessment_id, db=db) is None


def test_scope_mismatch_and_stale_review_are_rejected(monkeypatch, source):
    fixtures, provider, as_of = source
    _wire(monkeypatch, source)
    db = AssessmentSession()
    result = router._run_batch(PersistedBatchRequest(candidates=list(map(_select, fixtures))), provider, db)
    claim, eligibility, deadline, line = fixtures[0]
    invalid = _select(fixtures[0]).model_copy(update={"a05_determination_id": uuid4()})
    with pytest.raises(persisted_candidates.CandidateUnresolved, match="A05 selection"):
        persisted_candidates.resolve_candidate(EvidenceSession(claim, eligibility, deadline, line), claim, invalid, as_of)
    deadline.inputs["dispute_id"] = str(uuid4())
    with pytest.raises(HTTPException, match="current dispute scope"):
        router.review_assessment(UUID(result.assessment_id), BatchReviewRequest(
            reviewer_decision=HumanReviewStatus.APPROVED,
        ), provider, db)
    assert db.records[0].human_review_status == "PENDING"
    inactive = EvidenceSession(claim, eligibility, deadline, line)
    inactive.answers = iter([None, eligibility, deadline, False])
    inactive.get = lambda model, identifier: SimpleNamespace(
        provider_organization_id=provider.organization_id, linked_dispute_id=UUID(deadline.inputs["dispute_id"]),
    )
    with pytest.raises(persisted_candidates.CandidateUnresolved, match="no longer an active party"):
        persisted_candidates.resolve_candidate(inactive, claim, _select(fixtures[0]), as_of)


def test_route_rejects_caller_supplied_tenant_and_candidate_facts(monkeypatch, source):
    _, provider, _ = source
    monkeypatch.setitem(app.dependency_overrides, get_current_principal,
                        lambda: SimpleNamespace(permissions={"claim:view", "claim:import"}))
    monkeypatch.setitem(app.dependency_overrides, get_provider_context, lambda: provider)
    monkeypatch.setitem(app.dependency_overrides, get_db, AssessmentSession)
    with TestClient(app) as client:
        response = client.post("/api/v1/provider-preidr/batching/assess", json={
            "tenant_id": str(uuid4()), "claims": [{"claim_id": str(uuid4()), "is_idr_eligible": True}],
        })
    assert response.status_code == 422
