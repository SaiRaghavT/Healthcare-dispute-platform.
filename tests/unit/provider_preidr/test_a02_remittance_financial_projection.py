from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_financial_projection import (
    project_accepted_remittance_payments,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis import analysis_orchestrator
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)


SOURCE_ID = "claim-1"


def _money(amount, currency="USD"):
    return {"amount": str(amount), "currency": currency}


def _item(
    adjudication_id="adj-1",
    *,
    amount="70.00",
    allowed=None,
    currency="USD",
    state="ACTIVE",
    active=True,
    validation="VALIDATED",
    status="MATCHED",
    target=SOURCE_ID,
    service_lines=(),
    batch="batch-1",
    transaction="tx-1",
    adjustments=(),
    provider_adjustments=(),
    event_type="ORIGINAL",
    predecessor_event_ids=(),
    reverses_adjudication_id=None,
    replaces_adjudication_id=None,
):
    return {
        "batch": {"batch_id": batch},
        "transaction": {"transaction_id": transaction},
        "adjudication": {
            "adjudication_id": adjudication_id,
            "active_for_payment": active,
            "correction_state": {
                "event_type": event_type,
                "chain_state": state,
                "predecessor_event_ids": list(predecessor_event_ids),
                "reverses_adjudication_id": reverses_adjudication_id,
                "replaces_adjudication_id": replaces_adjudication_id,
            },
            "lineage_validation": {"status": validation},
            "evidence": {
                "payer_paid_amount": _money(amount, currency) if amount is not None else None,
                "payer_reported_allowed_amount": (
                    _money(allowed, currency) if allowed is not None else None
                ),
                "adjustments": list(adjustments),
                "service_lines": list(service_lines),
            },
        },
        "transaction": {
            "transaction_id": transaction,
            "provider_adjustments": list(provider_adjustments),
        },
        "matching": {
            "status": status,
            "confidence": "EXACT",
            "accepted_target": {"source_type": "CANONICAL", "dispute_claim_id": target},
        },
    }


def _input(*, paid="50.00", lines=None, currency="USD"):
    return ClaimFinancialInput(
        claim_id=SOURCE_ID,
        billed_amount=Decimal("100.00"),
        allowed_amount=Decimal("80.00"),
        paid_amount=Decimal(paid) if paid is not None else None,
        currency=currency,
        lines=list(lines or []),
    )


def _project(items, financial=None, *, active=None, source_lines=None):
    return project_accepted_remittance_payments(
        source_snapshot={
            "lines": list(source_lines or []),
            "accepted_remittance": {
                "adjudications": items,
                "active_adjudications": active if active is not None else [i for i in items if i["adjudication"]["active_for_payment"]],
            }
        },
        financial_input=financial or _input(),
        source_type="CANONICAL",
        source_id=SOURCE_ID,
    )


def test_accepted_matched_payment_replaces_calculation_input_and_preserves_source_value():
    item = _item(amount="70.125", allowed="80")
    result = _project([item])
    calculated = calculate_claim_financials(result.financial_input)

    assert result.financial_input.paid_amount == Decimal("70.125")
    assert calculated.paid_amount_effective == Decimal("70.13")
    assert calculated.total_disputed_calculated == Decimal("29.87")
    assert result.details["source_claim_financials"]["claim_header"]["paid"] == "50.00"
    assert result.details["remittance_reported"]["claim"][0]["payer_paid_amount"]["amount"] == "70.125"
    assert result.details["source_remittance_conflicts"][0]["field"] == "paid_amount"
    assert result.details["source_remittance_differences"][0]["difference_source_minus_remittance"] == "-20.125"
    assert result.details["evidence_status"] == "APPLIED_WITH_FINANCIAL_CONFLICT"
    assert result.details["calculation_reliability"]["claim_payment"] == (
        "NOT_RELIABLE_CONFLICTING_EVIDENCE"
    )
    assert result.warnings
    assert result.details["matching_confidence"] == ["EXACT"]


def test_unmatched_or_wrong_target_evidence_is_excluded():
    for item in (_item(status="UNMATCHED"), _item(target="another-claim")):
        result = _project([item])
        assert result.financial_input.paid_amount == Decimal("50.00")
        assert result.details["evidence_status"] == "NO_ACCEPTED_EVIDENCE"


