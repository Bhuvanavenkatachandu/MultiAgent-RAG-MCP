"""FastAPI application entry point.

The app is intentionally thin: lifespan boot lives here, while endpoints live
in ``api/routes_*.py`` and shared state/wiring lives in ``runtime.py``.
Run with ``uvicorn autonomiq.server:app``.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from autonomiq.api.routes_chat import router as chat_router
from autonomiq.api.routes_documents import router as documents_router
from autonomiq.api.routes_health import router as health_router
from autonomiq.llm import get_configured_llm, get_fast_llm
from autonomiq.mcp.postgres_client import open_postgres_session
from autonomiq.rag.embeddings import _configure_huggingface_auth
from autonomiq.runtime import app_state, build_application_agents
from autonomiq.tracing import flush_langfuse, get_client

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Boots the LLM, MCP session, specialist agents, and supervisor."""
    # 0. Configure Hugging Face Hub authentication.
    print("[startup] Step 0/5: Configuring Hugging Face Hub authentication...", flush=True)
    _configure_huggingface_auth()
    print("[startup] Step 0/5: Hugging Face Hub authentication configured.", flush=True)

    # Verify Langfuse connectivity if configured.
    print("[startup] Step 1/5: Checking Langfuse connectivity...", flush=True)
    try:
        langfuse_client = get_client()
        if langfuse_client.auth_check():
            print("[startup] Step 1/5: Langfuse client authenticated successfully.", flush=True)
        else:
            print("[startup] Step 1/5: Warning: Langfuse client authentication check returned False.", flush=True)
    except Exception as e:
        print(f"[startup] Step 1/5: Warning: Langfuse auth check failed: {e}", flush=True)

    # 1. Initialize the LLM (Groq primary with optional Gemini automatic fallback).
    print("[startup] Step 2/5: Initializing configured LLM...", flush=True)
    llm = get_configured_llm()
    app_state["llm"] = llm
    fast_llm = get_fast_llm()
    app_state["fast_llm"] = fast_llm
    print("[startup] Step 2/5: LLM initialized.", flush=True)

    # Warm the provider connection (DNS/TLS handshake) so the first user turn
    # does not pay that one-time cost. Best-effort and time-bounded.
    if os.getenv("WARM_LLM_ON_STARTUP", "true").lower() in ("1", "true", "yes"):
        try:
            warm_llm = fast_llm or llm
            try:
                warm_call = warm_llm.bind(max_tokens=16)
            except Exception:
                warm_call = warm_llm
            await asyncio.wait_for(warm_call.ainvoke("ping"), timeout=10)
            print("[startup] LLM connection warmed.", flush=True)
        except Exception as e:
            print(f"[startup] Warning: LLM warm-up failed: {e}", flush=True)

    # 2. Connect PostgreSQL MCP with a persistent session across the lifespan.
    print("[startup] Step 3/5: Opening PostgreSQL MCP session...", flush=True)
    try:
        async with open_postgres_session() as (client, mcp_tools):
            app_state["mcp_client"] = client
            app_state["mcp_tools"] = mcp_tools
            print("[startup] Step 3/5: PostgreSQL MCP session ready.", flush=True)

            # 3. Build specialist agents.
            print("[startup] Step 4/5: Building database and RAG specialist agents...", flush=True)
            database_tools, rag_tool, supervisor = build_application_agents(
                llm, mcp_tools, rebuild_rag=False, fast_llm=fast_llm
            )
            app_state["database_tools"] = database_tools
            app_state["rag_tool"] = rag_tool
            print("[startup] Step 4/5: Specialist agents built.", flush=True)

            # Warm the live schema cache so the first user query skips MCP introspection.
            schema_tool = next((t for t in database_tools if t.name == "ask_schema_agent"), None)
            if schema_tool:
                try:
                    await asyncio.wait_for(
                        schema_tool.ainvoke({"question": "List all tables"}), timeout=20
                    )
                    print("[startup] Schema metadata warmed.", flush=True)
                except Exception as e:
                    print(f"[startup] Warning: schema warm-up failed: {e}", flush=True)

            # 4. Build supervisor.
            print("[startup] Step 5/5: Building supervisor agent...", flush=True)
            app_state["supervisor"] = supervisor
            print("[startup] Step 5/5: Supervisor agent built.", flush=True)

            print(
                "AutonomIQ backend initialized with supervisor & persistent PostgreSQL MCP session",
                flush=True,
            )
            try:
                yield
            finally:
                print("[shutdown] Flushing Langfuse and cleaning up...", flush=True)
                flush_langfuse()
    except Exception as e:
        print(f"[startup] FATAL: Application startup failed: {e}", flush=True)
        raise


app = FastAPI(title="AutonomIQ API", lifespan=lifespan)

# Auth is token-based (no cookies), so credentialed CORS is unnecessary.
# A wildcard origin with allow_credentials=True is an invalid combination.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Endpoints (paths are defined on each router under /api).
app.include_router(health_router)
app.include_router(documents_router)
app.include_router(chat_router)


def start():
    """Console-script entry point used by ``uv run mcp-server``."""
    import uvicorn

    port = int(os.getenv("PORT", "8001"))
    uvicorn.run("autonomiq.server:app", host="0.0.0.0", port=port, reload=False)


if __name__ == "__main__":
    start()
