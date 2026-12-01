"""Synthetic regression checks for PDF/observation/configuration reconciliation."""

from decimal import Decimal

import pytest

from test_py05_langgraph_integration import COMPLETE, core_input, document_input, pdf_bytes
from test_py05_qpa_result_assembly import assessment, normalization
from test_py05_end_to_end import assert_downstream_status, synthetic_request

from app.modules.payer_preidr.agents.py05_qpa_validation import run_py05
from app.modules.payer_preidr.document_ingestion import (
    QPAResultAssembly, assemble_qpa_result, assess_qpa_evidence, validate_qpa_fields,
)
from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import OrchestratorResponse
from app.modules.payer_preidr.graph.py05 import build_py05_graph
from app.modules.payer_preidr.qpa_schemas import QPAValidationConfig, QPAValidationOutput


@pytest.mark.parametrize("text", [
    COMPLETE.replace("Currency: USD", "Currency: EUR"),
    COMPLETE.replace("Source: payer file", "Source: synthetic-other-source")
            .replace("Methodology: supplied method", "Methodology: synthetic-other-method")
            .replace("Methodology Version: v1", "Methodology Version: v2"),
], ids=["currency-mismatch", "source-methodology-version-mismatch"])
def test_reported_false_pass_regressions(text):
    state = build_py05_graph().invoke({
        "qpa_validation_input": core_input(),
        "qpa_validation_config": QPAValidationConfig(
            allowed_sources={"payer file"}, allowed_methodologies={"supplied method"}, allowed_versions={"v1"},
        ),
        "qpa_document_input": document_input(text),
    })
    output = state["qpa_validation_result"]

    assert (output["status"], output["validated_qpa"], output["human_review_required"]) == ("conflict", None, True)
    assert state["qpa_document_result"].assembly.status == "conflict"
    assert state["qpa_document_result"].review_package.status == "PENDING"
    assert state["qpa_document_result"].review_package.history == ()


METADATA_CHANGES = [
    ("currency", "Currency: USD", "Currency: EUR"),
    ("source", "Source: payer file", "Source: synthetic-other-source"),
    ("methodology", "Methodology: supplied method", "Methodology: synthetic-other-method"),
    ("methodology_version", "Methodology Version: v1", "Methodology Version: v2"),
]


def configured(**updates):
    values = dict(allowed_sources={"payer file"}, allowed_methodologies={"supplied method"}, allowed_versions={"v1"})
    values.update(updates)
    return QPAValidationConfig(**values)


def assemble(text=COMPLETE, *, payload=None, config=None, evidence=None, core=None):
    payload = payload or core_input()
    config = config or QPAValidationConfig()
    evidence = evidence or assessment(text)
    return assemble_qpa_result(evidence, qpa_input=payload, qpa_config=config,
                               qpa_validation=core if core is not None else run_py05(payload, config))


def test_matching_metadata_preserves_prior_assembly_and_creates_no_new_findings():
    evidence = assessment()
    core = run_py05(core_input(), configured())
    old_result = assemble_qpa_result(evidence, qpa_validation=core)
    reconciled = assemble(evidence=evidence, config=configured(), core=core)

    assert reconciled == old_result
    assert reconciled.status == "pass"
    assert not reconciled.human_review_required
    assert reconciled.findings == []


@pytest.mark.parametrize("name,original,replacement", METADATA_CHANGES)
def test_individual_metadata_mismatches_are_explainable_conflicts(name, original, replacement):
    payload = core_input(evidence_refs=["synthetic-observation-ref"])
    evidence = assessment(COMPLETE.replace(original, replacement))
    before = evidence.model_dump(mode="python")
    result = assemble(payload=payload, evidence=evidence, config=configured())
    finding = next(item for item in result.findings if item.code == f"qpa_{name}_metadata_conflict"
                   and "observation[0]" in item.message)

    assert result.status == "conflict"
    assert result.human_review_required
    assert finding.status == "conflict"
    assert finding.evidence_refs == ["doc-0", "synthetic-observation-ref"]
    assert replacement.split(": ", 1)[1] in finding.message
    assert original.split(": ", 1)[1] in finding.message
    assert "document 'doc-0', page 1, offsets" in finding.message
    assert any(finding.code in reason for reason in result.review_reasons)
    assert result.evidence_assessment is evidence
    assert evidence.model_dump(mode="python") == before
    # The core snapshot is retained; only compatibility projections suppress it.
    assert result.qpa_validation.validated_qpa == Decimal("1250")