def test_snapshot_exclusions_are_visible_and_do_not_change_source_financials():
    result = project_accepted_remittance_payments(
        source_snapshot={"accepted_remittance": {
            "adjudications": [],
            "active_adjudications": [],
            "excluded_evidence": [{"adjudication_id": "adj-x", "reason": "PARTIAL_EVIDENCE"}],
        }},
        financial_input=_input(),
        source_type="CANONICAL",
        source_id=SOURCE_ID,
    )
    assert result.financial_input.paid_amount == Decimal("50.00")
    assert result.details["evidence_status"] == "NO_ACCEPTED_EVIDENCE"
    assert result.details["excluded_remittance_evidence"][0]["reason"] == "PARTIAL_EVIDENCE"


def test_reversed_and_superseded_events_remain_traceable_but_only_replacement_counts():
    original = _item("original", amount="90", state="REVERSED", active=False)
    reversal = _item("reversal", amount="-90", state="SUPERSEDED", active=False)
    replacement = _item("replacement", amount="70", active=True)
    result = _project([original, reversal, replacement])

    assert result.financial_input.paid_amount == Decimal("70")
    assert result.details["accepted_adjudication_ids"] == ["replacement"]
    assert [row["adjudication_id"] for row in result.details["correction_history"]] == [
        "original",
        "replacement",
        "reversal",
    ]


def test_duplicate_evidence_identity_is_counted_once():
    item = _item(amount="70")
    result = _project([item], active=[item, deepcopy(item)])
    assert result.financial_input.paid_amount == Decimal("70")
    assert result.details["accepted_adjudication_ids"] == ["adj-1"]
    assert any("Duplicate adjudication" in value for value in result.details["limitations"])


def test_distinct_active_adjudications_across_batches_are_added_once_each():
    first = _item("adj-1", amount="30", batch="batch-1", transaction="tx-1")
    second = _item("adj-2", amount="40", batch="batch-2", transaction="tx-2")
    result = _project([first, second])
    assert result.financial_input.paid_amount == Decimal("70")
    assert result.details["accepted_adjudication_ids"] == ["adj-1", "adj-2"]


def test_multiple_active_payments_sum_but_repeated_allowed_total_is_not_double_counted():
    first = _item("adj-1", amount="30", allowed="80", batch="batch-1", transaction="tx-1")
    second = _item("adj-2", amount="40", allowed="80", batch="batch-2", transaction="tx-2")
    result = _project([first, second])

    assert result.financial_input.paid_amount == Decimal("70")
    assert result.financial_input.allowed_amount == Decimal("80")
    assert result.details["claim_allowed_status"] == "COMPLETE"


def test_disagreeing_active_allowed_totals_are_reported_ambiguous_not_summed():
    first = _item("adj-1", amount="30", allowed="80", batch="batch-1", transaction="tx-1")
    second = _item("adj-2", amount="40", allowed="75", batch="batch-2", transaction="tx-2")
    result = _project([first, second])

    assert result.financial_input.paid_amount == Decimal("70")
    assert result.financial_input.allowed_amount == Decimal("80")
    assert result.details["claim_allowed_status"] == "INCOMPLETE_OR_AMBIGUOUS"
    assert any("allowed totals disagree" in warning for warning in result.details["limitations"])


def test_service_line_payments_are_applied_separately_without_double_counting_claim_total():
    lines = [
        LineFinancialInput(line_number=1, billed_amount=Decimal("60"), paid_amount=Decimal("20"), currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, billed_amount=Decimal("40"), paid_amount=Decimal("30"), currency="USD", service_code="B"),
    ]
    service_lines = [
        {"service_identifier": {"procedure_code": "A"}, "payer_paid_amount": _money("40")},
        {"service_identifier": {"procedure_code": "B"}, "payer_paid_amount": _money("60")},
    ]
    result = _project([_item(amount="100", service_lines=service_lines)], _input(paid="50", lines=lines))
    calculated = calculate_claim_financials(result.financial_input)

    assert result.financial_input.paid_amount == Decimal("100")
    assert [line.paid_amount for line in result.financial_input.lines] == [Decimal("40"), Decimal("60")]
    assert calculated.paid_amount_effective == Decimal("100")
    assert calculated.total_paid_lines == Decimal("100")
    assert result.details["remittance_reported"]["claim"][0]["payer_paid_amount"]["amount"] == "100"
    assert sum(
        Decimal(line["amount"])
        for line in result.details["remittance_reported"]["service_lines"]
    ) == Decimal("100")
    assert result.details["reported_claim_line_differences"][0]["status"] == "AGREES"


