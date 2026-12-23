"""External integration management REST endpoints (``/api/v1/integrations``)."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ev_masre_core.api.dependencies import get_db_session
from ev_masre_core.auth.dependencies import get_current_user
from ev_masre_core.auth.rbac import has_permission
from ev_masre_core.auth.schemas import PaginatedResponse
from ev_masre_core.integrations.contracts import ConnectionTestResult, ProviderDescriptor
from ev_masre_core.integrations.registry import ProviderRegistry
from ev_masre_core.integrations.schemas import (
    CredentialRotateRequest,
    IntegrationCreateRequest,
    IntegrationResponse,
    IntegrationUpdateRequest,
)
from ev_masre_core.integrations.service import IntegrationService
from ev_masre_core.persistence.models.identity import User
from ev_masre_core.persistence.models.integrations import Integration
from ev_masre_core.persistence.repositories.base import MAX_PAGE_LIMIT, PaginationParams
from ev_masre_core.persistence.unit_of_work import UnitOfWork
from ev_masre_core.shared.errors import ForbiddenError, NotFoundError

router = APIRouter(prefix="/integrations", tags=["Integrations"])


def _get_registry(request: Request) -> ProviderRegistry:
    return cast(ProviderRegistry, request.app.state.provider_registry)


def _get_service(request: Request) -> IntegrationService:
    return cast(IntegrationService, request.app.state.integration_service)


async def _authorize_workspace_perm(
    uow: UnitOfWork, *, workspace_id: UUID, user: User, permission: str
) -> None:
    found = await uow.workspace_members.get_active_membership(
        workspace_id=workspace_id,
        user_id=user.id,
    )
    if found is None:
        raise NotFoundError("Workspace not found.", details={"entity": "workspace"})
    _, role = found
    if not has_permission(role.name, permission):
        raise ForbiddenError(
            "Insufficient workspace permissions.",
            code="permission_denied",
            details={"required_permission": permission},
        )


async def _load_authorized_integration(
    uow: UnitOfWork,
    *,
    integration_id: UUID,
    user: User,
    permission: str,
) -> Integration:
    integration = await uow.integrations.get_by_id_unchecked(integration_id)
    if integration is None:
        raise NotFoundError("Integration not found.", details={"entity": "integration"})
    found = await uow.workspace_members.get_active_membership(
        workspace_id=integration.workspace_id,
        user_id=user.id,
    )
    if found is None:
        raise NotFoundError("Integration not found.", details={"entity": "integration"})
    _, role = found
    if not has_permission(role.name, permission):
        raise ForbiddenError(
            "Insufficient permissions for this integration.",
            code="permission_denied",
            details={"required_permission": permission},
        )
    return integration


@router.get("/providers", response_model=list[ProviderDescriptor])
async def list_providers(
    _user: User = Depends(get_current_user),  # noqa: B008
    registry: ProviderRegistry = Depends(_get_registry),  # noqa: B008
) -> list[ProviderDescriptor]:
    """List strictly the implemented, read-only connector providers."""
    return registry.list_providers()


@router.post("", response_model=IntegrationResponse, status_code=status.HTTP_201_CREATED)
async def create_integration(
    body: IntegrationCreateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: IntegrationService = Depends(_get_service),  # noqa: B008
) -> IntegrationResponse:
    """Register an external integration with encrypted write-only credentials."""
    uow = UnitOfWork(session)
    await _authorize_workspace_perm(
        uow,
        workspace_id=body.workspace_id,
        user=current_user,
        permission="integration:manage",
    )
    integration = await service.create_integration(
        uow,
        actor=current_user,
        workspace_id=body.workspace_id,
        project_id=body.project_id,
        provider_type=body.provider_type,
        name=body.name,
        endpoint_url=body.endpoint_url,
        config=body.config,
        permissions_scope=body.permissions_scope,
        scoped_resources=body.scoped_resources,
        credentials=body.credentials,
    )
    return IntegrationResponse.model_validate(integration)


@router.get("", response_model=PaginatedResponse[IntegrationResponse])
async def list_integrations(
    workspace_id: UUID = Query(...),  # noqa: B008
    project_id: UUID | None = Query(default=None),  # noqa: B008
    provider_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaginatedResponse[IntegrationResponse]:
    """List integrations scoped strictly to ``workspace_id``."""
    uow = UnitOfWork(session)
    await _authorize_workspace_perm(
        uow,
        workspace_id=workspace_id,
        user=current_user,
        permission="integration:read",
    )
    page = await uow.integrations.list_by_workspace(
        workspace_id=workspace_id,
        project_id=project_id,
        provider_type=provider_type,
        pagination=PaginationParams(limit=limit, offset=offset),
    )
    return PaginatedResponse(
        items=[IntegrationResponse.model_validate(item) for item in page.items],
        limit=page.limit,
        offset=page.offset,
        has_more=page.has_more,
    )


@router.get("/{integration_id}", response_model=IntegrationResponse)
async def get_integration(
    integration_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IntegrationResponse:
    """Retrieve safe metadata for an authorized integration."""
    integration = await _load_authorized_integration(
        UnitOfWork(session),
        integration_id=integration_id,
        user=current_user,
        permission="integration:read",
    )
    return IntegrationResponse.model_validate(integration)


@router.patch("/{integration_id}", response_model=IntegrationResponse)
async def update_integration(
    integration_id: UUID,
    body: IntegrationUpdateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: IntegrationService = Depends(_get_service),  # noqa: B008
) -> IntegrationResponse:
    """Update integration configuration without allowing health-status spoofing."""
    uow = UnitOfWork(session)
    integration = await _load_authorized_integration(
        uow,
        integration_id=integration_id,
        user=current_user,
        permission="integration:manage",
    )
    updated = await service.update_integration(
        uow,
        actor=current_user,
        integration=integration,
        name=body.name,
        endpoint_url=body.endpoint_url,
        is_enabled=body.is_enabled,
        config=body.config,
        permissions_scope=body.permissions_scope,
        scoped_resources=body.scoped_resources,
    )
    return IntegrationResponse.model_validate(updated)


@router.delete("/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_integration(
    integration_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: IntegrationService = Depends(_get_service),  # noqa: B008
) -> None:
    """Archive/disable an integration while preserving historical records."""
    uow = UnitOfWork(session)
    integration = await _load_authorized_integration(
        uow,
        integration_id=integration_id,
        user=current_user,
        permission="integration:manage",
    )
    await service.disable_integration(uow, actor=current_user, integration=integration)


@router.post("/{integration_id}/test", response_model=ConnectionTestResult)
async def test_integration_connection(
    integration_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: IntegrationService = Depends(_get_service),  # noqa: B008
) -> ConnectionTestResult:
    """Run a bounded read-only connection probe and persist normalized result."""
    uow = UnitOfWork(session)
    integration = await _load_authorized_integration(
        uow,
        integration_id=integration_id,
        user=current_user,
        permission="integration:manage",
    )
    return await service.test_connection(uow, actor=current_user, integration=integration)


@router.post("/{integration_id}/rotate-credentials", response_model=IntegrationResponse)
async def rotate_integration_credentials(
    integration_id: UUID,
    body: CredentialRotateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    service: IntegrationService = Depends(_get_service),  # noqa: B008
) -> IntegrationResponse:
    """Replace stored encrypted credentials (does not revoke upstream provider key)."""
    uow = UnitOfWork(session)
    integration = await _load_authorized_integration(
        uow,
        integration_id=integration_id,
        user=current_user,
        permission="integration:manage",
    )
    updated = await service.rotate_credentials(
        uow,
        actor=current_user,
        integration=integration,
        new_credentials=body.credentials,
    )
    return IntegrationResponse.model_validate(updated)


@router.put("/{integration_id}/permissions", response_model=IntegrationResponse)
async def update_integration_permissions(
    integration_id: UUID,
    body: IntegrationUpdateRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> IntegrationResponse:
    """Update scoped permissions on an authorized integration without exposing credentials."""
    uow = UnitOfWork(session)
    integration = await _load_authorized_integration(
        uow,
        integration_id=integration_id,
        user=current_user,
        permission="integration:manage",
    )
    if body.permissions_scope is not None:
        integration.permissions_scope = body.permissions_scope
    if body.scoped_resources is not None:
        integration.scoped_resources = body.scoped_resources
    await session.flush()
    await session.commit()
    return IntegrationResponse.model_validate(integration)