def test_simultaneous_conflicts_keep_every_value_and_original_validation_findings():
    text = COMPLETE
    for _, old, new in METADATA_CHANGES:
        text = text.replace(old, new)
    result = assemble(text, config=configured())

    assert result.status == "conflict"
    assert {item.code for item in result.findings if item.status == "conflict"} == {
        f"qpa_{name}_metadata_conflict" for name, _, _ in METADATA_CHANGES
    }
    assert len([item for item in result.findings if item.status == "fail"]) == 3
    assert all(item.outcome == "supported" for item in result.evidence_assessment.fields)
    assert QPAResultAssembly.model_validate_json(result.model_dump_json()) == result


def test_currency_case_and_surrounding_whitespace_follow_existing_format_conventions():
    text = COMPLETE.replace("Currency: USD", "Currency: usd").replace("Source: payer file", "Source: payer file  ")
    result = assemble(text, config=configured())

    assert result.status == "pass"
    currency = next(field for field in result.evidence_assessment.validation.fields if field.field_name == "currency")
    assert currency.candidates[0].raw_value == "usd"
    assert currency.candidates[0].normalized_value == "USD"
    source = next(field for field in result.evidence_assessment.validation.fields if field.field_name == "source")
    assert source.candidates[0].raw_value == "payer file  "


def test_identifiers_are_not_case_folded_or_version_aliased():
    result = assemble(COMPLETE.replace("Source: payer file", "Source: Payer File")
                      .replace("Methodology Version: v1", "Methodology Version: v1.0"))
    assert result.status == "conflict"
    assert {item.code for item in result.findings} >= {
        "qpa_source_metadata_conflict", "qpa_methodology_version_metadata_conflict",
    }


@pytest.mark.parametrize("name,original,replacement", METADATA_CHANGES[1:])
def test_allowlist_exclusion_without_observation_context_is_fail_not_invented_conflict(name, original, replacement):
    result = assemble_qpa_result(assessment(COMPLETE.replace(original, replacement)), qpa_config=configured())

    assert result.status == "fail"
    finding = next(item for item in result.findings if item.code == f"qpa_{name}_metadata_unsupported")
    assert finding.status == "fail"
    assert "configured allowed_" in finding.message
    assert not any(item.status == "conflict" for item in result.findings)


def test_allowlist_is_a_set_of_alternatives_and_does_not_infer_a_single_required_source():
    result = assemble_qpa_result(assessment(), qpa_config=configured(allowed_sources={"payer file", "other allowed source"}))
    assert result.status == "pass"
    assert result.findings == []


def test_contradictory_observation_is_not_resolved_merely_because_both_values_are_allowed():
    result = assemble(COMPLETE.replace("Source: payer file", "Source: other allowed source"),
                      config=configured(allowed_sources={"payer file", "other allowed source"}))
    assert result.status == "conflict"
    assert any(item.code == "qpa_source_metadata_conflict" for item in result.findings)
    assert not any(item.code == "qpa_source_metadata_unsupported" for item in result.findings)


def test_absent_optional_observation_metadata_is_not_a_contradiction():
    payload = core_input(currency=None, source=None, methodology=None, methodology_version=None)
    payload = payload.model_copy(update={"claim": payload.claim.model_copy(update={"currency": None})})
    config = QPAValidationConfig(require_currency=False, require_source=False, require_methodology=False, require_version=False)
    result = assemble(payload=payload, config=config)

    assert result.status == "pass"
    assert result.findings == []
    assert not result.human_review_required


def test_missing_optional_pdf_metadata_preserves_evidence_insufficiency_without_conflict():
    payload = core_input(source=None)
    result = assemble(COMPLETE.replace("Source: payer file\n", ""), payload=payload,
                      config=QPAValidationConfig(require_source=False))

    assert result.status == "unknown"
    assert not any(item.status == "conflict" for item in result.findings)
    assert not any(item.code == "qpa_source_metadata_incomplete" for item in result.findings)
    assert next(field for field in result.evidence_assessment.fields if field.field_name == "source").outcome == "insufficient_evidence"


@pytest.mark.parametrize("field_name", ["currency", "source", "methodology", "methodology_version"])
def test_missing_required_observation_metadata_is_unknown_not_conflict(field_name):
    payload = core_input(**{field_name: None})
    result = assemble(payload=payload, config=configured())

    assert result.status == "unknown"
    assert any(item.code == f"qpa_{field_name}_metadata_incomplete" and item.status == "unknown" for item in result.findings)
    assert not any(item.status == "conflict" for item in result.findings)


@pytest.mark.parametrize("raw", ["$", "USD/EUR", "US Dollars"])
def test_uninterpretable_pdf_currency_is_unknown_and_not_assumed_to_contradict_usd(raw):
    result = assemble(COMPLETE.replace("Currency: USD", f"Currency: {raw}"))

    assert result.status == "unknown"
    assert any(item.code == "qpa_currency_metadata_incomplete" for item in result.findings)
    assert not any(item.code == "qpa_currency_metadata_conflict" for item in result.findings)