def test_ambiguous_service_code_is_not_attributed_to_lines():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A", paid_amount=Decimal("5")),
        LineFinancialInput(line_number=2, currency="USD", service_code="A", paid_amount=Decimal("6")),
    ]
    service_lines = [{"service_identifier": {"procedure_code": "A"}, "payer_paid_amount": _money("20")}]
    result = _project([_item(amount="20", service_lines=service_lines)], _input(paid="10", lines=lines))

    assert result.financial_input.paid_amount == Decimal("20")
    assert [line.paid_amount for line in result.financial_input.lines] == [Decimal("5"), Decimal("6")]
    assert result.details["service_line_payment_status"] == "INCOMPLETE_OR_AMBIGUOUS"
    assert result.details["evidence_status"] == "PARTIAL_AMBIGUOUS"
    assert result.details["remittance_reported"]["service_lines"][0]["line_number"] is None
    assert result.details["calculation_reliability"]["service_line_payment"] == (
        "NOT_RELIABLE_AMBIGUOUS"
    )
    assert any(
        "matching status is AMBIGUOUS" in value
        for value in result.details["limitations"]
    )


def test_missing_or_incomplete_payment_does_not_overwrite_source_values():
    item = _item(amount=None)
    result = _project([item])
    assert result.financial_input.paid_amount == Decimal("50.00")
    assert result.details["claim_payment_status"] == "INCOMPLETE"
    assert result.warnings


def test_complete_service_lines_can_derive_claim_paid_if_claim_total_is_absent():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, currency="USD", service_code="B"),
    ]
    service_lines = [
        {"service_identifier": {"procedure_code": "A"}, "payer_paid_amount": _money("30")},
        {"service_identifier": {"procedure_code": "B"}, "payer_paid_amount": _money("40")},
    ]
    result = _project(
        [_item(amount=None, service_lines=service_lines)],
        _input(paid=None, lines=lines),
    )
    assert result.financial_input.paid_amount == Decimal("70")
    assert result.financial_input.lines[0].paid_amount == Decimal("30")
    assert result.details["claim_payment_status"] == "COMPLETE"


def test_currency_mismatch_is_not_applied():
    result = _project([_item(amount="70", currency="CAD")])
    assert result.financial_input.paid_amount == Decimal("50.00")
    assert result.details["evidence_status"] == "PARTIAL_CURRENCY_CONFLICT"
    assert result.details["currency_consistent"] is False
    assert result.warnings


def test_negative_payment_without_reversal_event_is_applied_as_signed_payment():
    result = _project([_item(amount="-10.00")])
    calculated = calculate_claim_financials(result.financial_input)

    assert result.financial_input.paid_amount == Decimal("-10.00")
    assert calculated.paid_amount_effective == Decimal("-10.00")
    assert calculated.total_disputed_calculated == Decimal("110.00")
    assert result.details["remittance_reported"]["claim"][0]["payer_paid_amount"]["amount"] == "-10.00"
    assert result.details["calculation_reliability"]["claim_payment"] == (
        "NOT_RELIABLE_CONFLICTING_EVIDENCE"
    )
    assert result.details["correction_history"][0]["event_type"] == "ORIGINAL"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [("-90.00", Decimal("-90.00")), ("-40.00", Decimal("-40.00"))],
    ids=["full-reversal-signed-event", "partial-reversal-signed-event"],
)
def test_negative_payment_with_validated_reversal_lineage_uses_signed_active_leaf(
    amount, expected
):
    original = _item(
        "original",
        amount="90.00",
        state="REVERSED",
        active=False,
    )
    reversal = _item(
        "reversal",
        amount=amount,
        event_type="REVERSAL",
        predecessor_event_ids=("original",),
        reverses_adjudication_id="original",
    )
    result = _project([original, reversal], active=[reversal])

    assert result.financial_input.paid_amount == expected
    assert result.details["accepted_adjudication_ids"] == ["reversal"]
    assert [row["adjudication_id"] for row in result.details["correction_history"]] == [
        "original",
        "reversal",
    ]


def test_unresolved_lineage_prevents_payment_projection():
    result = _project([_item(validation="UNRESOLVED")])
    assert result.financial_input.paid_amount == Decimal("50.00")
    assert result.details["evidence_status"] == "INCOMPLETE_LINEAGE"
    assert "lineage" in result.warnings[0]


