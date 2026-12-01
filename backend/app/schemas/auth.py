"""Auth and user API contracts."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _clean_name(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("must not be blank")
    return value


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    display_name: str
    is_admin: bool
    created_at: datetime


class RegisterIn(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=100)

    _name = field_validator("display_name")(_clean_name)


class LoginIn(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type label, not a secret
    expires_in: int


class LoginOut(TokenOut):
    user: UserOut


class SessionOut(BaseModel):
    id: uuid.UUID = Field(description="Session (refresh-token family) id")
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    user_agent: str | None
    ip: str | None
    current: bool


class UserUpdateIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)

    _name = field_validator("display_name")(_clean_name)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)
