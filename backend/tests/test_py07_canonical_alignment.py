"""Canonical ownership, scope heads, source semantics and existing protected API."""
from datetime import date
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from test_py07_secure_api import api_db, CASE, OTHER_CASE, PREFIX, counts, headers, execute, create_review, transition
from app.modules.payer_preidr.py07_canonical_models import CanonicalClaim, CanonicalLine, CanonicalDocument
from app.modules.payer_preidr.py07_canonical_repository import read_canonical_snapshot
from app.modules.payer_preidr.py07_persistence_models import PY07Assessment, PY07AssessmentHead, PY07AccessGrant
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope


def claim_id(case=CASE):
    return uuid5(NAMESPACE_URL, f"synthetic/claim/{case}")


def line_id(case=CASE):
    return uuid5(NAMESPACE_URL, f"synthetic/line/{case}")


def add_claim(engine, number="second", duplicate=False):
    identifier = uuid4()
    with Session(engine) as session:
        session.add(CanonicalClaim(dispute_claim_id=identifier, dispute_id=CASE,
                                  claim_number="000701" if duplicate else number, source_system="synthetic-second"))
        session.commit()
    return identifier


def add_line(engine, claim=None, service_date=date(2026, 8, 1)):
    identifier = uuid4()
    with Session(engine) as session:
        session.add(CanonicalLine(line_item_id=identifier, dispute_claim_id=claim or claim_id(),
                                  dispute_id=CASE, line_number=2, service_date=service_date, service_code="00100"))
        session.commit()
    return identifier


def test_canonical_fk_targets_never_reference_legacy_disputes():
    from app.modules.payer_preidr.py07_persistence_models import PY07Base
    refs = {fk.target_fullname for table in PY07Base.metadata.tables.values() for fk in table.foreign_keys}
    assert "public.dispute_case.dispute_id" in refs
    assert "pre_idr_payer.disputes.id" not in refs
    assert "public.dispute_claim.dispute_claim_id" in refs
    assert "public.dispute_line_item.line_item_id" in refs


def test_unique_claim_resolves_and_persists_explicit_canonical_identity(api_db):
    client, engine = api_db
    response = execute(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["dispute_claim_id"] == str(claim_id()) and body["line_item_id"] is None
    with Session(engine) as session:
        row = session.get(PY07Assessment, UUID(body["assessment_id"]))
        assert row.dispute_claim_id == claim_id() and row.scope_key == f"claim:{claim_id()}/line:-"
    assert body["eligibility"]["assessment_status"] == "UNKNOWN"


@pytest.mark.parametrize("duplicate", [False, True])
def test_multiple_claims_require_id_selection_even_with_equal_claim_numbers(api_db, duplicate):
    client, engine = api_db
    selected = add_claim(engine, duplicate=duplicate)
    response = execute(client)
    assert response.status_code == 409 and response.json()["error"]["code"] == "claim_scope_required"
    assert counts(engine) == (0, 0, 0, 0, 0, 0)
    selected_response = execute(client, body={"dispute_claim_id": str(selected)})
    assert selected_response.status_code == 201, selected_response.text
    assert selected_response.json()["dispute_claim_id"] == str(selected)


@pytest.mark.parametrize("body", [
    {"dispute_claim_id": str(claim_id(OTHER_CASE))},
    {"line_item_id": str(line_id(OTHER_CASE))},
    {"dispute_claim_id": str(uuid4())},
])
def test_other_dispute_or_missing_scope_is_rejected_without_writes(api_db, body):
    client, engine = api_db
    response = execute(client, body=body)
    assert response.status_code == 422
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_line_cannot_be_borrowed_from_another_claim_in_same_dispute(api_db):
    client, engine = api_db
    second = add_claim(engine)
    response = execute(client, body={"dispute_claim_id": str(second), "line_item_id": str(line_id())})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "line_scope_mismatch"
    assert counts(engine) == (0, 0, 0, 0, 0, 0)


def test_separate_line_heads_do_not_stale_each_other_but_same_scope_does(api_db):
    client, engine = api_db
    second = add_line(engine)
    first = execute(client, "line-a", {"line_item_id": str(line_id())}).json()
    review_a = create_review(client, first, key="review-a")
    other = execute(client, "line-b", {"line_item_id": str(second)}).json()
    review_b = create_review(client, other, key="review-b")
    assert transition(client, review_a, key="start-a").status_code == 200
    assert transition(client, review_b, key="start-b").status_code == 200
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PY07AssessmentHead)) == 2
    active_a = client.get(f"{PREFIX}/reviews/{review_a['review_id']}", headers=headers()).json()
    assert execute(client, "line-a-new", {"line_item_id": str(line_id())}).status_code == 201
    assert transition(client, active_a, "REQUEST_INFORMATION", key="stale-a").status_code == 409
    active_b = client.get(f"{PREFIX}/reviews/{review_b['review_id']}", headers=headers()).json()
    assert transition(client, active_b, "REQUEST_INFORMATION", key="current-b").status_code == 200