def _service_line(
    procedure="A",
    paid="20",
    *,
    allowed=None,
    service_date=None,
    units=None,
    unit_measure_code=None,
    modifiers=(),
    line_id="svc-1",
    adjustments=(),
    rarcs=(),
):
    dates = []
    if service_date is not None:
        dates.append({
            "qualifier": "472",
            "value": service_date,
            "source_ref": {"segment_id": "DTM", "scope": "SERVICE_LINE"},
        })
    return {
        "service_line_adjudication_id": line_id,
        "service_identifier": {
            "procedure_code": procedure,
            "modifiers": list(modifiers),
        },
        "payer_paid_amount": _money(paid) if paid is not None else None,
        "payer_reported_allowed_amount": _money(allowed) if allowed is not None else None,
        "service_units": units,
        "unit_measure_code": unit_measure_code,
        "dates": dates,
        "adjustments": list(adjustments),
        "rarcs": list(rarcs),
    }


def test_duplicate_procedure_codes_match_by_exact_qualified_service_date():
    lines = [
        LineFinancialInput(
            line_number=1, currency="USD", service_code="A",
            service_date="2026-02-01",
        ),
        LineFinancialInput(
            line_number=2, currency="USD", service_code="A",
            service_date="2026-02-02",
        ),
    ]
    evidence = _service_line(service_date="2026-02-02", paid="24")
    result = _project(
        [_item(amount="46", allowed="80", service_lines=[
            evidence,
            _service_line(service_date="2026-02-01", paid="22", line_id="svc-2"),
        ])],
        _input(paid="10", lines=lines),
    )

    assert [line.paid_amount for line in result.financial_input.lines] == [
        Decimal("22"), Decimal("24")
    ]
    assert result.details["service_line_matches"][1]["basis"] == (
        "PROCEDURE_CODE+EXACT_472_SERVICE_DATE"
    )
    assert result.details["service_line_payment_status"] == "COMPLETE"


def test_duplicate_procedure_codes_match_by_exact_numeric_units():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A", units=Decimal("1")),
        LineFinancialInput(line_number=2, currency="USD", service_code="A", units=Decimal("2")),
    ]
    result = _project(
        [_item(amount="36", allowed="80", service_lines=[
            _service_line(units="1", paid="12", line_id="svc-1"),
            _service_line(units="2", paid="24", line_id="svc-2"),
        ])],
        _input(paid="10", lines=lines),
    )

    assert [line.paid_amount for line in result.financial_input.lines] == [
        Decimal("12"), Decimal("24")
    ]
    assert "EXACT_UNITLESS_NUMERIC_UNITS" in result.details["service_line_matches"][1]["basis"]


@pytest.mark.parametrize(
    "source_dates,remittance_date,source_units,remittance_units",
    [
        (("2026-02-02", None), "2026-02-02", (None, None), None),
        ((None, None), None, ("2", None), "2"),
    ],
)
def test_missing_source_tie_breaker_attributes_keep_duplicate_matches_ambiguous(
    source_dates, remittance_date, source_units, remittance_units
):
    lines = [
        LineFinancialInput(
            line_number=index,
            currency="USD",
            service_code="A",
            service_date=source_dates[index - 1],
            units=Decimal(source_units[index - 1])
            if source_units[index - 1] is not None
            else None,
        )
        for index in (1, 2)
    ]
    evidence = _service_line(
        service_date=remittance_date,
        units=remittance_units,
        paid="20",
    )
    result = _project(
        [_item(amount="20", allowed="80", service_lines=[evidence])],
        _input(paid="10", lines=lines),
    )

    assert [line.paid_amount for line in result.financial_input.lines] == [None, None]
    assert result.details["service_line_matches"][0]["status"] == "AMBIGUOUS"
    assert result.details["service_line_payment_status"] == "INCOMPLETE_OR_AMBIGUOUS"


def test_missing_source_procedure_qualifier_does_not_break_duplicate_code_tie():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, currency="USD", service_code="A"),
    ]
    evidence = _service_line(paid="20")
    evidence["service_identifier"]["procedure_qualifier"] = "HC"
    result = _project(
        [_item(amount="20", allowed="80", service_lines=[evidence])],
        _input(paid="10", lines=lines),
        source_lines=[
            {"line_number": 1, "service_code_system": "HC", "currency": "USD"},
            {"line_number": 2, "service_code_system": None, "currency": "USD"},
        ],
    )

    assert [line.paid_amount for line in result.financial_input.lines] == [None, None]
    assert result.details["service_line_matches"][0]["status"] == "AMBIGUOUS"


