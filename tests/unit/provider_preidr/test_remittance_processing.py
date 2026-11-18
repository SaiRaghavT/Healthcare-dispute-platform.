from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from backend.app.modules.provider_preidr.schemas.remittance import (
    CorrectionLineage,
    CurrencyEvidence,
    MoneyEvidence,
    PaymentTransaction,
    ProviderLevelAdjustment,
    RemittanceClaimAdjudication,
    SourceSegmentRef,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_processing import (
    MAPPING_REGISTRY,
    MAPPING_REGISTRY_VERSION,
    inspect_835_mappings,
    reconcile_transaction,
    derive_transaction_payment_reconciliation,
)


def test_guide_dependent_mapping_is_explicitly_unverified():
    findings = inspect_835_mappings(
        [SimpleNamespace(segment_id="CLP", ordinal=7), SimpleNamespace(segment_id="SE", ordinal=9)]
    )
    assert len(MAPPING_REGISTRY) >= 10
    assert MAPPING_REGISTRY_VERSION.endswith("unverified")
    assert [(item.code, item.segment_id, item.segment_ordinal) for item in findings] == [
        ("MAPPING_UNVERIFIED", "CLP", 7)
    ]


def test_exact_reconciliation_preserves_decimal_difference():
    balanced = reconcile_transaction(
        reported_total=Decimal("10.01"),
        contributing_amounts=(Decimal("3.00"), Decimal("7.01")),
        equation="verified total = sum(inputs)",
    )
    assert balanced.status == "BALANCED"
    assert balanced.difference == Decimal("0.00")

    mismatch = reconcile_transaction(
        reported_total=Decimal("10.00"),
        contributing_amounts=(Decimal("3.00"), Decimal("7.01")),
        equation="verified total = sum(inputs)",
    )
    assert mismatch.status == "DISCREPANCY"
    assert mismatch.difference == Decimal("-0.01")


def test_reconciliation_missing_values_are_incomplete_not_zero():
    result = reconcile_transaction(
        reported_total=Decimal("0.00"),
        contributing_amounts=None,
        equation="verified total = sum(inputs)",
    )
    assert result.status == "INCOMPLETE"
    assert result.difference is None


TX_ID = UUID("00000000-0000-4000-8000-000000000111")
ARTIFACT_ID = UUID("00000000-0000-4000-8000-000000000112")


def source_ref(segment_id, ordinal, *, scope="TRANSACTION"):
    return SourceSegmentRef(
        artifact_id=ARTIFACT_ID,
        transaction_control_number="0001",
        scope=scope,
        segment_id=segment_id,
        segment_ordinal=ordinal,
        raw_value=f"{segment_id}-{ordinal}",
    )


def money(amount, *, currency="USD", segment="BPR", ordinal=1, scope="TRANSACTION"):
    ref = source_ref(segment, ordinal, scope=scope)
    currency_evidence = CurrencyEvidence(
        currency=currency,
        basis="EXPLICIT_SOURCE",
        source_refs=(ref,),
        ruleset_name="test-currency",
        ruleset_version="v1",
    )
    return MoneyEvidence(
        amount=Decimal(amount),
        currency=currency,
        currency_evidence=currency_evidence,
        basis="REPORTED",
        source_ref=ref,
        raw_value=str(amount),
    )


def adjudication(event_id, paid, *, state="ACTIVE", currency="USD", ordinal=2, predecessors=(), event_type="ORIGINAL", reverses=None, replaces=None):
    ref = source_ref("CLP", ordinal, scope="CLAIM")
    linked = bool(predecessors) or state in {"REVERSED", "SUPERSEDED"}
    lineage = CorrectionLineage(
        event_type=event_type,
        chain_state=state,
        raw_clp_status_code=f"raw-{event_id}",
        source_refs=(ref,),
        predecessor_event_ids=tuple(predecessors),
        reverses_adjudication_id=reverses,
        replaces_adjudication_id=replaces,
        link_ruleset_version="lineage-v1" if linked else None,
        link_evidence_refs=(ref,) if linked else (),
    )
    return RemittanceClaimAdjudication(
        adjudication_id=event_id,
        transaction_id=TX_ID,
        claim_status_code="1",
        payer_paid_amount=money(paid, currency=currency, segment="CLP", ordinal=ordinal, scope="CLAIM") if paid is not None else None,
        lineage=lineage,
        source_refs=(ref,),
    )


def transaction(*, bpr="795.00", currency="USD", claims=(), plb=()):
    tx_ref = source_ref("BPR", 1)
    payment = money(bpr, currency=currency, segment="BPR", ordinal=1) if bpr is not None else None
    adjustments = tuple(
        ProviderLevelAdjustment(
            provider_adjustment_id=f"plb-{index}",
            reason_code="WO",
            reference_id=f"ref-{index}",
            amount=money(amount, currency=plb_currency, segment="PLB", ordinal=10 + index, scope="PROVIDER"),
            source_refs=(source_ref("PLB", 10 + index, scope="PROVIDER"),),
        )
        for index, (amount, plb_currency) in enumerate(plb)
    )
    return PaymentTransaction(
        transaction_id=TX_ID,
        transaction_control_number="0001",
        payment_amount=payment,
        claims=tuple(claims),
        provider_adjustments=adjustments,
        source_refs=(tx_ref,),
    )


def derive(tx, claims, active_ids, *, validation="VALID", lineage_status="VALIDATED", findings=(), lineage_evidence=()):
    return derive_transaction_payment_reconciliation(
        batch_id=UUID("00000000-0000-4000-8000-000000000113"),
        transaction=tx,
        adjudications=claims,
        active_adjudication_ids=set(active_ids),
        lineage_status=lineage_status,
        lineage_findings=findings,
        batch_validation_status=validation,
        lineage_evidence=lineage_evidence,
    )


def test_transaction_equation_uses_reported_signed_plb_and_exact_decimal_totals():
    active = adjudication("claim-active", "820.00")
    tx = transaction(claims=(active,), plb=(("-25.00", "USD"),))
    result, digest, findings = derive(tx, (active,), {"claim-active"})

    assert result.status == "BALANCED"
    assert result.bpr_amount == Decimal("795.00")
    assert result.aggregate_clp_paid_amount == Decimal("820.00")
    assert result.aggregate_plb_amount == Decimal("-25.00")
    assert result.calculated_difference == Decimal("0.00")
    assert result.plb_aggregate_basis == "REPORTED_ITEMS"
    assert result.calculation_source_refs
    assert len(digest) == 64
    assert findings == []


def test_transaction_mismatch_and_decimal_precision_have_no_tolerance():
    active = adjudication("claim-active", "820.00")
    mismatch, _, _ = derive(
        transaction(bpr="796.00", claims=(active,), plb=(("-25.00", "USD"),)),
        (active,), {"claim-active"},
    )
    assert mismatch.status == "DISCREPANCY"
    assert mismatch.calculated_difference == Decimal("1.00")

    precise = adjudication("claim-precise", "0.1", ordinal=3)
    precise_result, _, _ = derive(
        transaction(bpr="0.300000001", claims=(precise,)),
        (precise,), {"claim-precise"},
    )
    assert precise_result.status == "DISCREPANCY"
    assert precise_result.calculated_difference == Decimal("0.200000001")


def test_currency_mismatch_is_indeterminate_and_never_balanced():
    active = adjudication("claim-eur", "820.00", currency="EUR")
    result, _, _ = derive(
        transaction(claims=(active,)), (active,), {"claim-eur"}
    )
    assert result.status == "CURRENCY_CONFLICT"
    assert result.currency is None
    assert result.calculated_difference is None


@pytest.mark.parametrize(
    "tx,claims,active,kwargs,reason",
    [
        (transaction(bpr=None), (), set(), {}, "CLAIM_EVIDENCE_MISSING"),
        (transaction(), (), set(), {}, "CLAIM_EVIDENCE_MISSING"),
        (transaction(claims=(adjudication("missing-paid", None),)), (adjudication("missing-paid", None),), {"missing-paid"}, {}, "ACTIVE_CLP_PAID_AMOUNT_MISSING"),
        (transaction(claims=(adjudication("invalid-batch", "1"),)), (adjudication("invalid-batch", "1"),), {"invalid-batch"}, {"validation": "INVALID"}, "BATCH_NOT_VALIDATED"),
        (transaction(claims=(adjudication("pending", "1"),)), (adjudication("pending", "1"),), set(), {"lineage_status": "UNRESOLVED"}, "CORRECTION_LINEAGE_PENDING"),
    ],
)
def test_missing_invalid_or_unresolved_evidence_never_marks_valid(tx, claims, active, kwargs, reason):
    result, _, findings = derive(tx, claims, active, **kwargs)
    assert result.status == "INCOMPLETE"
    assert any(item["code"] == reason for item in findings)


def test_only_validated_active_replacement_contributes_claim_payment():
    original = adjudication("original", "700.00", state="REVERSED", ordinal=20)
    reversal = adjudication(
        "reversal", "900.00", state="SUPERSEDED", ordinal=21,
        predecessors=("original",), reverses="original", event_type="REVERSAL",
    )
    replacement = adjudication(
        "replacement", "820.00", ordinal=22,
        predecessors=("reversal",), replaces="reversal", event_type="REPLACEMENT",
    )
    tx = transaction(claims=(original, reversal, replacement), plb=(("-25.00", "USD"),))

    result, _, _ = derive(
        tx,
        (original, reversal, replacement),
        {"replacement"},
        lineage_evidence=[
            {"adjudication_id": claim.adjudication_id, "lineage": claim.lineage.model_dump(mode="json")}
            for claim in (original, reversal, replacement)
        ],
    )
    assert result.status == "BALANCED"
    assert result.aggregate_clp_paid_amount == Decimal("820.00")
    assert all(ref.segment_ordinal != 20 and ref.segment_ordinal != 21 for ref in result.clp_paid_source_refs)


def test_no_plb_segments_are_explicit_zero_and_repeated_evidence_is_deterministic():
    active = adjudication("no-plb", "795.00")
    tx = transaction(claims=(active,))
    first = derive(tx, (active,), {"no-plb"})
    second = derive(tx, (active,), {"no-plb"})
    assert first == second
    assert first[0].aggregate_plb_amount == Decimal("0")
    assert first[0].plb_aggregate_basis == "NO_PLB_SEGMENTS"


def test_evidence_order_does_not_change_reconciliation_identity_or_digest():
    first_claim = adjudication("order-a", "100.00", ordinal=4)
    second_claim = adjudication("order-b", "200.00", ordinal=5)
    tx_forward = transaction(bpr="300.00", claims=(first_claim, second_claim))
    tx_reverse = transaction(bpr="300.00", claims=(second_claim, first_claim))
    first = derive(
        tx_forward, (first_claim, second_claim), {"order-a", "order-b"},
        lineage_evidence=[{"adjudication_id": "order-a"}, {"adjudication_id": "order-b"}],
    )
    second = derive(
        tx_reverse, (second_claim, first_claim), {"order-b", "order-a"},
        lineage_evidence=[{"adjudication_id": "order-b"}, {"adjudication_id": "order-a"}],
    )
    assert first[0].reconciliation_id == second[0].reconciliation_id
    assert first[1] == second[1]


def test_changed_evidence_changes_reconciliation_identity_and_digest():
    before = adjudication("changed", "100.00")
    after = adjudication("changed", "101.00")
    first = derive(transaction(claims=(before,)), (before,), {"changed"})
    second = derive(transaction(claims=(after,)), (after,), {"changed"})
    assert first[0].reconciliation_id != second[0].reconciliation_id
    assert first[1] != second[1]