def test_uninterpretable_observation_currency_is_unknown_not_a_guessed_mapping():
    payload = core_input(currency="$")
    payload = payload.model_copy(update={"claim": payload.claim.model_copy(update={"currency": None})})
    result = assemble(payload=payload)
    assert result.status == "unknown"
    assert any(item.code == "qpa_currency_metadata_incomplete" for item in result.findings)
    assert not any(item.code == "qpa_currency_metadata_conflict" for item in result.findings)


def test_incomplete_candidate_lineage_is_not_promoted_to_a_confirmed_cross_input_conflict():
    source = normalization(COMPLETE.replace("Currency: USD", "Currency: EUR"))
    fields = list(source.fields)
    position = next(index for index, field in enumerate(fields) if field.field_name == "currency")
    candidate = fields[position].candidates[0].model_copy(update={"source_document": None})
    fields[position] = fields[position].model_copy(update={"candidates": [candidate]})
    evidence = assess_qpa_evidence(validate_qpa_fields(source.model_copy(update={"fields": fields})))
    result = assemble(evidence=evidence)

    assert result.status == "fail"  # Original structural invalidity retains its precedence.
    assert any(item.code == "qpa_currency_metadata_incomplete" for item in result.findings)
    assert not any(item.code == "qpa_currency_metadata_conflict" for item in result.findings)
    assert result.evidence_assessment is evidence


def test_repeated_identical_pdf_metadata_remains_ambiguous_without_inventing_conflicts():
    evidence = assessment(COMPLETE, COMPLETE)
    result = assemble(evidence=evidence)
    assert result.status == "unknown"
    assert result.findings == []
    assert result.human_review_required


def test_partial_extraction_does_not_hide_a_confirmed_currency_contradiction():
    evidence = assessment(COMPLETE.replace("Currency: USD", "Currency: EUR"), processing_status="partial")
    result = assemble(evidence=evidence)
    assert result.status == "conflict"
    assert evidence.validation.processing_status == "partial"
    assert any(item.code == "qpa_currency_metadata_conflict" for item in result.findings)


@pytest.mark.parametrize("status", ["pass", "fail", "unknown", "conflict"])
def test_metadata_conflict_has_existing_precedence_over_other_core_statuses(status):
    core = QPAValidationOutput(status=status, claim_number=core_input().claim.claim_number,
                               validated_qpa=Decimal("1250") if status == "pass" else None)
    result = assemble(COMPLETE.replace("Currency: USD", "Currency: EUR"), core=core)
    assert result.status == "conflict"
    assert result.human_review_required
    assert result.qpa_validation.status == status


def test_processing_and_rule_versions_are_not_misinterpreted_as_methodology_versions():
    state = build_py05_graph().invoke({
        "qpa_validation_input": core_input(),
        "qpa_validation_config": configured(rule_version="processing-rule-version-unrelated-to-v1"),
        "qpa_document_input": document_input(),
    })
    detail = state["qpa_document_result"]
    assert detail.assembly.status == "pass"
    assert detail.assembly.findings == []
    assert detail.core_result.rule_version == "processing-rule-version-unrelated-to-v1"


@pytest.mark.parametrize("change", [*METADATA_CHANGES, ("all", "", "")])
def test_full_orchestrator_propagates_metadata_conflicts_to_review_and_existing_consumers(change):
    name, old, new = change
    request = synthetic_request()
    text = COMPLETE
    for _, original, replacement in METADATA_CHANGES if name == "all" else [change]:
        text = text.replace(original, replacement)
    request["py05_document_input"]["documents"][0]["pdf_bytes"] = pdf_bytes(text)
    request["py05_config"] = configured()
    result = run_payer_orchestrator(request)
    restored = OrchestratorResponse.model_validate_json(result.model_dump_json())

    assert restored == result
    assert_downstream_status(restored, "conflict")
    assert restored.py05_result.validated_qpa is None
    detail = restored.py05_document_result
    assert detail.core_result.status == "pass"
    assert detail.assembly.qpa_validation.validated_qpa == Decimal("1250.00")
    assert detail.review_package.status == "PENDING"
    assert detail.review_package.history == ()
    assert detail.review_package.assessment == detail.assembly
    assert detail.review_package.qpa_input == detail.qpa_input
    codes = {item.code for item in detail.assembly.findings if item.status == "conflict"}
    assert codes == {f"qpa_{field}_metadata_conflict" for field, _, _ in (METADATA_CHANGES if name == "all" else [change])}
    assert codes.issubset({item.code for item in restored.py05_result.findings})
    assert codes.issubset({item.code for item in restored.py15_result.py05_qpa_context.findings})
    assert result.agent_errors == []