def test_modifiers_are_not_used_when_a01_has_no_comparable_modifier_field():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A", units=Decimal("1")),
        LineFinancialInput(line_number=2, currency="USD", service_code="A", units=Decimal("2")),
    ]
    result = _project(
        [_item(amount="24", allowed="80", service_lines=[
            _service_line(units="1", modifiers=("25",), line_id="svc-1"),
            _service_line(units="2", modifiers=("25",), line_id="svc-2"),
        ])],
        _input(paid="10", lines=lines),
    )

    assert [line.paid_amount for line in result.financial_input.lines] == [None, None]
    assert result.details["service_line_matches"][0]["basis"] == "SOURCE_MODIFIERS_UNAVAILABLE"
    assert result.details["service_line_payment_status"] == "INCOMPLETE_OR_AMBIGUOUS"


def test_claim_and_line_payments_are_not_added_together_when_they_conflict():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, currency="USD", service_code="B"),
    ]
    evidence = [
        _service_line(procedure="A", paid="30", line_id="svc-a"),
        _service_line(procedure="B", paid="40", line_id="svc-b"),
    ]
    result = _project(
        [_item(amount="100", allowed="80", service_lines=evidence)],
        _input(paid="50", lines=lines),
    )

    assert result.financial_input.paid_amount == Decimal("100")
    assert [line.paid_amount for line in result.financial_input.lines] == [
        Decimal("30"), Decimal("40")
    ]
    assert result.details["reported_claim_line_differences"][0]["difference_claim_minus_lines"] == "30"
    assert result.details["evidence_status"] == "APPLIED_WITH_FINANCIAL_CONFLICT"
    assert result.details["calculation_reliability"]["claim_payment"] == (
        "NOT_RELIABLE_CONFLICTING_EVIDENCE"
    )
    assert any("claim totals differ" in warning for warning in result.warnings)


def test_payer_reported_allowed_amount_is_projected_without_recalculating_the_reported_value():
    lines = [
        LineFinancialInput(
            line_number=1, billed_amount=Decimal("100"), allowed_amount=Decimal("80"),
            currency="USD", service_code="A",
        )
    ]
    result = _project(
        [_item(amount="60", allowed="75", service_lines=[
            _service_line(allowed="75", paid="60")
        ])],
        ClaimFinancialInput(
            claim_id=SOURCE_ID, billed_amount=Decimal("100"),
            allowed_amount=Decimal("80"), paid_amount=Decimal("50"),
            currency="USD", lines=lines,
        ),
    )
    calculated = calculate_claim_financials(result.financial_input)

    assert result.financial_input.allowed_amount == Decimal("75")
    assert result.financial_input.lines[0].allowed_amount == Decimal("75")
    assert calculated.total_disallowed_calculated == Decimal("25.00")
    assert result.details["source_remittance_differences"][1]["status"] == "DIFFERS"


def _cas(adjustment_id, scope, group, carc, amount):
    return {
        "adjustment_id": adjustment_id,
        "scope": scope,
        "group_code": group,
        "carc": carc,
        "amount": _money(amount),
        "source_refs": [],
    }


def test_claim_cas_uses_signed_equation_by_group_and_carc_without_overwriting_allowed():
    item = _item(
        amount="70",
        adjustments=[
            _cas("co-45", "CLAIM", "CO", "45", "35"),
            _cas("pr-1", "CLAIM", "PR", "1", "-5"),
        ],
    )
    item["adjudication"]["evidence"]["patient_responsibility_amount"] = _money("5")
    item["adjudication"]["evidence"]["rarcs"] = [
        {"code": "N1", "qualifier": "HE", "scope": "CLAIM", "raw_value": "N1"},
        {"code": "M15", "qualifier": "HE", "scope": "CLAIM", "raw_value": "M15"},
    ]

    result = _project([item])
    cas = result.details["cas_reconciliation"]["claim"]

    assert cas["status"] == "BALANCED"
    assert cas["equation"] == "billed - paid - signed_claim_CAS"
    assert cas["net_reduction"] == "30.00"
    assert cas["signed_adjustment_total"] == "30"
    assert cas["group_totals"] == {"CO": "35", "PR": "-5"}
    assert cas["carc_totals"] == {"1": "-5", "45": "35"}
    assert result.financial_input.paid_amount == Decimal("70")
    assert result.financial_input.allowed_amount == Decimal("80")
    assert result.details["remittance_reported"]["patient_responsibility"][0]["amount"]["amount"] == "5"
    assert result.details["remittance_reported"]["claim"][0]["rarcs"][0]["code"] == "N1"
    assert [code["code"] for code in result.details["remittance_reported"]["claim"][0]["rarcs"]] == [
        "N1",
        "M15",
    ]
    assert result.details["cas_reconciliation"]["patient_responsibility_included"] is False
    assert result.details["cas_reconciliation"]["allowed_amount_changed"] is False


