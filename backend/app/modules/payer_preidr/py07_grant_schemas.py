"""Grant commands carry recipients, never the authenticated administrator."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictStr, field_validator

from .py07_api_schemas import APIModel
from .agents.py07_eligibility_pathway.review_schemas import Digest


class GrantProvision(APIModel):
    subject_reference: StrictStr = Field(min_length=1,max_length=180)
    permission: StrictStr = Field(min_length=1,max_length=60)
    role: Literal["ASSESSOR","REVIEWER","SUPERVISOR"]
    policy_reference: StrictStr = Field(min_length=1,max_length=180)
    rationale: StrictStr = Field(min_length=1,max_length=1000)
    valid_until: datetime
    expected_digest: Digest | None = None

    @field_validator("valid_until")
    @classmethod
    def aware(cls,value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timezone required")
        return value


class GrantRevoke(APIModel):
    subject_reference: StrictStr = Field(min_length=1,max_length=180)
    permission: StrictStr = Field(min_length=1,max_length=60)
    policy_reference: StrictStr = Field(min_length=1,max_length=180)
    rationale: StrictStr = Field(min_length=1,max_length=1000)
    expected_digest: Digest


class GrantView(APIModel):
    dispute_id: UUID
    subject_reference: str
    permission: str
    role: str
    policy_reference: str
    valid_until: datetime
    active: bool
    revision: int
    digest: str


class VerifiedGrantRecipient(APIModel):
    """Only a trusted server-installed identity-directory verifier supplies this."""
    model_config = {"extra":"forbid","frozen":True}
    subject_reference: str
    issuer: str
    active: bool
    verified_at: datetime
    valid_until: datetime
