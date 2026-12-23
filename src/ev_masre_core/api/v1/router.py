"""Aggregator router for the ``/api/v1`` public API surface."""

from fastapi import APIRouter

from ev_masre_core.api.v1.agents import router as agents_router
from ev_masre_core.api.v1.approvals import router as approvals_router
from ev_masre_core.api.v1.audit import router as audit_router
from ev_masre_core.api.v1.auth import router as auth_router
from ev_masre_core.api.v1.dashboard import router as dashboard_router
from ev_masre_core.api.v1.incidents import router as incidents_router
from ev_masre_core.api.v1.integrations import router as integrations_router
from ev_masre_core.api.v1.investigations import router as investigations_router
from ev_masre_core.api.v1.policies import router as policies_router
from ev_masre_core.api.v1.projects import router as projects_router
from ev_masre_core.api.v1.remediations import router as remediations_router
from ev_masre_core.api.v1.reports import router as reports_router
from ev_masre_core.api.v1.system import router as system_router
from ev_masre_core.api.v1.telemetry import router as telemetry_router
from ev_masre_core.api.v1.watches import router as watches_router
from ev_masre_core.api.v1.workspaces import router as workspaces_router
from ev_masre_core.api.v1.ws import router as ws_router

api_v1_router = APIRouter()
api_v1_router.include_router(system_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(workspaces_router)
api_v1_router.include_router(projects_router)
api_v1_router.include_router(integrations_router)
api_v1_router.include_router(watches_router)
api_v1_router.include_router(telemetry_router)
api_v1_router.include_router(incidents_router)
api_v1_router.include_router(investigations_router)
api_v1_router.include_router(agents_router)
api_v1_router.include_router(policies_router)
api_v1_router.include_router(approvals_router)
api_v1_router.include_router(remediations_router)
api_v1_router.include_router(reports_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(ws_router)

__all__ = ["api_v1_router"]