def test_service_line_cas_is_reconciled_separately_and_not_added_to_claim_cas():
    line = LineFinancialInput(
        line_number=1,
        billed_amount=Decimal("100"),
        paid_amount=Decimal("50"),
        currency="USD",
        service_code="A",
    )
    claim_adjustment = _cas("claim-cas", "CLAIM", "CO", "45", "30")
    line_adjustment = _cas("line-cas", "SERVICE_LINE", "PR", "1", "30")
    result = _project(
        [_item(
            amount="70",
            adjustments=[claim_adjustment],
            service_lines=[_service_line(paid="70", adjustments=[line_adjustment])],
        )],
        _input(lines=[line]),
    )

    claim_cas = result.details["cas_reconciliation"]["claim"]
    line_cas = result.details["cas_reconciliation"]["service_lines"][0]
    assert claim_cas["status"] == "BALANCED"
    assert line_cas["status"] == "BALANCED"
    assert line_cas["line_number"] == 1
    assert line_cas["signed_adjustment_total"] == "30"
    assert result.financial_input.paid_amount == Decimal("70")
    assert result.financial_input.lines[0].paid_amount == Decimal("70")


def test_cas_currency_conflict_and_missing_amount_remain_explicit():
    currency_conflict = _cas("cas-cad", "CLAIM", "CO", "45", "30")
    currency_conflict["amount"] = _money("30", currency="CAD")
    conflict = _project([_item(amount="70", adjustments=[currency_conflict])])
    incomplete = _project([
        _item(amount="70", adjustments=[{
            **_cas("cas-missing", "CLAIM", "PR", "1", "0"),
            "amount": None,
        }])
    ])

    assert conflict.details["cas_reconciliation"]["claim"]["status"] == "CURRENCY_CONFLICT"
    assert incomplete.details["cas_reconciliation"]["claim"]["status"] == "INCOMPLETE"
    assert incomplete.details["adjustments"]["claim"][0]["calculation_status"] == (
        "PRESERVED_INCOMPLETE_AMOUNT_NOT_RECONCILED"
    )


def test_positive_net_reduction_without_claim_cas_is_not_reported_balanced():
    result = _project([_item(amount="70")])

    cas = result.details["cas_reconciliation"]["claim"]
    assert cas["status"] == "MISSING_CAS"
    assert cas["net_reduction"] == "30.00"
    assert cas["signed_adjustment_total"] is None


def test_unmatched_service_line_cas_is_preserved_but_not_reconciled():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, currency="USD", service_code="A"),
    ]
    adjustment = _cas("line-cas", "SERVICE_LINE", "CO", "45", "30")
    result = _project(
        [_item(
            amount="70",
            service_lines=[_service_line(paid="70", adjustments=[adjustment])],
        )],
        _input(lines=lines),
    )

    cas_lines = result.details["cas_reconciliation"]["service_lines"]
    assert len(cas_lines) == 1
    assert cas_lines[0]["line_number"] is None
    assert cas_lines[0]["status"] == "INCOMPLETE_OR_AMBIGUOUS"
    assert cas_lines[0]["adjustments"][0]["amount"] == "30"


def test_duplicate_adjustment_identity_is_retained_but_not_applied_twice():
    adjustment = {
        "adjustment_id": "cas-1",
        "scope": "CLAIM",
        "group_code": "CO",
        "carc": "45",
        "amount": _money("5"),
        "source_refs": [],
    }
    result = _project([_item(amount="70", adjustments=[adjustment, adjustment])])

    claim_adjustments = result.details["adjustments"]["claim"]
    assert len(claim_adjustments) == 2
    assert claim_adjustments[0]["calculation_status"] == (
        "PRESERVED_FOR_SEPARATE_CAS_RECONCILIATION"
    )
    assert claim_adjustments[1]["calculation_status"] == "DUPLICATE_IDENTITY_NOT_APPLIED"
    assert result.details["cas_reconciliation"]["claim"]["adjustment_count"] == 1
    assert result.details["cas_reconciliation"]["claim"]["signed_adjustment_total"] == "5"
    assert any("Duplicate adjustment" in value for value in result.details["limitations"])


