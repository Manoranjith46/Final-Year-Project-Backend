"""Pydantic request and response schemas for auth, workspaces, and projects."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    """Public registration intake (cannot specify roles or workspaces)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=512)
    full_name: str = Field(..., min_length=1, max_length=200)


class LoginRequest(BaseModel):
    """Credential login request."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=512)


class PasswordResetRequestBody(BaseModel):
    """Initiates password recovery without leaking account existence."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=320)


class PasswordResetConfirmBody(BaseModel):
    """Consumes a single-use reset token and sets a new password."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    token: str = Field(..., min_length=16, max_length=512)
    new_password: str = Field(..., min_length=1, max_length=512)


class UserResponse(BaseModel):
    """Safe user profile response (never includes password_hash)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    email: str
    full_name: str
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    """Access token response (refresh token is delivered solely via HttpOnly cookie)."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_at: datetime
    user: UserResponse


class MessageResponse(BaseModel):
    """Generic safe confirmation message."""

    model_config = ConfigDict(extra="forbid")

    message: str


class WorkspaceCreateRequest(BaseModel):
    """Create a new workspace (creator becomes ``admin``)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    slug: str = Field(..., min_length=2, max_length=100, pattern=r"^[a-z0-9][a-z0-9\-]*$")
    name: str = Field(..., min_length=1, max_length=200)


class WorkspaceUpdateRequest(BaseModel):
    """Update workspace metadata."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)


class WorkspaceResponse(BaseModel):
    """Workspace response representation."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    slug: str
    name: str
    status: str
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberAddRequest(BaseModel):
    """Add an existing user to a workspace with an authorized role."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=320)
    role_name: str = Field(..., min_length=1, max_length=64)


class WorkspaceMemberUpdateRequest(BaseModel):
    """Update a workspace member's role."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role_name: str = Field(..., min_length=1, max_length=64)


class WorkspaceMemberResponse(BaseModel):
    """Workspace member detail response."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    workspace_id: UUID
    user_id: UUID
    email: str
    full_name: str
    role_name: str
    status: str
    joined_at: datetime | None


class ProjectCreateRequest(BaseModel):
    """Create a project inside a workspace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    slug: str = Field(..., min_length=2, max_length=100, pattern=r"^[a-z0-9][a-z0-9\-]*$")
    name: str = Field(..., min_length=1, max_length=200)
    environment: str = Field(default="development", min_length=1, max_length=64)
    default_config: dict[str, Any] = Field(default_factory=dict)


class ProjectUpdateRequest(BaseModel):
    """Update project metadata (cannot move between workspaces)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    environment: str | None = Field(default=None, min_length=1, max_length=64)
    default_config: dict[str, Any] | None = None


class ProjectResponse(BaseModel):
    """Project response representation."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    workspace_id: UUID
    slug: str
    name: str
    environment: str
    default_config: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class PaginatedResponse[ItemT](BaseModel):
    """Generic bounded paginated response container."""

    model_config = ConfigDict(extra="forbid")

    items: list[ItemT]
    limit: int
    offset: int
    has_more: bool
