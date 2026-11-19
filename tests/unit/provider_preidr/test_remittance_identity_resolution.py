from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from backend.app.modules.provider_preidr.services.remittance.remittance_identity_resolution import (
    ReviewedOrganizationIdentifier,
    resolve_party_identity,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_matching import (
    ClaimCandidate,
    match_projected_claim,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    RawPartyCandidate,
    project_835_transaction,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_service_line_matching import (
    OriginalServiceLineCandidate,
    match_projected_service_line,
)
from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import (
    X12Segment,
    X12Transaction,
)


TENANT_A = UUID("00000000-0000-4000-8000-000000000101")
TENANT_B = UUID("00000000-0000-4000-8000-000000000102")
PAYER = UUID("00000000-0000-4000-8000-000000000201")
PROVIDER = UUID("00000000-0000-4000-8000-000000000202")
OTHER_PAYER = UUID("00000000-0000-4000-8000-000000000203")


def party(*, role="PAYER", qualifier="XV", identifier="PAY-1", name="Plan name"):
    entity = "PR" if role == "PAYER" else "PE"
    source = X12Segment(11, "N1", (entity, name, qualifier, identifier), "N1*...")
    return RawPartyCandidate(
        role_candidate=role,
        entity_identifier_code=entity,
        name_raw=name,
        identifier_qualifier=qualifier,
        identifier_raw=identifier,
        segment_ordinal=11,
        source_segment=source,
    )


def mapping(
    *, org=PAYER, org_type="PAYER", tenant=TENANT_A, value="PAY-1",
    qualifier="XV", kind="AUTHORITATIVE", status="APPROVED", suffix="1",
):
    return ReviewedOrganizationIdentifier(
        mapping_id=f"mapping-{suffix}",
        organization_id=org,
        organization_type=org_type,
        tenant_provider_organization_id=tenant,
        identifier_qualifier=qualifier,
        identifier=value,
        mapping_kind=kind,
        review_status=status,
        mapping_source="approved-directory",
        reviewed_by="reviewer-1" if status == "APPROVED" else None,
        reviewed_at=datetime(2026, 1, 1, tzinfo=timezone.utc) if status == "APPROVED" else None,
    )


def test_exact_qualified_payer_identifier_match_is_tenant_scoped():
    result = resolve_party_identity(
        party(), [mapping()], organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert result.status == "MATCHED"
    assert result.organization_id == PAYER
    assert result.mapping_ids == ("mapping-1",)
    assert result.source_segment_ordinal == 11
    assert result.mapping_status == "UNVERIFIED"
    assert result.canonical_evidence_eligible is False


def test_reviewed_alias_is_accepted_but_name_is_not_used_for_identity():
    result = resolve_party_identity(
        party(identifier="PAYER-ALIAS"),
        [mapping(value="PAYER-ALIAS", kind="ALIAS")],
        organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert result.status == "MATCHED"

    name_only = resolve_party_identity(
        party(qualifier=None, identifier=None, name="Same plan name"),
        [mapping()],
        organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert name_only.status == "REVIEW_REQUIRED"
    assert name_only.organization_id is None


def test_ambiguous_unmatched_pending_and_cross_tenant_identities_fail_closed():
    ambiguous = resolve_party_identity(
        party(), [mapping(suffix="1"), mapping(org=OTHER_PAYER, suffix="2")],
        organization_type="PAYER", tenant_provider_organization_id=TENANT_A,
    )
    assert ambiguous.status == "AMBIGUOUS"
    assert ambiguous.organization_id is None

    unmatched = resolve_party_identity(
        party(identifier="UNKNOWN"), [mapping()], organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert unmatched.status == "UNMATCHED"

    pending = resolve_party_identity(
        party(), [mapping(status="PENDING")], organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert pending.status == "REVIEW_REQUIRED"

    cross_tenant = resolve_party_identity(
        party(), [mapping(tenant=TENANT_B)], organization_type="PAYER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert cross_tenant.status == "REVIEW_REQUIRED"
    assert cross_tenant.reason == "IDENTIFIER_MAPPED_ONLY_OUTSIDE_TENANT"


def test_provider_identity_requires_payee_role_and_provider_organization_type():
    resolved = resolve_party_identity(
        party(role="PAYEE", qualifier="XX", identifier="NPI-1"),
        [mapping(org=PROVIDER, org_type="PROVIDER", value="NPI-1", qualifier="XX")],
        organization_type="PROVIDER", tenant_provider_organization_id=TENANT_A,
    )
    assert resolved.status == "MATCHED"
    assert resolved.organization_id == PROVIDER

    wrong_role = resolve_party_identity(
        party(role="PAYER"), [mapping()], organization_type="PROVIDER",
        tenant_provider_organization_id=TENANT_A,
    )
    assert wrong_role.status == "REVIEW_REQUIRED"


def raw_claim():
    segments = (
        X12Segment(3, "CLP", ("PAT-1", "1", "100.00", "80.00", "20.00", "CI", "PCN-1"), "CLP*..."),
        X12Segment(4, "SVC", ("HC:99213", "100.00", "80.00"), "SVC*..."),
    )
    transaction = X12Transaction("0001", "835", "005010X221A1", segments)
    return project_835_transaction(transaction).claims[0]


def resolution(status, organization_id, organization_type):
    return type("Resolution", (), {
        "status": status,
        "organization_id": organization_id,
        "organization_type": organization_type,
    })()


def candidate(*, payer=PAYER, provider=PROVIDER, patient="PAT-1", claim_id=None):
    from uuid import uuid4
    return ClaimCandidate(
        source_type="CANONICAL",
        claim_id=claim_id or uuid4(),
        payer_id=str(payer),
        payer_claim_control_number="PCN-1",
        provider_claim_identifier=None,
        patient_reference=patient,
        provider_id=str(provider),
    )


def test_projected_clp_reuses_existing_exact_match_and_context_conflict_rules():
    claim = raw_claim()
    payer_resolution = resolution("MATCHED", PAYER, "PAYER")
    provider_resolution = resolution("MATCHED", PROVIDER, "PROVIDER")

    source_candidate = candidate()
    matched = match_projected_claim(
        claim, payer_resolution=payer_resolution, provider_resolution=provider_resolution,
        candidates=[source_candidate],
    )
    assert matched.status == "MATCHED"
    assert matched.canonical_evidence_eligible is False
    assert matched.occurrence_id == claim.occurrence_id
    assert matched.source_segment_ordinal == claim.segment_ordinal
    repeated = match_projected_claim(
        claim, payer_resolution=payer_resolution, provider_resolution=provider_resolution,
        candidates=[source_candidate],
    )
    assert repeated.decision.result.match_id == matched.decision.result.match_id

    duplicate = match_projected_claim(
        claim, payer_resolution=payer_resolution, provider_resolution=provider_resolution,
        candidates=[candidate(), candidate()],
    )
    assert duplicate.status == "DUPLICATE_REVIEW"

    conflict = match_projected_claim(
        claim, payer_resolution=payer_resolution, provider_resolution=provider_resolution,
        candidates=[candidate(patient="OTHER-PATIENT")],
    )
    assert conflict.status == "CONFLICT"


def test_projected_clp_requires_both_identities_and_provider_scope():
    claim = raw_claim()
    pending = match_projected_claim(
        claim, payer_resolution=resolution("UNMATCHED", None, "PAYER"),
        provider_resolution=resolution("MATCHED", PROVIDER, "PROVIDER"),
        candidates=[candidate()],
    )
    assert pending.status == "REVIEW_REQUIRED"
    assert pending.decision is None

    other_tenant = match_projected_claim(
        claim, payer_resolution=resolution("MATCHED", PAYER, "PAYER"),
        provider_resolution=resolution("MATCHED", PROVIDER, "PROVIDER"),
        candidates=[candidate(provider=TENANT_B)],
    )
    assert other_tenant.status == "UNMATCHED"


def service_line(*, date_raw="20260101", original_units="2", code="99213"):
    segments = (
        X12Segment(3, "CLP", ("PAT-1", "1", "100.00", "80.00"), "CLP*..."),
        X12Segment(4, "SVC", (f"HC:{code}:25", "100.00", "80.00", "", "1", "", original_units), "SVC*..."),
        X12Segment(5, "DTM", ("472", date_raw), "DTM*472*..."),
    )
    transaction = X12Transaction("0001", "835", "005010X221A1", segments)
    return project_835_transaction(transaction).claims[0].service_lines[0]


def source_line(*, line_number, line_id=None, date_value="2026-01-01", units="2", code="99213"):
    return OriginalServiceLineCandidate(
        claim_id="claim-1",
        line_item_id=line_id or f"line-{line_number}",
        line_number=line_number,
        service_code_system="HC",
        service_code=code,
        service_date=datetime.strptime(date_value, "%Y-%m-%d").date() if date_value else None,
        units=Decimal(units) if units is not None else None,
        modifiers=(),
    )


def test_svc_matching_needs_date_or_original_unit_corroboration_and_preserves_repeats():
    projected = service_line()
    decision = match_projected_service_line(
        projected,
        [source_line(line_number=1, date_value="2026-01-01"), source_line(line_number=2, date_value="2026-01-02")],
        claim_match_status="MATCHED",
        matched_claim_id="claim-1",
    )
    assert decision.status == "MATCHED"
    assert decision.line_number == 1
    assert decision.mapping_status == "UNVERIFIED"
    assert decision.canonical_evidence_eligible is False

    repeated = match_projected_service_line(
        projected,
        [source_line(line_number=1), source_line(line_number=2)],
        claim_match_status="MATCHED",
        matched_claim_id="claim-1",
    )
    assert repeated.status == "AMBIGUOUS"
    assert repeated.line_item_id is None


def test_svc_code_only_is_review_required_and_missing_code_is_unmatched():
    projected = service_line(date_raw="", original_units="")
    code_only = match_projected_service_line(
        projected,
        [source_line(line_number=1, date_value=None, units=None)],
        claim_match_status="MATCHED",
        matched_claim_id="claim-1",
    )
    assert code_only.status == "REVIEW_REQUIRED"
    assert code_only.reason == "PROCEDURE_CODE_ONLY_IS_INSUFFICIENT"

    unmatched = match_projected_service_line(
        service_line(code="87070"),
        [source_line(line_number=1)],
        claim_match_status="MATCHED",
        matched_claim_id="claim-1",
    )
    assert unmatched.status == "UNMATCHED"


def test_svc_matching_requires_a_matched_parent_and_reports_attribute_conflict():
    projected = service_line()
    no_parent = match_projected_service_line(
        projected, [source_line(line_number=1)],
        claim_match_status="AMBIGUOUS", matched_claim_id=None,
    )
    assert no_parent.status == "REVIEW_REQUIRED"

    conflict = match_projected_service_line(
        projected, [source_line(line_number=1, date_value="2026-02-01", units=None)],
        claim_match_status="MATCHED", matched_claim_id="claim-1",
    )
    assert conflict.status == "REVIEW_REQUIRED"
    assert conflict.reason == "AVAILABLE_LINE_ATTRIBUTES_CONFLICT"