def test_multiple_pdf_documents_retain_both_conflicting_metadata_sources():
    request = synthetic_request()
    request["py05_document_input"] = document_input(COMPLETE, COMPLETE.replace("Methodology Version: v1", "Methodology Version: v2"))
    result = run_payer_orchestrator(request)
    detail = result.py05_document_result
    versions = next(field for field in detail.validation.fields if field.field_name == "methodology_version")

    assert result.py05_result.status == "conflict"
    assert result.py05_result.validated_qpa is None
    assert [item.normalized_value for item in versions.candidates] == ["v1", "v2"]
    assert [item.source_document.document_id for item in versions.candidates] == ["doc-1", "doc-2"]
    assert all(item.text_location is not None for item in versions.candidates)
    assert any(item.code == "qpa_methodology_version_metadata_conflict" and item.evidence_refs == ["doc-2"]
               for item in detail.assembly.findings)


def test_decimal_precision_survives_conflict_projection_and_review_serialization():
    amount = Decimal("1234567890123456789012345.1234500")
    request = synthetic_request(amount=amount)
    request["py05_document_input"]["documents"][0]["pdf_bytes"] = pdf_bytes(
        COMPLETE.replace("1250", str(amount)).replace("Currency: USD", "Currency: EUR")
    )
    result = run_payer_orchestrator(request)
    restored = OrchestratorResponse.model_validate_json(result.model_dump_json())
    detail = restored.py05_document_result
    candidate = next(field for field in detail.validation.fields if field.field_name == "qpa_amount").candidates[0]

    assert restored.py05_result.status == "conflict" and restored.py05_result.validated_qpa is None
    assert candidate.normalized_value.as_tuple() == amount.as_tuple()
    assert detail.core_result.validated_qpa.as_tuple() == amount.as_tuple()
    assert detail.review_package.qpa_input.observations[0].amount.as_tuple() == amount.as_tuple()


def test_observation_only_paths_remain_unchanged_and_do_not_reconcile_documents():
    request = synthetic_request()
    del request["py05_document_input"]
    request["py05_config"] = configured()
    payload = request["py05_input"]
    expected = run_py05(payload, request["py05_config"])
    state = build_py05_graph().invoke({"qpa_validation_input": payload, "qpa_validation_config": request["py05_config"]})
    result = run_payer_orchestrator(request)

    assert QPAValidationOutput.model_validate(state["qpa_validation_result"]) == expected
    assert result.py05_result == expected
    assert result.py05_document_result is None
    assert expected.status == "pass"


@pytest.mark.parametrize("kwargs", [{"qpa_input": {}}, {"qpa_config": {}}])
def test_new_optional_context_arguments_require_existing_typed_contracts(kwargs):
    with pytest.raises(TypeError):
        assemble_qpa_result(assessment(), **kwargs)


@pytest.mark.parametrize("field_name", ["source", "methodology", "methodology_version"])
def test_every_observation_is_compared_without_selecting_the_one_that_matches_the_pdf(field_name):
    payload = core_input()
    second = payload.observations[0].model_copy(update={field_name: f"other-{field_name}", "evidence_refs": ["second-observation-ref"]})
    payload = payload.model_copy(update={"observations": [*payload.observations, second]})
    before = payload.model_dump(mode="python")
    assert run_py05(payload).status == "pass"  # Existing core does not reconcile equal-amount metadata.
    result = assemble(payload=payload)

    assert result.status == "conflict"
    finding = next(item for item in result.findings if item.code == f"qpa_{field_name}_metadata_conflict")
    assert f"observation[1].{field_name}" in finding.message
    assert finding.evidence_refs == ["doc-0", "second-observation-ref"]
    assert payload.model_dump(mode="python") == before
    assert getattr(payload.observations[1], field_name) == f"other-{field_name}"


def test_known_claim_currency_is_compared_even_when_optional_observation_currency_is_missing():
    payload = core_input(currency=None)
    config = QPAValidationConfig(require_currency=False)
    assert run_py05(payload, config).status == "pass"
    result = assemble(COMPLETE.replace("Currency: USD", "Currency: EUR"), payload=payload, config=config)

    assert result.status == "conflict"
    assert any(item.code == "qpa_currency_metadata_conflict" and "claim.currency='USD'" in item.message for item in result.findings)


def test_unrelated_claim_context_is_rejected_instead_of_reconciled():
    payload = core_input()
    other_core = QPAValidationOutput(status="pass", claim_number="SYNTHETIC-OTHER-CLAIM", validated_qpa=Decimal("1250"))
    with pytest.raises(ValueError, match="same claim"):
        assemble_qpa_result(assessment(), qpa_validation=other_core, qpa_input=payload)
