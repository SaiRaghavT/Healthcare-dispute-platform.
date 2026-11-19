"""Fail-closed resolution of raw 835 party identifiers.

This service consumes an explicitly supplied set of reviewed identifier
records. It does not treat organization names or source_record_id values as
835 identifiers, and it does not create or persist mapping records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceReviewerResolutionRecord,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    RawPartyCandidate,
)


IdentityStatus = Literal["MATCHED", "AMBIGUOUS", "UNMATCHED", "REVIEW_REQUIRED"]


@dataclass(frozen=True, slots=True)
class ReviewedOrganizationIdentifier:
    mapping_id: str
    organization_id: UUID
    organization_type: Literal["PAYER", "PROVIDER"]
    tenant_provider_organization_id: UUID
    identifier_qualifier: str
    identifier: str
    mapping_kind: Literal["AUTHORITATIVE", "ALIAS"]
    review_status: Literal["APPROVED", "PENDING", "REJECTED"]
    mapping_source: str
    reviewed_by: str | None
    reviewed_at: datetime | None


@dataclass(frozen=True, slots=True)
class PartyIdentityResolution:
    status: IdentityStatus
    organization_id: UUID | None
    organization_type: Literal["PAYER", "PROVIDER"]
    raw_role_candidate: str
    raw_identifier_qualifier: str | None
    raw_identifier: str | None
    mapping_ids: tuple[str, ...]
    mapping_sources: tuple[str, ...]
    reason: str
    source_segment_ordinal: int
    mapping_status: Literal["UNVERIFIED"] = "UNVERIFIED"
    canonical_evidence_eligible: Literal[False] = False


def resolve_party_identity(
    party: RawPartyCandidate,
    mappings: tuple[ReviewedOrganizationIdentifier, ...] | list[ReviewedOrganizationIdentifier],
    *,
    organization_type: Literal["PAYER", "PROVIDER"],
    tenant_provider_organization_id: UUID,
) -> PartyIdentityResolution:
    """Resolve only exact qualifier/value pairs in approved tenant-scoped records."""
    expected_role = "PAYER" if organization_type == "PAYER" else "PAYEE"
    base = dict(
        organization_type=organization_type,
        raw_role_candidate=party.role_candidate,
        raw_identifier_qualifier=party.identifier_qualifier,
        raw_identifier=party.identifier_raw,
        mapping_ids=(),
        mapping_sources=(),
        source_segment_ordinal=party.segment_ordinal,
    )
    if party.role_candidate != expected_role:
        return PartyIdentityResolution(
            status="REVIEW_REQUIRED", organization_id=None,
            reason="PARTY_ROLE_NOT_CONFIRMED", **base,
        )
    qualifier = (party.identifier_qualifier or "").strip().upper()
    identifier = (party.identifier_raw or "").strip()
    if not qualifier or not identifier:
        return PartyIdentityResolution(
            status="REVIEW_REQUIRED", organization_id=None,
            reason="QUALIFIED_IDENTIFIER_MISSING", **base,
        )

    matching_identifier = [
        record for record in mappings
        if record.organization_type == organization_type
        and record.identifier_qualifier.strip().upper() == qualifier
        and record.identifier.strip() == identifier
    ]
    tenant_matches = [
        record for record in matching_identifier
        if record.tenant_provider_organization_id == tenant_provider_organization_id
    ]
    if matching_identifier and not tenant_matches:
        return PartyIdentityResolution(
            status="REVIEW_REQUIRED", organization_id=None,
            reason="IDENTIFIER_MAPPED_ONLY_OUTSIDE_TENANT", **base,
        )

    reviewed = [
        record for record in tenant_matches
        if record.review_status == "APPROVED"
        and record.mapping_source.strip()
        and record.reviewed_by
        and record.reviewed_by.strip()
        and record.reviewed_at is not None
        and record.mapping_id.strip()
        and (
            record.mapping_kind == "AUTHORITATIVE"
            or (record.mapping_kind == "ALIAS" and record.review_status == "APPROVED")
        )
    ]
    if tenant_matches and not reviewed:
        return PartyIdentityResolution(
            status="REVIEW_REQUIRED", organization_id=None,
            reason="IDENTIFIER_MAPPING_NOT_REVIEWED", **base,
        )
    if not reviewed:
        return PartyIdentityResolution(
            status="UNMATCHED", organization_id=None,
            reason="NO_REVIEWED_IDENTIFIER_MAPPING", **base,
        )

    organizations = {record.organization_id for record in reviewed}
    ids = tuple(sorted({record.mapping_id for record in reviewed}))
    sources = tuple(sorted({record.mapping_source for record in reviewed}))
    if len(organizations) != 1:
        return PartyIdentityResolution(
            status="AMBIGUOUS", organization_id=None,
            reason="IDENTIFIER_RESOLVES_TO_MULTIPLE_ORGANIZATIONS",
            **{**base, "mapping_ids": ids, "mapping_sources": sources},
        )
    return PartyIdentityResolution(
        status="MATCHED", organization_id=next(iter(organizations)),
        reason="EXACT_REVIEWED_IDENTIFIER_MATCH",
        **{**base, "mapping_ids": ids, "mapping_sources": sources},
    )


def load_reviewed_organization_identifiers(
    db: Session,
    *,
    tenant_provider_organization_id: UUID,
) -> tuple[ReviewedOrganizationIdentifier, ...]:
    """Retrieve reviewed organization identifier records for a tenant.

    Extracts approved and rejected reviewer decisions from persisted audit events
    and resolution records.
    """
    mappings: list[ReviewedOrganizationIdentifier] = []
    seen_keys: set[str] = set()

    # 1. Load from AppAuthAuditEvent
    try:
        stmt = select(AppAuthAuditEvent).where(
            AppAuthAuditEvent.event_type == "REMITTANCE_ASSOCIATION_DECIDED",
            AppAuthAuditEvent.organization_id == tenant_provider_organization_id,
        )
        events = db.scalars(stmt).all()
        for ev in events:
            if ev.organization_id != tenant_provider_organization_id:
                continue
            details = ev.details or {}
            assoc_type = details.get("association_type")
            if assoc_type not in ("PAYER", "PROVIDER"):
                continue

            decision = details.get("decision")
            target_id_str = details.get("target_id")
            qualifier = (
                details.get("raw_identifier_qualifier")
                or details.get("source_provenance", {}).get("raw_identifier_qualifier")
                or details.get("original_proposal", {}).get("raw_identifier_qualifier")
                or ""
            ).strip().upper()
            identifier = (
                details.get("raw_identifier")
                or details.get("source_provenance", {}).get("raw_identifier")
                or details.get("original_proposal", {}).get("raw_identifier")
                or ""
            ).strip()

            if not qualifier or not identifier:
                continue

            unique_key = f"{assoc_type}:{qualifier}:{identifier}:{details.get('decision_id') or ev.event_id}"
            if unique_key in seen_keys:
                continue
            seen_keys.add(unique_key)

            target_org_id = None
            if decision == "APPROVED" and target_id_str:
                try:
                    target_org_id = UUID(target_id_str)
                except ValueError:
                    target_org_id = None

            decided_at = details.get("decided_at")
            if isinstance(decided_at, str):
                try:
                    decided_at_dt = datetime.fromisoformat(decided_at)
                except ValueError:
                    decided_at_dt = ev.occurred_at
            elif isinstance(decided_at, datetime):
                decided_at_dt = decided_at
            else:
                decided_at_dt = ev.occurred_at

            reviewer = details.get("reviewer_email") or (str(ev.user_id) if ev.user_id else "unknown-reviewer")

            if decision == "APPROVED" and target_org_id is not None:
                mappings.append(
                    ReviewedOrganizationIdentifier(
                        mapping_id=str(details.get("decision_id") or ev.event_id),
                        organization_id=target_org_id,
                        organization_type=assoc_type,
                        tenant_provider_organization_id=tenant_provider_organization_id,
                        identifier_qualifier=qualifier,
                        identifier=identifier,
                        mapping_kind="AUTHORITATIVE",
                        review_status="APPROVED",
                        mapping_source="REVIEWER_DECISION",
                        reviewed_by=str(reviewer),
                        reviewed_at=decided_at_dt,
                    )
                )
            elif decision == "REJECTED":
                mappings.append(
                    ReviewedOrganizationIdentifier(
                        mapping_id=str(details.get("decision_id") or ev.event_id),
                        organization_id=UUID(int=0),
                        organization_type=assoc_type,
                        tenant_provider_organization_id=tenant_provider_organization_id,
                        identifier_qualifier=qualifier,
                        identifier=identifier,
                        mapping_kind="AUTHORITATIVE",
                        review_status="REJECTED",
                        mapping_source="REVIEWER_DECISION",
                        reviewed_by=str(reviewer),
                        reviewed_at=decided_at_dt,
                    )
                )
    except Exception:
        pass

    # 2. Also check RemittanceReviewerResolutionRecord
    try:
        res_stmt = select(RemittanceReviewerResolutionRecord)
        resolutions = db.scalars(res_stmt).all()
        for res in resolutions:
            payload = res.resolution_payload or {}
            assoc_type = payload.get("association_type")
            if assoc_type not in ("PAYER", "PROVIDER"):
                continue

            tenant_org_str = payload.get("tenant_provider_organization_id") or payload.get("provider_organization_id")
            if tenant_org_str and str(tenant_org_str) != str(tenant_provider_organization_id):
                continue

            decision = payload.get("decision")
            target_id_str = payload.get("target_id")
            qualifier = (
                payload.get("raw_identifier_qualifier")
                or payload.get("source_provenance", {}).get("raw_identifier_qualifier")
                or payload.get("original_proposal", {}).get("raw_identifier_qualifier")
                or ""
            ).strip().upper()
            identifier = (
                payload.get("raw_identifier")
                or payload.get("source_provenance", {}).get("raw_identifier")
                or payload.get("original_proposal", {}).get("raw_identifier")
                or ""
            ).strip()

            if not qualifier or not identifier:
                continue

            unique_key = f"{assoc_type}:{qualifier}:{identifier}:{res.resolution_id}"
            if unique_key in seen_keys:
                continue
            seen_keys.add(unique_key)

            target_org_id = None
            if decision == "APPROVED" and target_id_str:
                try:
                    target_org_id = UUID(target_id_str)
                except ValueError:
                    target_org_id = None

            if decision == "APPROVED" and target_org_id is not None:
                mappings.append(
                    ReviewedOrganizationIdentifier(
                        mapping_id=str(res.resolution_id),
                        organization_id=target_org_id,
                        organization_type=assoc_type,
                        tenant_provider_organization_id=tenant_provider_organization_id,
                        identifier_qualifier=qualifier,
                        identifier=identifier,
                        mapping_kind="AUTHORITATIVE",
                        review_status="APPROVED",
                        mapping_source="REVIEWER_DECISION",
                        reviewed_by=res.asserted_reviewer_id,
                        reviewed_at=res.created_at,
                    )
                )
            elif decision == "REJECTED":
                mappings.append(
                    ReviewedOrganizationIdentifier(
                        mapping_id=str(res.resolution_id),
                        organization_id=UUID(int=0),
                        organization_type=assoc_type,
                        tenant_provider_organization_id=tenant_provider_organization_id,
                        identifier_qualifier=qualifier,
                        identifier=identifier,
                        mapping_kind="AUTHORITATIVE",
                        review_status="REJECTED",
                        mapping_source="REVIEWER_DECISION",
                        reviewed_by=res.asserted_reviewer_id,
                        reviewed_at=res.created_at,
                    )
                )
    except Exception:
        pass

    return tuple(mappings)

