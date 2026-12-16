"""Shared runtime state and agent wiring.

This module is the single place that knows how to assemble the multi-agent
system. Both the FastAPI server (``server.py``) and the terminal CLI
(``main.py``) use it, so the wiring only lives in one spot.

Keeping mutable process state (``app_state``) here also lets the API routers
read the live LLM / supervisor / MCP tools without importing ``server.py``
(which would create a circular import).
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from langchain_core.tools import BaseTool

from autonomiq.agents.database_agent import build_database_agents
from autonomiq.agents.rag_agent import build_rag_agent
from autonomiq.agents.supervisor import build_supervisor
from autonomiq.cache import cache_manager

# Live objects created during application startup. Routers read from this dict.
app_state: Dict[str, Any] = {
    "llm": None,
    "fast_llm": None,
    "supervisor": None,
    "mcp_client": None,
    "mcp_tools": None,
    "database_tools": None,
    "rag_tool": None,
}

# Serializes index rebuilds triggered by document uploads.
rebuild_lock = asyncio.Lock()


def build_application_agents(
    llm: Any,
    mcp_tools: List[BaseTool],
    rebuild_rag: bool = False,
    fast_llm: Any = None,
) -> Tuple[List[BaseTool], BaseTool, Any]:
    """Builds the database tools, RAG tool, and supervisor.

    ``fast_llm`` (when provided) is used for the intermediate SQL-generation
    step; the supervisor and RAG agent keep the primary model.

    Returns:
        ``(database_tools, rag_tool, supervisor)`` ready to serve requests.
    """
    database_tools = build_database_agents(fast_llm or llm, mcp_tools)
    rag_tool = build_rag_agent(llm, rebuild=rebuild_rag)
    supervisor = build_supervisor(llm, database_tools + [rag_tool])
    return database_tools, rag_tool, supervisor


def _rebuild_supervisor_sync() -> None:
    """Synchronous core for rebuilding the vector index and supervisor."""
    llm = app_state["llm"]
    database_tools = app_state["database_tools"]
    if not llm or not database_tools:
        return

    # Invalidate stale RAG search and full-response caches when documents are
    # modified or re-indexed.
    cache_manager.invalidate_rag_cache()
    cache_manager.invalidate_response_cache()

    rag_tool = build_rag_agent(llm, rebuild=True)
    app_state["rag_tool"] = rag_tool
    app_state["supervisor"] = build_supervisor(llm, database_tools + [rag_tool])


async def rebuild_supervisor() -> None:
    """Rebuilds the RAG tool and supervisor in a worker thread.

    Runs off the event loop so indexing a large upload does not block other
    in-flight requests.
    """
    async with rebuild_lock:
        await asyncio.to_thread(_rebuild_supervisor_sync)
