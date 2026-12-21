"""ASGI entry point for running EV-MASRE Core Backend via Uvicorn."""

from __future__ import annotations

from fastapi import FastAPI

from ev_masre_core.app import create_app


def get_asgi_app() -> FastAPI:
    """Create the FastAPI ASGI application on demand."""
    return create_app()
