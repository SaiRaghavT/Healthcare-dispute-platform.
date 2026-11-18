"""Database-free tests for immutable Remittance Evidence Contract v1.0."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from pydantic import ValidationError

from backend.app.modules.provider_preidr.schemas.remittance import (
    AdjustmentEvidence,
    CanonicalClaimTarget,
    ClaimMatchCandidate,
    CorrectionChain,
    CorrectionLineage,
    CurrencyEvidence,
    IngestionOutcome,
    IdempotencyIdentity,
    MatchEvidence,
    MatchResult,
    MoneyEvidence,
    PaymentTrace,
    PaymentTransaction,
    ProtectedArtifactRef,
    ProviderLevelAdjustment,
    QualifiedCode,
    QualifiedDate,
    QualifiedReference,
    RemittanceBatch,
    RemittanceClaimAdjudication,
    RemittanceParty,
    ReviewerResolution,
    ServiceIdentifier,
    ServiceLineAdjudication,
    SourceProvenance,
    SourceSegmentRef,
    StagedClaimTarget,
    TransactionPaymentReconciliation,
    ValidationIssue,
    ValidationResult,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
    evidence_identity,
    file_idempotency_key,
)


ARTIFACT_ID = UUID("00000000-0000-4000-8000-000000000001")
TRANSACTION_ID = UUID("00000000-0000-4000-8000-000000000002")
NOW = datetime(2025, 2, 15, tzinfo=timezone.utc)


def ref(
    segment_id: str,
    ordinal: int,
    scope: str = "CLAIM",
    raw: str | None = None,
    loop: str | None = "2100",
    element: int | None = None,
) -> SourceSegmentRef:
    return SourceSegmentRef(
        artifact_id=ARTIFACT_ID,
        transaction_control_number="0001",
        loop_id=loop,
        scope=scope,
        segment_id=segment_id,
        segment_ordinal=ordinal,
        element_position=element,
        raw_value=raw,
    )


USD = CurrencyEvidence(
    currency="USD",
    basis="EXPLICIT_SOURCE",
    source_refs=(ref("BPR", 4, "TRANSACTION", "USD", None, 6),),
    ruleset_name="currency-resolution",
    ruleset_version="v1",
)


def money(
    amount: str,
    segment: str,
    ordinal: int,
    scope: str = "CLAIM",
    loop: str | None = "2100",
    element: int = 3,
) -> MoneyEvidence:
    return MoneyEvidence(
        amount=Decimal(amount),
        currency="USD",
        currency_evidence=USD,
        basis="REPORTED",
        source_ref=ref(segment, ordinal, scope, amount, loop, element),
        raw_value=amount,
    )


def event(
    event_id: str,
    event_type: str,
    chain_state: str,
    *,
    predecessors: tuple[str, ...] = (),
    reverses: str | None = None,
    replaces: str | None = None,
    link_refs: tuple[SourceSegmentRef, ...] = (),
    ordinal: int = 20,
) -> RemittanceClaimAdjudication:
    lineage = CorrectionLineage(
        event_type=event_type,
        chain_state=chain_state,
        raw_clp_status_code=f"raw-{event_id}",
        source_refs=(ref("CLP", ordinal, raw=f"raw-{event_id}"),),
        predecessor_event_ids=predecessors,
        reverses_adjudication_id=reverses,
        replaces_adjudication_id=replaces,
        link_ruleset_version="lineage-v1" if link_refs else None,
        link_evidence_refs=link_refs,
    )
    return RemittanceClaimAdjudication(
        adjudication_id=event_id,
        transaction_id=TRANSACTION_ID,
        claim_status_code=f"raw-{event_id}",
        lineage=lineage,
        source_refs=(ref("CLP", ordinal, raw=f"raw-{event_id}"),),
    )


def chain(*events: RemittanceClaimAdjudication) -> CorrectionChain:
    return CorrectionChain(
        adjudications=events,
        validated=True,
        validation_result=ValidationResult(
            status="VALID",
            ruleset_name="lineage",
            ruleset_version="lineage-v1",
        ),
    )


def valid_chain_fixture() -> CorrectionChain:
    original_reversal_evidence = ref("CLP", 30, raw="reversal-evidence")
    reversal_replacement_evidence = ref("CLP", 40, raw="replacement-evidence")
    original = event(
        "chain-original",
        "ORIGINAL",
        "REVERSED",
        link_refs=(original_reversal_evidence,),
        ordinal=20,
    )
    reversal = event(
        "chain-reversal",
        "REVERSAL",
        "SUPERSEDED",
        predecessors=("chain-original",),
        reverses="chain-original",
        link_refs=(original_reversal_evidence,),
        ordinal=30,
    )
    replacement = event(
        "chain-replacement",
        "REPLACEMENT",
        "ACTIVE",
        predecessors=("chain-reversal",),
        replaces="chain-reversal",
        link_refs=(reversal_replacement_evidence,),
        ordinal=40,
    )
    return chain(original, reversal, replacement)


@pytest.fixture
def complete_contract_fixture():
    claim_rarc = QualifiedCode(
        qualifier="HE", code="N781", scope="CLAIM", raw_value="HE:N781",
        source_ref=ref("LQ", 21, raw="HE:N781"),
    )
    line_rarc = QualifiedCode(
        qualifier="HE", code="N781", scope="SERVICE_LINE", raw_value="HE:N781",
        source_ref=ref("LQ", 27, "SERVICE_LINE", "HE:N781", "2110"),
    )
    claim_adjustment = AdjustmentEvidence(
        adjustment_id="cas-claim-1", scope="CLAIM", group_code="CO", carc="45",
        amount=money("130.00", "CAS", 22),
        source_refs=(ref("CAS", 22, raw="CO:45:130.00"),),
    )
    line_adjustment = AdjustmentEvidence(
        adjustment_id="cas-line-1", scope="SERVICE_LINE", group_code="PR", carc="1",
        amount=money("50.00", "CAS", 26, "SERVICE_LINE", "2110"),
        source_refs=(ref("CAS", 26, "SERVICE_LINE", "PR:1:50.00", "2110"),),
    )
    line = ServiceLineAdjudication(
        service_line_adjudication_id="line-1",
        service_identifier=ServiceIdentifier(
            procedure_qualifier="HC", procedure_code="99214", modifiers=("25",),
            raw_value="HC:99214:25",
        ),
        line_charge_amount=money("1000.00", "SVC", 25, "SERVICE_LINE", "2110", 2),
        payer_paid_amount=money("820.00", "SVC", 25, "SERVICE_LINE", "2110", 3),
        adjustments=(line_adjustment,),
        rarcs=(line_rarc,),
        dates=(QualifiedDate(
            qualifier="472", value=date(2025, 2, 1), raw_value="20250201",
            source_ref=ref("DTM", 28, "SERVICE_LINE", "20250201", "2110"),
        ),),
        references=(QualifiedReference(
            qualifier="6R", value="LINE-REF-1", scope="SERVICE_LINE",
            raw_value="6R:LINE-REF-1",
            source_ref=ref("REF", 29, "SERVICE_LINE", "6R:LINE-REF-1", "2110"),
        ),),
        source_refs=(ref("SVC", 25, "SERVICE_LINE", "HC:99214:25", "2110"),),
    )
    claim = RemittanceClaimAdjudication(
        adjudication_id="claim-1", transaction_id=TRANSACTION_ID,
        payer_claim_control_number="PCN-1", provider_claim_identifier="PROV-1",
        patient_control_number="PAT-1", claim_status_code="1",
        payer_reported_submitted_charge=money("1000.00", "CLP", 20, element=3),
        payer_paid_amount=money("820.00", "CLP", 20, element=4),
        patient_responsibility_amount=money("50.00", "CLP", 20, element=5),
        payer_reported_allowed_amount=None, rarcs=(claim_rarc,),
        adjustments=(claim_adjustment,), service_lines=(line,),
        payer_identifier=RemittanceParty(
            entity_type_qualifier="PR", identifier_qualifier="XV",
            identifier="PAYER-1", name="Synthetic Payer",
            source_ref=ref("N1", 8, "PARTY", "PAYER-1", "1000A"),
        ),
        lineage=CorrectionLineage(
            event_type="ORIGINAL", chain_state="ACTIVE", raw_clp_status_code="1",
            source_refs=(ref("CLP", 20),),
        ),
        source_refs=(ref("CLP", 20),),
    )
    plb = ProviderLevelAdjustment(
        provider_adjustment_id="plb-1", reason_code="WO",
        reference_id="OVERPAYMENT-1",
        amount=money("-25.00", "PLB", 50, "PROVIDER", None, 4),
        effective_date=date(2025, 2, 14),
        source_refs=(ref("PLB", 50, "PROVIDER", "WO:OVERPAYMENT-1:-25.00", None),),
    )
    transaction = PaymentTransaction(
        transaction_id=TRANSACTION_ID, transaction_control_number="0001",
        payment_amount=money("795.00", "BPR", 4, "TRANSACTION", None, 2),
        payment_method_code="ACH", payment_date=date(2025, 2, 14),
        trace=PaymentTrace(
            qualifier="1", trace_number="TRACE-1",
            originating_company_identifier="COMPANY-1", raw_value="1:TRACE-1:COMPANY-1",
            source_ref=ref("TRN", 5, "TRANSACTION", "TRACE-1", None),
        ),
        payee=RemittanceParty(
            entity_type_qualifier="PE", identifier_qualifier="XX",
            identifier="1234567890", name="Synthetic Provider",
            source_ref=ref("N1", 9, "PARTY", "1234567890", "1000B"),
        ),
        claims=(claim,), provider_adjustments=(plb,),
        source_refs=(ref("BPR", 4, "TRANSACTION"), ref("TRN", 5, "TRANSACTION")),
    )
    batch = RemittanceBatch(
        batch_id=UUID("00000000-0000-4000-8000-000000000003"),
        contract_version="1.0",
        provenance=SourceProvenance(
            source_format="X12_835_5010",
            source_file_id=UUID("00000000-0000-4000-8000-000000000004"),
            artifact=ProtectedArtifactRef(
                artifact_id=ARTIFACT_ID, storage_key="opaque/test-file",
                content_sha256="a" * 64, access_policy_id="restricted",
                retention_policy_id="retention-v1",
            ),
            source_received_at=NOW, ingested_at=NOW, parser_name="synthetic",
            parser_version="1", implementation_guide="005010X221A1",
            ruleset_name="validation", ruleset_version="v1",
        ),
        ingestion=IngestionOutcome(
            disposition="ACCEPTED",
            idempotency=IdempotencyIdentity(
                idempotency_key="file-delivery-v1:payer:" + "a" * 64,
                identity_algorithm="file-delivery-v1", source_file_hash="a" * 64,
            ),
            recorded_at=NOW,
        ),
        validation=ValidationResult(
            status="VALID_WITH_WARNINGS", ruleset_name="validation",
            ruleset_version="v1",
            issues=(ValidationIssue(
                code="SYNTHETIC_NOTE", severity="INFO", message="Synthetic fixture",
            ),),
        ),
        transactions=(transaction,),
    )
    staged = StagedClaimTarget(
        source_type="STAGED",
        claim_intake_id=UUID("00000000-0000-4000-8000-000000000010"),
    )
    canonical = CanonicalClaimTarget(
        source_type="CANONICAL",
        dispute_claim_id=UUID("00000000-0000-4000-8000-000000000011"),
    )
    machine_match = MatchResult(
        match_id=UUID("00000000-0000-4000-8000-000000000012"),
        remittance_adjudication_id="claim-1", status="NEEDS_REVIEW",
        candidates=(ClaimMatchCandidate(
            target=canonical, confidence="MODERATE", evidence=(),
        ),),
        evidence=(MatchEvidence(
            field="provider_claim_identifier", source_value="PROV-1",
            candidate_value="PROV-1", method="EXACT", result="MATCH",
        ),),
        confidence="MODERATE", matching_ruleset_version="match-v1",
    )
    resolution = ReviewerResolution(
        resolution_id=UUID("00000000-0000-4000-8000-000000000013"),
        match_id=machine_match.match_id, decision="SELECT_CANDIDATE",
        selected_target=canonical, reviewer_id="synthetic-reviewer",
        resolved_at=NOW, reason="Synthetic fixture selection",
    )
    reconciliation = TransactionPaymentReconciliation(
        reconciliation_id=UUID("00000000-0000-4000-8000-000000000014"),
        transaction_id=TRANSACTION_ID, ruleset_version="exact-v1",
        bpr_amount=Decimal("795.00"), aggregate_clp_paid_amount=Decimal("820.00"),
        aggregate_plb_amount=Decimal("-25.00"), currency="USD",
        plb_aggregate_basis="REPORTED_ITEMS", calculated_difference=Decimal("0.00"),
        status="BALANCED", bpr_source_refs=(ref("BPR", 4, "TRANSACTION"),),
        clp_paid_source_refs=(ref("CLP", 20),),
        plb_source_refs=(ref("PLB", 50, "PROVIDER"),),
        currency_source_refs=USD.source_refs,
        calculation_source_refs=(ref("BPR", 4, "TRANSACTION"), ref("CLP", 20), ref("PLB", 50, "PROVIDER")),
    )
    return {
        "batch": batch,
        "transaction": transaction,
        "claim": claim,
        "line": line,
        "claim_adjustment": claim_adjustment,
        "line_adjustment": line_adjustment,
        "plb": plb,
        "match": machine_match,
        "resolution": resolution,
        "reconciliation": reconciliation,
        "staged_target": staged,
        "currency": USD,
        "source_ref": ref("REF", 1),
    }


def test_valid_original_reversal_replacement_chain():
    result = valid_chain_fixture()
    assert [a.lineage.chain_state for a in result.adjudications] == [
        "REVERSED", "SUPERSEDED", "ACTIVE"
    ]
    assert result.adjudications[1].lineage.reverses_adjudication_id == "chain-original"
    assert result.adjudications[2].lineage.replaces_adjudication_id == "chain-reversal"
    assert result.adjudications[2].lineage.predecessor_event_ids == ("chain-reversal",)
    assert len(result.adjudications[0].lineage.link_evidence_refs) == 1
    assert result.adjudications[0].lineage.link_ruleset_version == "lineage-v1"
    assert len(result.adjudications[1].lineage.link_evidence_refs) == 1
    assert result.adjudications[1].lineage.link_ruleset_version == "lineage-v1"
    assert len(result.adjudications[2].lineage.link_evidence_refs) == 1
    assert result.adjudications[2].lineage.link_ruleset_version == "lineage-v1"


def test_missing_predecessor():
    orphan = event(
        "orphan-reversal", "REVERSAL", "ACTIVE",
        predecessors=("missing-event",), reverses="missing-event",
        link_refs=(ref("CLP", 60),), ordinal=60,
    )
    with pytest.raises(ValidationError, match="Predecessor event is missing"):
        chain(orphan)


def test_reversal_without_validated_link_evidence():
    with pytest.raises(ValidationError, match="REVERSAL link requires evidence and ruleset"):
        CorrectionLineage(
            event_type="REVERSAL", chain_state="ACTIVE",
            raw_clp_status_code="raw-reversal", source_refs=(ref("CLP", 70),),
            predecessor_event_ids=("original",), reverses_adjudication_id="original",
        )


def test_reversed_event_without_linked_reversal_successor():
    orphan_reversed = event(
        "lone-original", "ORIGINAL", "REVERSED",
        link_refs=(ref("CLP", 80),), ordinal=80,
    )
    with pytest.raises(ValidationError, match="REVERSED event requires linked reversal"):
        chain(orphan_reversed)


def test_superseded_event_requires_linked_replacement_successor():
    original = event(
        "prior-original", "ORIGINAL", "REVERSED",
        link_refs=(ref("CLP", 90),), ordinal=90,
    )
    reversal = event(
        "lone-reversal", "REVERSAL", "SUPERSEDED",
        predecessors=("prior-original",), reverses="prior-original",
        link_refs=(ref("CLP", 91),), ordinal=91,
    )
    with pytest.raises(ValidationError, match="SUPERSEDED event requires replacement"):
        chain(original, reversal)


def test_cyclic_correction_graph():
    first = event(
        "event-a", "ADJUSTMENT", "ACTIVE", predecessors=("event-b",),
        link_refs=(ref("CLP", 101),), ordinal=101,
    )
    second = event(
        "event-b", "ADJUSTMENT", "ACTIVE", predecessors=("event-a",),
        link_refs=(ref("CLP", 102),), ordinal=102,
    )
    with pytest.raises(ValidationError, match="Correction chain contains a cycle"):
        chain(first, second)


def test_more_than_one_active_leaf():
    first = event("active-a", "ORIGINAL", "ACTIVE", ordinal=111)
    second = event("active-b", "ORIGINAL", "ACTIVE", ordinal=112)
    with pytest.raises(ValidationError, match="at most one active leaf"):
        chain(first, second)


def test_duplicate_adjudication_ids():
    first = event("same-id", "ORIGINAL", "ACTIVE", ordinal=121)
    second = event("same-id", "ORIGINAL", "ACTIVE", ordinal=122)
    with pytest.raises(ValidationError, match="Adjudication IDs must be unique"):
        chain(first, second)


def test_complete_synthetic_contract_models_instantiate(complete_contract_fixture):
    fixture = complete_contract_fixture
    assert isinstance(fixture["batch"], RemittanceBatch)
    assert isinstance(fixture["transaction"], PaymentTransaction)
    assert isinstance(fixture["claim"], RemittanceClaimAdjudication)
    assert isinstance(fixture["line"], ServiceLineAdjudication)
    assert isinstance(fixture["claim_adjustment"], AdjustmentEvidence)
    assert isinstance(fixture["line_adjustment"], AdjustmentEvidence)
    assert isinstance(fixture["plb"], ProviderLevelAdjustment)
    assert isinstance(fixture["match"], MatchResult)
    assert isinstance(fixture["resolution"], ReviewerResolution)
    assert isinstance(fixture["reconciliation"], TransactionPaymentReconciliation)
    assert isinstance(fixture["staged_target"], StagedClaimTarget)
    assert isinstance(fixture["currency"], CurrencyEvidence)
    assert isinstance(fixture["source_ref"], SourceSegmentRef)
    # These nested values also instantiate their required submodels.
    assert isinstance(fixture["batch"].provenance, SourceProvenance)
    assert isinstance(fixture["batch"].ingestion, IngestionOutcome)
    assert isinstance(fixture["batch"].validation.issues[0], ValidationIssue)
    assert isinstance(fixture["transaction"].trace, PaymentTrace)
    assert isinstance(fixture["claim"].rarcs[0], QualifiedCode)
    assert isinstance(fixture["line"].dates[0], QualifiedDate)
    assert isinstance(fixture["line"].references[0], QualifiedReference)
    assert isinstance(fixture["match"].candidates[0].target, CanonicalClaimTarget)


def test_contract_preserves_signed_money_without_inferencing_a_reversal():
    amount = money("-25.00", "PLB", 50, "PROVIDER", None, 4)

    assert amount.amount == Decimal("-25.00")
    assert amount.basis == "REPORTED"


def test_financial_reconciliation_example_is_exact_and_keeps_plb_separate(
    complete_contract_fixture,
):
    result = complete_contract_fixture["reconciliation"]
    expected = result.bpr_amount - (
        result.aggregate_clp_paid_amount + result.aggregate_plb_amount
    )
    assert expected == Decimal("0.00")
    assert result.calculated_difference == expected
    assert result.status == "BALANCED"
    assert result.aggregate_plb_amount == Decimal("-25.00")
    assert result.plb_source_refs
    assert result.calculation_source_refs


def test_evidence_identity_is_stable_and_versioned():
    identity_args = dict(
        source_file_sha256="A" * 64,
        transaction_control_number="0001",
        segment_ordinal=22,
        loop_id="2100",
        scope="CLAIM",
        segment_id="CAS",
        element_position=3,
        component_position=1,
        repetition_position=None,
        parser_version="1.0",
        ruleset_version="r1",
    )
    expected = evidence_identity(**identity_args)
    assert evidence_identity(**identity_args) == expected
    assert evidence_identity(**{**identity_args, "parser_version": "1.1"}) != expected
    assert evidence_identity(**{**identity_args, "ruleset_version": "r2"}) != expected
    assert evidence_identity(**{**identity_args, "segment_ordinal": 23}) != expected


def test_file_idempotency_key_is_sender_scoped_and_normalizes_hash_case():
    digest = "b" * 64
    key = file_idempotency_key("payer-1", digest.upper())
    assert key == file_idempotency_key("payer-1", digest)
    assert key != file_idempotency_key("payer-2", digest)
    assert key.endswith(digest)


def test_naive_contract_timestamps_are_rejected():
    with pytest.raises(ValidationError, match="timezone-aware"):
        ReviewerResolution(
            resolution_id=UUID("00000000-0000-4000-8000-000000000099"),
            match_id=UUID("00000000-0000-4000-8000-000000000098"),
            decision="REJECT", selected_target=None, reviewer_id="reviewer",
            resolved_at=datetime(2025, 1, 1), reason="test",
        )
