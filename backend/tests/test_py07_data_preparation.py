"""Synthetic, deterministic data preparation tests; no regulatory rules."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_normalizer import normalize_observations
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_reconciler import reconcile_observations
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import (
    CompletenessProfile, EvidenceLink, FactObservation, FactProvenance, NormalizedObservation, PreparationScope,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentRequest


def scope(**changes):
    return PreparationScope(dispute_id="SYNTH-3B", claim_number="000123", **changes)


def observation(path="service.service_date", value="2026-01-02", **changes):
    return {
        "scope": scope().model_dump(), "fact_path": path, "raw_value": value,
        "provenance": {"source_system": "synthetic", "source_reference": "record-001",
                       "observed_at": "2026-01-03T10:00:00+00:00",
                       "evidence": [{"evidence_id": "evidence-001"}]},
        **changes,
    }


@pytest.mark.parametrize("path,raw,expected", [
    ("other.claim_number", " 000123 ", "000123"),
    ("service.service_code", " 00100 ", "00100"),
    ("provider.participating", False, False),
    ("service.facility_participating", True, True),
    ("service.service_date", "2026-01-02", date(2026, 1, 2)),
    ("service.service_date", date(2026, 1, 2), date(2026, 1, 2)),
    ("negotiation.initial_payment_amount", "100.00000000000000000000001", Decimal("100.00000000000000000000001")),
    ("negotiation.initial_payment_amount", 0, Decimal(0)),
    ("negotiation.initial_payment_amount", Decimal("12.30"), Decimal("12.30")),
    ("negotiation.currency", " usd ", "USD"),
    ("jurisdiction.state", " ny ", "NY"),
    ("negotiation.initial_payment_timestamp", "2026-01-02T10:00:00+00:00", datetime(2026, 1, 2, 10, tzinfo=timezone.utc)),
    ("provider.npi", "0012345678", "0012345678"),
])
def test_supported_normalization_preserves_raw_and_types(path, raw, expected):
    supplied = observation(path, raw)
    original = deepcopy(supplied)
    result = normalize_observations([supplied])
    assert not result.errors
    item = result.observations[0]
    assert type(item.value) is type(expected)
    assert item.value == expected
    assert item.original.raw_value == raw
    assert item.normalization_version == "py07-facts-v1"
    assert supplied == original


@pytest.mark.parametrize("path,value", [
    ("other.claim_number", 123), ("other.claim_number", True), ("other.claim_number", " "),
    ("provider.participating", "false"), ("provider.participating", 0),
    ("service.service_date", "01/02/2026"), ("service.service_date", "2026-02-30"),
    ("service.service_date", datetime(2026, 1, 2)), ("service.service_date", 20260102),
    ("negotiation.initial_payment_timestamp", "2026-01-02T10:00:00"),
    ("negotiation.initial_payment_timestamp", date(2026, 1, 2)),
    ("negotiation.initial_payment_amount", 1.1), ("negotiation.initial_payment_amount", True),
    ("negotiation.initial_payment_amount", "1,000.50"),
    ("negotiation.initial_payment_amount", Decimal("NaN")),
    ("negotiation.initial_payment_amount", Decimal("Infinity")),
    ("negotiation.initial_payment_amount", -1),
    ("negotiation.currency", "$"), ("jurisdiction.state", "New York"),
    ("provider.npi", "123"), ("unsupported.fact", "a"),
])
def test_malformed_values_are_structured_errors(path, value):
    result = normalize_observations([observation(path, value)])
    assert not result.observations
    assert result.errors[0].code == "invalid_observation"
    assert "Observation schema" in result.errors[0].message


@pytest.mark.parametrize("provenance", [
    {"source_system": "", "source_reference": "x"},
    {"source_system": "synthetic", "source_reference": ""},
    {"source_system": "synthetic", "source_reference": "x", "observed_at": "2026-01-01T10:00:00"},
    {"source_system": "synthetic", "source_reference": "x", "evidence": ["bad-reference"]},
    {"source_system": "synthetic", "source_reference": "x", "evidence": [{"evidence_id": ""}]},
    {"source_system": "synthetic", "source_reference": "x", "evidence": [{"evidence_id": "e", "verification_status": "verified"}]},
    {"source_system": "synthetic", "source_reference": "x", "evidence": [{"evidence_id": "e", "location": {"page_number": 1}}]},
])
def test_invalid_provenance_and_references_are_not_accepted(provenance):
    result = normalize_observations([observation(provenance=provenance)])
    assert result.errors


def test_document_lineage_and_offsets_survive_to_report():
    raw = observation()
    raw["provenance"]["evidence"] = [{
        "evidence_id": "doc-value", "document": {"document_id": "synthetic-doc"},
        "location": {"page_number": 2, "start_offset": 10, "end_offset": 20},
    }]
    result = prepare_eligibility_request(scope(), observations=[raw])
    link = result.report.facts[0].observations[0].original.provenance.evidence[0]
    assert link.document.document_id == "synthetic-doc"
    assert link.location.page_number == 2
    assert link.location.start_offset == 10
    assert link.verification_status == "unverified"
    assert "doc-value" in result.request.evidence_references


def test_equivalent_values_retain_all_sources_and_raw_spellings():
    first = observation("negotiation.initial_payment_amount", "10.00")
    second = observation("negotiation.initial_payment_amount", Decimal("10"))
    second["provenance"]["source_reference"] = "record-002"
    second["provenance"]["evidence"] = [{"evidence_id": "evidence-002"}]
    normalized = normalize_observations([first, second])
    snapshot = deepcopy(normalized)
    facts = reconcile_observations(normalized.observations)
    assert facts[0].availability == "available"
    assert facts[0].value == Decimal("10")
    assert len(facts[0].observations) == 2
    assert facts[0].evidence_references == ["evidence-001", "evidence-002"]
    assert normalized == snapshot


def test_conflicts_keep_competing_values_and_require_review():
    result = prepare_eligibility_request(scope(), observations=[
        observation(), observation(value="2026-01-04"),
    ])
    fact = next(f for f in result.report.facts if f.fact_path == "service.service_date")
    assert fact.availability == "conflict" and fact.value is None
    assert fact.competing_values == [date(2026, 1, 2), date(2026, 1, 4)]
    assert result.request.context.service["service_date"].availability == "conflict"
    assert result.request.context.conflicts[0].values == fact.competing_values
    assert result.report.human_review_required
    assert result.report.completeness.status == "conflict"
    assert run_py07(result.request).assessment_status == "CONFLICT"


@pytest.mark.parametrize("availability", ["missing", "conflict"])
def test_explicit_non_available_states_never_fabricate_values(availability):
    item = observation(value=None, availability=availability)
    result = prepare_eligibility_request(scope(), observations=[item])
    assert result.request.context.service["service_date"].availability == availability
    assert result.request.context.service["service_date"].value is None
    assert result.report.human_review_required


def test_explicit_competing_raw_values_are_preserved():
    item = observation(value=None, availability="conflict",
                       competing_raw_values=["2026-01-02", "2026-01-03"])
    result = prepare_eligibility_request(scope(), observations=[item])
    assert result.request.context.conflicts[0].values == [date(2026, 1, 2), date(2026, 1, 3)]
    assert result.report.facts[0].observations[0].original.competing_raw_values == item["competing_raw_values"]


def test_false_is_available_and_missing_does_not_override_an_observation():
    result = prepare_eligibility_request(scope(), observations=[
        observation("provider.participating", False),
        observation("provider.participating", None, availability="missing"),
    ], profile={"required_facts": ["provider.participating"]})
    assert result.request.context.provider["participating"].value is False
    assert result.report.completeness.status == "complete"


@pytest.mark.parametrize("trigger,expected", [(True, "incomplete"), (False, "complete"), (None, "incomplete")])
def test_conditional_requirements_do_not_guess_applicability(trigger, expected):
    profile = CompletenessProfile(
        profile_id="synthetic-data", version="test-v1", required_facts=[],
        conditional=[{"trigger_fact": "provider.participating", "equals": True,
                      "required_facts": ["provider.provider_id"]}],
    )
    observations = [] if trigger is None else [observation("provider.participating", trigger)]
    result = prepare_eligibility_request(scope(), observations=observations, profile=profile)
    assert result.report.completeness.status == expected
    assert result.report.completeness.profile_version == "test-v1"
    assert result.report.human_review_required == (expected != "complete")


def test_default_intake_profile_and_optional_data_are_not_legal_rules():
    missing = prepare_eligibility_request(scope())
    assert missing.report.completeness.required_facts == [
        "other.dispute_id", "other.claim_number", "service.service_date",
    ]
    assert any(f.fact_path == "service.service_date" for f in missing.report.completeness.findings)
    complete = prepare_eligibility_request(scope(), observations=[observation()], profile={
        "optional_facts": ["plan.funding_type"],
    })
    assert complete.report.completeness.status == "complete"
    assert complete.report.completeness.optional_missing == ["plan.funding_type"]
    assert complete.report.completeness.is_eligibility_determination is False
    assert complete.report.ready_for_assessment
    assessment = run_py07(complete.request)
    assert assessment.assessment_status == "UNKNOWN"
    assert assessment.human_review_required
    assert assessment.potential_federal_idr_eligibility is None


@pytest.mark.parametrize("change", [
    {"dispute_id": "OTHER"}, {"claim_number": "OTHER"}, {"line_item_id": "line-other"},
])
def test_mismatched_observation_scopes_block_request(change):
    item = observation()
    item["scope"].update(change)
    result = prepare_eligibility_request(scope(), observations=[item])
    assert result.request is None
    assert result.report.errors[0].code == "observation_scope_mismatch"
    assert result.report.human_review_required


def test_identity_values_cannot_override_scope():
    result = prepare_eligibility_request(scope(), observations=[observation("other.claim_number", "OTHER")])
    assert result.request is None


def test_invalid_observation_blocks_request_without_echoing_sensitive_value():
    result = prepare_eligibility_request(scope(), observations=[observation("service.service_date", "PRIVATE-INVALID")])
    assert result.request is None
    assert result.report.errors
    assert "PRIVATE-INVALID" not in str(result.report.errors)


def test_legacy_request_ids_custom_facts_and_conflicts_are_preserved_without_mutation():
    original = EligibilityAssessmentRequest(
        dispute_id=scope().dispute_id, correlation_id="keep-correlation",
        context={"other": {"custom_legacy": {"value": "preserved", "availability": "available"}},
                 "conflicts": [{"fact_path": "plan.funding_type", "values": ["a", "b"],
                                "explanation": "original conflict", "evidence_refs": ["a", "b"]}]},
        requested_ruleset_version="keep-version", evidence_references=["legacy-evidence"],
    )
    snapshot = original.model_dump(mode="python")
    result = prepare_eligibility_request(scope(), base_request=original)
    assert result.request.assessment_id == original.assessment_id
    assert result.request.correlation_id == "keep-correlation"
    assert result.request.requested_ruleset_version == "keep-version"
    assert result.request.context.other["custom_legacy"].value == "preserved"
    assert result.request.context.conflicts[0] == original.context.conflicts[0]
    assert result.report.completeness.status == "conflict"
    assert original.model_dump(mode="python") == snapshot


def test_legacy_known_fact_reconciles_instead_of_overwriting():
    original = EligibilityAssessmentRequest(dispute_id=scope().dispute_id, context={"service": {
        "service_date": {"availability": "available", "value": "2026-01-01", "source": "legacy"},
    }})
    result = prepare_eligibility_request(scope(), base_request=original, observations=[observation()])
    assert result.request.context.service["service_date"].availability == "conflict"
    assert len(result.report.facts[0].observations) == 2


def test_normalized_models_reject_wrong_fact_types():
    raw = FactObservation.model_validate(observation("provider.participating", False))
    with pytest.raises(ValidationError):
        NormalizedObservation(original=raw, value="false")


def test_report_decimal_serialization_preserves_precision():
    value = "100.00000000000000000000000000001"
    result = prepare_eligibility_request(scope(), observations=[observation("negotiation.initial_payment_amount", value)])
    assert value in result.model_dump_json()
    restored = type(result).model_validate_json(result.model_dump_json())
    assert restored.report.facts[0].value == Decimal(value)


def test_all_requested_fact_groups_use_supported_context_keys():
    values = {
        "service.service_identifier": "0001", "service.service_type": "caller-described-service",
        "service.service_code": "00100", "service.code_system": "synthetic-code-set",
        "provider.provider_id": "00009", "provider.participating": False,
        "service.facility_id": "00007", "service.facility_participating": False,
        "plan.coverage_type": "caller-described-coverage", "plan.funding_type": "caller-described-funding",
        "jurisdiction.state": "ny", "negotiation.initial_payment_amount": "12.30",
        "negotiation.currency": "usd", "payer.payer_id": "00008",
    }
    result = prepare_eligibility_request(scope(), observations=[observation(p, v) for p, v in values.items()])
    assert result.request is not None
    assert "facility_id" in result.request.context.service
    assert "facility" not in result.request.context.model_dump()
    assert set(result.request.context.model_dump()) == {
        "service", "negotiation", "provider", "payer", "plan", "jurisdiction", "other", "conflicts",
    }


def test_coverage_interval_validation_does_not_make_a_legal_decision():
    result = prepare_eligibility_request(scope(), observations=[
        observation("plan.coverage_start", "2026-02-01"), observation("plan.coverage_end", "2026-01-01"),
    ])
    assert result.request is None
    assert any(e.code == "invalid_date_interval" for e in result.report.errors)


def test_invalid_legacy_known_fact_returns_structured_error_not_an_exception():
    base = EligibilityAssessmentRequest(dispute_id=scope().dispute_id, context={"service": {
        "service_date": {"availability": "available", "value": "bad-date",
                         "observed_at": datetime(2026, 1, 1)},
    }})
    result = prepare_eligibility_request(scope(), base_request=base)
    assert result.request is None
    assert result.report.errors[0].code == "invalid_observation"


def test_invalid_legacy_identity_or_evidence_blocks_preparation():
    assert prepare_eligibility_request(scope(), base_request={"dispute_id": "OTHER"}).request is None
    result = prepare_eligibility_request(scope(), base_request={"dispute_id": scope().dispute_id, "evidence_references": [""]})
    assert result.request is None
    assert any(e.code == "invalid_evidence_reference" for e in result.report.errors)


def test_distinct_observation_dates_preserved_in_report_without_selecting_one():
    first, second = observation(), observation()
    second["provenance"]["observed_at"] = "2026-01-04T10:00:00+00:00"
    result = prepare_eligibility_request(scope(), observations=[first, second])
    fact = result.report.facts[0]
    assert fact.availability == "available"
    assert len({o.original.provenance.observed_at for o in fact.observations}) == 2
    assert result.request.context.service["service_date"].observed_at is None


def test_conditional_profile_invalid_operand_blocks_request():
    result = prepare_eligibility_request(scope(), observations=[observation("provider.participating", False)], profile={
        "required_facts": [], "conditional": [{"trigger_fact": "provider.participating", "equals": "false",
                                               "required_facts": ["provider.provider_id"]}],
    })
    assert result.request is None
    assert result.report.errors[0].code == "invalid_profile"


def test_profile_rejects_unsupported_context_paths():
    with pytest.raises(ValidationError):
        CompletenessProfile(required_facts=["facility.id"])


def test_nonempty_unavailable_source_errors_remain_distinct():
    result = prepare_eligibility_request(scope(), sources=[{
        "source": "synthetic", "scope": scope(), "status": "unavailable",
    }])
    assert result.request is None
    assert result.report.errors[0].code == "source_unavailable"


def test_small_decimal_exponent_roundtrips_without_float_conversion():
    value = Decimal("0.00000000000000000000000000001")
    result = prepare_eligibility_request(scope(), observations=[observation("negotiation.initial_payment_amount", value)])
    restored = type(result).model_validate_json(result.model_dump_json())
    assert restored.report.facts[0].value == value


def test_conditional_profile_validation_does_not_mutate_profile():
    profile = CompletenessProfile(required_facts=[], conditional=[{
        "trigger_fact": "provider.participating", "equals": True, "required_facts": ["provider.npi"],
    }])
    snapshot = profile.model_dump(mode="python")
    prepare_eligibility_request(scope(), profile=profile)
    assert profile.model_dump(mode="python") == snapshot