def test_provider_level_plb_is_preserved_separately_and_never_changes_claim_payment():
    provider_adjustments = [
        {
            "provider_adjustment_id": "plb-debit",
            "reason_code": "WO",
            "reference_id": "provider-ref-1",
            "amount": _money("-12.50"),
            "effective_date": "2026-02-01",
            "source_refs": [],
        },
        {
            "provider_adjustment_id": "plb-credit",
            "reason_code": "FB",
            "reference_id": "provider-ref-2",
            "amount": _money("4.25"),
            "effective_date": "2026-02-02",
            "source_refs": [],
        },
    ]
    item = _item(amount="70", provider_adjustments=provider_adjustments)
    item["transaction"]["transaction_id"] = "tx-1"
    result = _project([item])

    assert result.financial_input.paid_amount == Decimal("70")
    plbs = result.details["adjustments"]["provider_level"]
    assert [row["amount"]["amount"] for row in plbs] == ["-12.50", "4.25"]
    assert all(
        row["calculation_status"] == "PRESERVED_PROVIDER_LEVEL_NOT_APPLIED_TO_CLAIM"
        for row in plbs
    )


def test_matching_source_amounts_have_zero_difference_and_missing_values_are_explicit():
    matching = _project([_item(amount="50")])
    missing = _project([_item(amount="70")], _input(paid=None))

    assert matching.details["source_remittance_differences"][0]["status"] == "AGREES"
    assert matching.details["source_remittance_differences"][0][
        "difference_source_minus_remittance"
    ] == "0.00"
    assert missing.details["source_remittance_differences"][0]["status"] == "SOURCE_MISSING"
    assert missing.details["source_remittance_differences"][0]["source_amount"] is None


def test_one_missing_service_line_event_prevents_partial_totals_from_appearing_complete():
    lines = [
        LineFinancialInput(line_number=1, currency="USD", service_code="A"),
        LineFinancialInput(line_number=2, currency="USD", service_code="B"),
    ]
    with_lines = _item(
        "adj-1",
        amount="30",
        service_lines=[
            _service_line(procedure="A", paid="10", line_id="svc-a"),
            _service_line(procedure="B", paid="20", line_id="svc-b"),
        ],
        batch="batch-1",
        transaction="tx-1",
    )
    claim_only = _item(
        "adj-2", amount="40", service_lines=(), batch="batch-2", transaction="tx-2"
    )
    result = _project([with_lines, claim_only], _input(paid="50", lines=lines))

    assert result.financial_input.paid_amount == Decimal("70")
    assert [line.paid_amount for line in result.financial_input.lines] == [None, None]
    assert result.details["service_line_payment_status"] == "INCOMPLETE_OR_AMBIGUOUS"


@pytest.mark.parametrize("event_state", ["REVERSED", "SUPERSEDED"])
def test_inactive_adjudication_never_contributes(event_state):
    result = _project([_item(state=event_state, active=False)])
    assert result.financial_input.paid_amount == Decimal("50.00")


def test_python_agent_orchestrator_passes_projected_remittance_to_calculation(monkeypatch):
    source_id = uuid4()
    item = _item(target=str(source_id))
    financial_input = _input()
    adapted = SimpleNamespace(
        source_type="CANONICAL",
        source_id=source_id,
        snapshot={"accepted_remittance": {"adjudications": [item], "active_adjudications": [item]}},
        financial_input=financial_input,
    )
    monkeypatch.setattr(analysis_orchestrator, "load_and_adapt_source", lambda *args, **kwargs: adapted)

    class CalculationReached(Exception):
        pass

    def calculate(input_value):
        assert input_value.paid_amount == Decimal("70.00")
        raise CalculationReached

    monkeypatch.setattr(analysis_orchestrator, "calculate_claim_financials", calculate)
    db = SimpleNamespace(rollback=lambda: None)
    with pytest.raises(CalculationReached):
        analysis_orchestrator.run_a02_analysis_pipeline(
            db, source_type="CANONICAL", source_id=source_id
        )
