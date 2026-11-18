from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or any(character.isspace() for character in value):
            raise ValueError("Enter a valid email address.")
        local, domain = value.split("@")
        if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Enter a valid email address.")
        return value


class AuthUserResponse(BaseModel):
    user_id: UUID
    email: str
    display_name: str
    roles: list[str]
    permissions: list[str]


class LoginResponse(BaseModel):
    expires_in: int
    user: AuthUserResponse


class CurrentUserResponse(AuthUserResponse):
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
