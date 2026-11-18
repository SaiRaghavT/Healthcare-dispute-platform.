from types import SimpleNamespace
from uuid import UUID

from backend.app.modules.provider_preidr.services.remittance.remittance_matching import (
    ClaimCandidate,
    match_adjudication,
)


def adjudication(*, payer="payer-1", control="pcn-1", provider_claim="claim-1", patient="patient-1", provider="provider-1"):
    return SimpleNamespace(
        adjudication_id="adj-1",
        payer_claim_control_number=control,
        provider_claim_identifier=provider_claim,
        patient_control_number=patient,
        payer_identifier=SimpleNamespace(resolved_organization_id=UUID(payer) if payer.count("-") == 4 else None),
        provider_identifier=SimpleNamespace(resolved_organization_id=UUID(provider) if provider.count("-") == 4 else None),
    )


def candidate(*, cid="00000000-0000-4000-8000-000000000001", payer="payer-1", control="pcn-1", provider_claim="claim-1", patient="patient-1", provider="provider-1", source="STAGED"):
    return ClaimCandidate(source, UUID(cid), payer, control, provider_claim, patient, provider)


def test_exact_payer_and_control_match_is_unique_and_accepted():
    payer = "00000000-0000-4000-8000-000000000010"
    provider = "00000000-0000-4000-8000-000000000020"
    result = match_adjudication(
        adjudication(payer=payer, provider=provider),
        [candidate(payer=payer, provider=provider)],
    )
    assert result.status == "MATCHED"
    assert result.result.status == "MATCHED"
    assert result.result.target.source_type == "STAGED"


def test_duplicate_exact_candidate_requires_manual_review():
    payer = "00000000-0000-4000-8000-000000000010"
    first = candidate(payer=payer)
    second = candidate(payer=payer, cid="00000000-0000-4000-8000-000000000002", source="CANONICAL")
    result = match_adjudication(adjudication(payer=payer), [first, second])
    assert result.status == "DUPLICATE_REVIEW"
    assert result.result.status == "NEEDS_REVIEW"
    assert result.result.target is None


def test_context_mismatch_prevents_provider_identifier_auto_match():
    result = match_adjudication(
        adjudication(provider_claim="claim-1", patient="incoming-patient"),
        [candidate(provider_claim="claim-1", control=None, patient="different-patient")],
    )
    assert result.status == "CONFLICT"
    assert result.result.target is None


def test_exact_payer_control_match_still_rejects_patient_conflict():
    payer = "00000000-0000-4000-8000-000000000010"
    result = match_adjudication(
        adjudication(payer=payer, patient="incoming-patient"),
        [candidate(payer=payer, patient="different-patient")],
    )
    assert result.status == "CONFLICT"
    assert result.result.status == "CONFLICT"
    assert result.result.target is None


def test_patient_name_is_not_an_input_to_matching():
    result = match_adjudication(
        adjudication(control=None, provider_claim=None),
        [],
    )
    assert result.status == "UNMATCHED"
