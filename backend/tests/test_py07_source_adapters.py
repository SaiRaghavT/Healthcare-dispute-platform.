"""Read-only adapter and compatibility tests using synthetic isolated sources."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.agents.py07_eligibility_pathway.adapters import (
    adapt_observations, adapt_py05, adapt_py08, adapt_py11, read_dispute_snapshot,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineAssessmentRequest
from app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentRequest
from app.modules.payer_preidr.qpa_schemas import QPAValidationOutput
from app.modules.payer_preidr.graph import orchestrator


# A hexadecimal letter avoids SQLite numeric affinity for PostgreSQL UUID columns.
DISPUTE = "a0000000-0000-0000-0000-000000000301"


def scope(line=None):
    return PreparationScope(dispute_id=DISPUTE, claim_number="000123", line_item_id=line)


def observation(path="service.service_date", value="2026-01-02", **changes):
    return {
        "scope": scope().model_dump(), "fact_path": path, "raw_value": value,
        "provenance": {"source_system": "synthetic", "source_reference": "record-001",
                       "evidence": [{"evidence_id": "supplied-evidence"}]}, **changes,
    }


def qpa(**changes):
    return QPAValidationOutput(
        status="pass", claim_number="000123", validated_qpa=Decimal("100.00000000000001"),
        evidence_refs=["qpa-reference"], **changes,
    )


def events():
    return DeadlineAssessmentRequest(dispute_id=DISPUTE, events=[{
        "event_type": "open_negotiation_notice_sent_date", "event_date": "2026-01-02",
        "availability": "available", "source_reference": "notice-001",
        "observed_at": "2026-01-03T00:00:00+00:00", "evidence_references": ["notice-evidence"],
    }])


def lines():
    return BatchAssessmentRequest(dispute_id=DISPUTE, line_items=[{
        "line_item_id": "line-001", "claim_reference": {"value": "000123", "availability": "available"},
        "service_code": {"value": "00100", "availability": "available", "evidence_references": ["line-evidence"]},
        "service_date": {"value": "2026-01-02", "availability": "available"},
        "provider_id": {"value": "000099", "availability": "available"},
        "source_references": ["claim-document"], "provenance": {"synthetic_record": "line-001"},
    }])


@pytest.fixture
def isolated_db():
    # No configured database is connected. Only this in-memory engine is used.
    from app.modules.payer_preidr.models import Dispute
    engine = create_engine("sqlite+pysqlite:///:memory:", execution_options={
        "schema_translate_map": {"pre_idr_payer": None},
    })
    Dispute.__table__.create(engine)
    with Session(engine) as session:
        session.add(Dispute(
            id=UUID(DISPUTE), reference="SYNTH-001", claim_number="000123", provider="Synthetic Provider",
            payer="Synthetic Payer", service_date=date(2026, 1, 2), billed_amount=200,
            paid_amount=50, disputed_amount=150, qpa=100, source_system="synthetic-db",
        ))
        session.commit()
        statements = []
        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)
        event.listen(engine, "before_cursor_execute", capture)
        yield session, statements
    engine.dispose()


def test_database_snapshot_is_read_only_and_does_not_infer_events_or_participation(isolated_db):
    session, statements = isolated_db
    session.commit = MagicMock(side_effect=AssertionError("adapter must not commit"))
    session.rollback = MagicMock(side_effect=AssertionError("adapter must not rollback"))
    result = read_dispute_snapshot(session, scope())
    assert result.status == "available"
    paths = {item.fact_path for item in result.observations}
    assert paths == {"other.dispute_id", "other.claim_number", "service.service_date", "provider.name", "payer.name"}
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    prepared = prepare_eligibility_request(scope(), sources=[result])
    assert prepared.report.completeness.status == "complete"
    assert not prepared.request.context.negotiation
    assert not prepared.request.context.plan
    assert "participating" not in prepared.request.context.provider
    assert "currency" not in prepared.request.context.negotiation
    assert run_py07(prepared.request).assessment_status == "UNKNOWN"
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_database_adapter_does_not_flush_pending_writes(isolated_db):
    session, statements = isolated_db
    from app.modules.payer_preidr.models import Dispute
    session.add(Dispute(reference="DO-NOT-FLUSH"))  # Intentionally incomplete pending object.
    result = read_dispute_snapshot(session, scope())
    assert result.status == "available"
    assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    assert session.new


def test_database_header_date_not_projected_as_line_date(isolated_db):
    result = read_dispute_snapshot(isolated_db[0], scope("line-001"))
    assert result.status == "available"
    assert not any(o.fact_path == "service.service_date" for o in result.observations)


def test_database_missing_record_and_identity_mismatch(isolated_db):
    absent = scope().model_copy(update={"dispute_id": "00000000-0000-0000-0000-000000000999"})
    assert read_dispute_snapshot(isolated_db[0], absent).status == "not_found"
    wrong_claim = scope().model_copy(update={"claim_number": "OTHER"})
    assert read_dispute_snapshot(isolated_db[0], wrong_claim).status == "identity_mismatch"


def test_database_invalid_uuid_does_not_query():
    session = MagicMock()
    result = read_dispute_snapshot(session, scope().model_copy(update={"dispute_id": "not-a-uuid"}))
    assert result.status == "malformed"
    session.execute.assert_not_called()


@pytest.mark.parametrize("error,status", [
    (OperationalError("SECRET SQL", {}, RuntimeError("PRIVATE HOST")), "unavailable"),
    (PermissionError("PRIVATE AUTH"), "access_denied"),
])
def test_database_failures_are_sanitized_and_block_preparation(error, status):
    session = MagicMock()
    session.no_autoflush = nullcontext()
    session.execute.side_effect = error
    result = read_dispute_snapshot(session, scope())
    assert result.status == status
    assert "PRIVATE" not in result.model_dump_json()
    assert "SECRET" not in result.model_dump_json()
    prepared = prepare_eligibility_request(scope(), sources=[result])
    assert prepared.request is None
    assert prepared.report.human_review_required
    assert not prepared.report.ready_for_assessment
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_postgres_access_denied_code_is_distinguished():
    class Denied(Exception):
        sqlstate = "42501"
    session = MagicMock()
    session.no_autoflush = nullcontext()
    session.execute.side_effect = DBAPIError("PRIVATE QUERY", {}, Denied("PRIVATE"))
    result = read_dispute_snapshot(session, scope())
    assert result.status == "access_denied"
    assert "PRIVATE" not in result.model_dump_json()


def test_malformed_database_response_is_explicit():
    session = MagicMock()
    session.no_autoflush = nullcontext()
    session.execute.return_value.mappings.return_value.one_or_none.return_value = {"unexpected": "PRIVATE"}
    result = read_dispute_snapshot(session, scope())
    assert result.status == "malformed"
    assert "PRIVATE" not in result.model_dump_json()


def test_caller_adapter_validates_type_scope_and_evidence_without_mutating():
    raw = observation()
    original = deepcopy(raw)
    result = adapt_observations(scope(), [raw])
    assert result.status == "available"
    assert result.observations[0].provenance.evidence[0].verification_status == "unverified"
    assert raw == original
    raw["scope"]["dispute_id"] = "OTHER"
    assert adapt_observations(scope(), [raw]).status == "scope_mismatch"
    raw = observation(provenance={"source_system": "s", "source_reference": "r", "evidence": [{"evidence_id": ""}]})
    assert adapt_observations(scope(), [raw]).status == "malformed"


def test_qpa_adapter_preserves_precision_and_context_without_eligibility_inference():
    output = qpa()
    snapshot = output.model_dump(mode="python")
    source = adapt_py05(scope(), output, source_dispute_id=DISPUTE)
    prepared = prepare_eligibility_request(scope(), sources=[source])
    assert source.status == "available" and not source.observations
    assert prepared.request.qpa_validation_context["validated_qpa"] == Decimal("100.00000000000001")
    assert prepared.request.evidence_references == ["qpa-reference"]
    assert run_py07(prepared.request).assessment_status == "UNKNOWN"
    assert output.model_dump(mode="python") == snapshot


@pytest.mark.parametrize("case,status", [("dispute", "identity_mismatch"), ("claim", "identity_mismatch"),
                                        ("line", "scope_mismatch"), ("malformed", "malformed")])
def test_qpa_adapter_rejects_unverified_associations(case, status):
    result = qpa().model_dump(mode="python")
    if case == "claim":
        result["claim_number"] = "OTHER"
    if case == "malformed":
        result["validated_qpa"] = -1
    source = adapt_py05(scope("line-001") if case == "line" else scope(), result,
                        source_dispute_id="OTHER" if case == "dispute" else DISPUTE)
    assert source.status == status
    assert source.qpa_context is None


def test_different_qpa_contexts_are_not_silently_selected():
    first = adapt_py05(scope(), qpa(), source_dispute_id=DISPUTE)
    other = qpa().model_copy(update={"validated_qpa": Decimal("101")})
    second = adapt_py05(scope(), other, source_dispute_id=DISPUTE)
    result = prepare_eligibility_request(scope(), sources=[first, second])
    assert result.request is None
    assert any(e.code == "qpa_context_conflict" for e in result.report.errors)


def test_event_adapter_maps_exact_events_and_preserves_input():
    request = events()
    snapshot = request.model_dump(mode="python")
    source = adapt_py08(scope(), request, source_claim_number="000123")
    assert source.status == "available"
    prepared = prepare_eligibility_request(scope(), sources=[source])
    fact = prepared.request.context.negotiation["open_negotiation_notice_sent_date"]
    assert fact.value == date(2026, 1, 2)
    assert fact.observed_at == datetime(2026, 1, 3, tzinfo=timezone.utc)
    assert fact.evidence_refs == ["notice-evidence"]
    assert "open_negotiation_start_date" not in prepared.request.context.negotiation
    assert request.model_dump(mode="python") == snapshot


def test_timestamp_only_event_does_not_fabricate_a_calendar_date():
    request = events().model_dump(mode="python")
    request["events"][0]["event_date"] = None
    request["events"][0]["event_timestamp"] = "2026-01-02T10:00:00+05:30"
    source = adapt_py08(scope(), request, source_claim_number="000123")
    prepared = prepare_eligibility_request(scope(), sources=[source])
    assert "open_negotiation_notice_sent_date" not in prepared.request.context.negotiation
    assert prepared.request.context.negotiation["open_negotiation_notice_sent_timestamp"].value.utcoffset().total_seconds() == 19800


@pytest.mark.parametrize("case,status", [
    ("dispute", "identity_mismatch"), ("claim", "identity_mismatch"), ("line", "scope_mismatch"),
    ("invalid", "malformed"), ("custom", "malformed"), ("contradictory_dates", "malformed"),
])
def test_event_inputs_require_semantically_valid_mapping(case, status):
    supplied = events().model_dump(mode="python")
    if case == "dispute": supplied["dispute_id"] = "OTHER"
    if case == "invalid": supplied["events"][0]["availability"] = "invalid"
    if case == "custom": supplied["events"][0]["event_type"] = "custom"
    if case == "contradictory_dates": supplied["events"][0]["event_timestamp"] = "2026-01-04T10:00:00+00:00"
    source = adapt_py08(scope("line-001") if case == "line" else scope(), supplied,
                        source_claim_number="OTHER" if case == "claim" else "000123")
    assert source.status == status


def test_line_adapter_preserves_lineage_scope_leading_zeros_and_input():
    supplied = lines()
    snapshot = supplied.model_dump(mode="python")
    source = adapt_py11(scope("line-001"), supplied)
    assert source.status == "available"
    prepared = prepare_eligibility_request(scope("line-001"), sources=[source])
    assert prepared.request.context.service["service_code"].value == "00100"
    assert prepared.request.context.provider["provider_id"].value == "000099"
    fact = next(f for f in prepared.report.facts if f.fact_path == "service.service_code")
    assert fact.observations[0].original.provenance.details["line_provenance"] == {"synthetic_record": "line-001"}
    assert "line-evidence" in prepared.request.evidence_references
    assert "claim-document" in prepared.request.evidence_references
    assert supplied.model_dump(mode="python") == snapshot


@pytest.mark.parametrize("case,status", [
    ("no_line", "scope_mismatch"), ("missing_line", "scope_mismatch"), ("duplicates", "scope_mismatch"),
    ("dispute", "identity_mismatch"), ("claim", "identity_mismatch"), ("missing_claim", "identity_mismatch"),
    ("bad_code", "malformed"),
])
def test_line_adapter_never_collapses_different_claims_or_lines(case, status):
    supplied = lines().model_dump(mode="python")
    if case == "duplicates": supplied["line_items"].append(deepcopy(supplied["line_items"][0]))
    if case == "dispute": supplied["dispute_id"] = "OTHER"
    if case == "claim": supplied["line_items"][0]["claim_reference"]["value"] = "OTHER"
    if case == "missing_claim": supplied["line_items"][0]["claim_reference"] = {"availability": "missing"}
    if case == "bad_code": supplied["line_items"][0]["service_code"]["value"] = 100
    selected = scope(None if case == "no_line" else "line-missing" if case == "missing_line" else "line-001")
    assert adapt_py11(selected, supplied).status == status


def test_conflicting_source_results_do_not_choose_a_preferred_source():
    one = adapt_observations(scope(), [observation()])
    two = adapt_observations(scope(), [observation(value="2026-01-03")])
    result = prepare_eligibility_request(scope(), sources=[one, two])
    assert result.report.completeness.status == "conflict"
    assert result.request.context.service["service_date"].value is None
    assert run_py07(result.request).assessment_status == "CONFLICT"


def test_source_result_scope_is_revalidated_before_merge():
    source = adapt_observations(scope(), [observation()])
    source.scope = scope("wrong-line")
    result = prepare_eligibility_request(scope(), sources=[source])
    assert result.request is None
    assert any(e.code == "source_scope_mismatch" for e in result.report.errors)


def test_prepared_request_runs_in_existing_orchestrator_and_reaches_consumers(monkeypatch):
    prepared = prepare_eligibility_request(scope(), observations=[observation()])
    base = {"dispute_id": DISPUTE, "correlation_id": "synthetic-orchestration"}
    payload = {
        **base, "py05_input": {"claim": {"claim_number": "000123"}},
        "py07_input": prepared.request, "py08_input": {**base, "events": []},
        "py11_input": {**base, "line_items": [{"line_item_id": "line-001"}]},
        "py12_input": {**base, "financials": {"currency": "USD"}},
        "py13_context": {**base, "claim_number": "000123"},
        "py15_context": {**base, "claim_number": "000123"}, "py16_context": base,
    }
    received = {}
    for name, field in (("py13", "py07_eligibility_context"), ("py15", "py07_eligibility_context"),
                        ("py16", "py07_eligibility_result")):
        actual = getattr(orchestrator, f"run_{name}")
        def spy(value, config=None, *, name=name, field=field, actual=actual):
            received[name] = getattr(value, field)
            return actual(value, config)
        monkeypatch.setattr(orchestrator, f"run_{name}", spy)
    result = orchestrator.run_payer_orchestrator(payload)
    assert result.py07_result.assessment_status == "UNKNOWN"
    assert not result.agent_errors
    for name in ("py13", "py15", "py16"):
        assert received[name] == result.py07_result
        assert getattr(result, f"{name}_result") is not None


def test_claim_header_service_observation_not_assumed_to_describe_selected_line():
    assert adapt_observations(scope("line-001"), [observation()]).status == "scope_mismatch"
    assert prepare_eligibility_request(scope("line-001"), observations=[observation()]).request is None


def test_source_references_are_validated_before_merge():
    result = prepare_eligibility_request(scope(), sources=[{
        "source": "synthetic", "scope": scope(), "evidence_references": [""],
    }])
    assert result.request is None
    assert result.report.errors[0].code == "malformed_source"
    output = qpa().model_copy(update={"evidence_refs": [""]})
    assert adapt_py05(scope(), output, source_dispute_id=DISPUTE).status == "malformed"


def test_conflicting_event_inputs_are_not_silently_resolved():
    supplied = events().model_dump(mode="python")
    second = deepcopy(supplied["events"][0])
    second["event_date"] = "2026-01-05"
    supplied["events"].append(second)
    source = adapt_py08(scope(), supplied, source_claim_number="000123")
    result = prepare_eligibility_request(scope(), sources=[source])
    assert source.status == "available"
    assert result.request.context.negotiation["open_negotiation_notice_sent_date"].availability == "conflict"
    assert result.report.human_review_required


def test_selected_line_excludes_other_line_facts():
    supplied = lines().model_dump(mode="python")
    second = deepcopy(supplied["line_items"][0])
    second["line_item_id"] = "line-002"
    second["service_code"]["value"] = "99999"
    supplied["line_items"].append(second)
    source = adapt_py11(scope("line-001"), supplied)
    assert source.status == "available"
    assert all(item.raw_value != "99999" for item in source.observations)
