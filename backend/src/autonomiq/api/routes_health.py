"""Health and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from autonomiq.runtime import app_state

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health_check():
    """Reports whether the MCP connection and supervisor agent are ready."""
    return {
        "status": "healthy",
        "mcp_connected": app_state["mcp_tools"] is not None,
        "supervisor_ready": app_state["supervisor"] is not None,
    }
