"""Authenticated provider organization context for D2 API routes."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, get_current_principal
from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)


@dataclass(frozen=True, slots=True)
class ProviderContext:
    organization_id: UUID
    user_id: UUID


def require_active_dispute_party(*, dispute_id: UUID, organization_id: UUID) -> None:
    """Enforce existing dispute existence and active-party access rules."""
    from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
        DocumentRepository,
    )

    repository = DocumentRepository()
    if not repository.dispute_exists(str(dispute_id)):
        raise HTTPException(status_code=404, detail="Dispute not found.")
    if not repository.is_active_dispute_party(
        dispute_id=str(dispute_id),
        organization_id=str(organization_id),
    ):
        raise HTTPException(
            status_code=403,
            detail="Organization is not an active party to this dispute.",
        )


def get_provider_context(
    organization_id: UUID | None = Header(default=None, alias="X-Provider-Organization-ID"),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ProviderContext:
    """Resolve a provider org from active membership, never from request data.

    A caller with exactly one active provider membership remains compatible
    with older requests that did not send the organization context header.
    """
    statement = (
        select(user_organization.c.organization_id)
        .select_from(
            user_organization.join(
                organization_role,
                user_organization.c.role_id == organization_role.c.role_id,
            )
        )
        .where(
            user_organization.c.user_id == principal.user_id,
            user_organization.c.is_active.is_(True),
            user_organization.c.organization_type == "PROVIDER",
            organization_role.c.organization_type == "PROVIDER",
        )
    )
    if organization_id is not None:
        statement = statement.where(
            user_organization.c.organization_id == organization_id
        )
    memberships = list(dict.fromkeys(db.execute(statement).scalars().all()))

    if not memberships:
        raise HTTPException(status_code=403, detail="Active provider organization membership is required.")
    if len(memberships) != 1:
        raise HTTPException(
            status_code=400,
            detail="X-Provider-Organization-ID is required when multiple provider organizations are available.",
        )

    return ProviderContext(organization_id=memberships[0], user_id=principal.user_id)