def test_claim_scope_is_independent_from_line_scope(api_db):
    client, _ = api_db
    claim = execute(client, "claim").json()
    review = create_review(client, claim)
    assert execute(client, "line", {"line_item_id": str(line_id())}).status_code == 201
    assert transition(client, review).status_code == 200


def test_scope_is_part_of_idempotency_and_retry_preserves_original_scope(api_db):
    client, engine = api_db
    first = execute(client, body={"line_item_id": str(line_id())})
    assert first.status_code == 201
    assert execute(client, body={"line_item_id": str(line_id())}).json() == first.json()
    assert execute(client, body={"dispute_claim_id": str(claim_id())}).status_code == 409
    assert counts(engine) == (1, 1, 0, 0, 1, 1)


def test_adapter_is_read_only_and_does_not_infer_payment_network_or_coverage(api_db):
    _, engine = api_db
    statements = []
    def capture(_connection, _cursor, statement, _params, _context, _many):
        statements.append(statement)
    with Session(engine) as session:
        session.commit = MagicMock(side_effect=AssertionError("no adapter commit"))
        session.rollback = MagicMock(side_effect=AssertionError("no adapter rollback"))
        event.listen(engine, "before_cursor_execute", capture)
        try:
            scope = PreparationScope(dispute_id=str(CASE), claim_number="000701", line_item_id=str(line_id()))
            result = read_canonical_snapshot(session, scope, claim_id=claim_id())
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert result.status == "available"
        assert all(s.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in s for s in statements)
        paths = {o.fact_path for o in result.observations}
        assert not paths.intersection({"provider.participating", "negotiation.initial_payment_amount", "plan.funding_type"})
        assert all(o.provenance.source_reference.startswith("public.") for o in result.observations)
        assert all(o.provenance.details["dispute_claim_id"] == str(claim_id()) for o in result.observations)
        session.commit.assert_not_called()
        session.rollback.assert_not_called()


def test_multiple_lines_do_not_produce_a_guessed_claim_service_date(api_db):
    client, engine = api_db
    add_line(engine)
    response = execute(client)
    assert response.status_code == 201, response.text
    assert response.json()["eligibility"]["assessment_status"] == "UNKNOWN"
    facts = {f["fact_path"]: f for f in response.json()["preparation"]["facts"]}
    assert "service.service_date" not in facts
    assert response.json()["preparation"]["completeness"]["status"] == "incomplete"


@pytest.mark.parametrize("visibility,case,status", [("SHARED", CASE, 201),
    ("ORGANIZATION_PRIVATE", CASE, 403), ("SHARED", OTHER_CASE, 403)])
def test_known_documents_obey_dispute_and_private_visibility(api_db, visibility, case, status):
    client, engine = api_db
    identifier = uuid4()
    with Session(engine) as session:
        from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute
        dispute = session.get(CanonicalDispute, case)
        session.add(CanonicalDocument(document_id=identifier, dispute_id=case,
                                      organization_id=dispute.organization_id, visibility=visibility))
        session.commit()
    response = execute(client, body={"observations": [{"fact_path": "service.emergency", "raw_value": True,
        "evidence": [{"evidence_id": "asserted", "document": {"document_id": str(identifier)}}]}]})
    assert response.status_code == status, response.text
    if status == 403:
        assert counts(engine) == (0, 0, 0, 0, 0, 0)
        assert str(identifier) not in response.text


def test_missing_known_document_id_fails_closed(api_db):
    client, engine = api_db
    response = execute(client, body={"observations": [{"fact_path": "service.emergency", "raw_value": True,
        "evidence": [{"evidence_id": "missing", "document": {"document_id": str(uuid4())}}]}]})
    assert response.status_code == 403 and counts(engine) == (0, 0, 0, 0, 0, 0)


def test_scope_selection_does_not_grant_authorization(api_db):
    client, engine = api_db
    response = execute(client, actor="unknown", body={"dispute_claim_id": str(claim_id())})
    assert response.status_code == 403 and counts(engine) == (0, 0, 0, 0, 0, 0)


def test_revoked_document_visibility_blocks_snapshot_reads_and_idempotent_replay(api_db):
    client, engine = api_db
    identifier = uuid4()
    with Session(engine) as session:
        from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute
        dispute = session.get(CanonicalDispute, CASE)
        session.add(CanonicalDocument(document_id=identifier, dispute_id=CASE,
                                      organization_id=dispute.organization_id, visibility="SHARED"))
        session.commit()
    body = {"observations": [{"fact_path": "service.emergency", "raw_value": True,
        "evidence": [{"evidence_id": "asserted", "document": {"document_id": str(identifier)}}]}]}
    assessment = execute(client, body=body).json()
    review = create_review(client, assessment)
    with Session(engine) as session:
        session.get(CanonicalDocument, identifier).visibility = "ORGANIZATION_PRIVATE"
        session.commit()
    before = counts(engine)
    assert client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}", headers=headers()).status_code == 403
    assert client.get(f"{PREFIX}/reviews/{review['review_id']}", headers=headers()).status_code == 403
    assert execute(client, body=body).status_code == 403
    assert transition(client, review).status_code == 403
    assert counts(engine) == before
