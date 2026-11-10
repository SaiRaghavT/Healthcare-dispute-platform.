import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.core.database import get_db_connection


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["Tenant Administration"])


class MembershipRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=255)
    role: Literal["DISPUTE_ANALYST", "REVIEWER", "READ_ONLY_AUDITOR"]


@router.post("/memberships", status_code=201)
async def provision_membership(
    payload: MembershipRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.TENANT_ADMIN)),
):
    """Grant a non-administrator role to an identity within the caller's tenant."""
    connection = None
    try:
        connection = get_db_connection()
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO organization_memberships (
                        issuer, subject, organization_id, role, active
                    )
                    VALUES (%s, %s, %s, %s, TRUE)
                    ON CONFLICT (issuer, subject, organization_id)
                    DO UPDATE SET role = EXCLUDED.role,
                                  active = TRUE,
                                  updated_at = CURRENT_TIMESTAMP
                    WHERE organization_memberships.role <> 'PAYER_ADMINISTRATOR'
                    """,
                    (
                        actor.issuer,
                        payload.subject,
                        actor.organization_id,
                        payload.role,
                    ),
                )
                if cursor.rowcount == 0:
                    raise HTTPException(
                        status_code=409,
                        detail="Administrator memberships cannot be changed through this endpoint.",
                    )
    except (PsycopgError, RuntimeError):
        logger.error("Tenant membership provisioning failed.")
        raise HTTPException(
            status_code=503,
            detail="Tenant membership could not be updated.",
        ) from None
    finally:
        if connection is not None:
            connection.close()
    return {"success": True}
