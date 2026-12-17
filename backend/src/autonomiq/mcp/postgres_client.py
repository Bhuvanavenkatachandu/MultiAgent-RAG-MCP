
import asyncio
import os
import shutil
from pathlib import Path
from contextlib import asynccontextmanager
from typing import AsyncIterator, List, Tuple
from dotenv import load_dotenv
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools


load_dotenv()


def _mcp_server_command() -> tuple[str, list[str]]:
    """Prefer a pre-installed mcp-postgres-server (no network at boot).

    Install at build time with `npm install --no-save mcp-postgres-server` in backend/;
    otherwise fall back to `npx -y`, which downloads the package on every cold start.
    The package's bin is named `mcp-postgres` and its entrypoint is build/index.js.
    """
    backend_root = Path(__file__).resolve().parents[3]
    override = os.getenv("MCP_POSTGRES_BIN")
    if override and Path(override).exists():
        return override, []
    entry = backend_root / "node_modules" / "mcp-postgres-server" / "build" / "index.js"
    node = shutil.which("node")
    if node and entry.exists():
        return node, [str(entry)]
    for c in (
        str(backend_root / "node_modules" / ".bin" / "mcp-postgres"),
        shutil.which("mcp-postgres"),
    ):
        if c and Path(c).exists():
            return c, []
    return "npx", ["-y", "mcp-postgres-server"]


def create_mcp_client() -> MultiServerMCPClient:

    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise ValueError("DATABASE_URL is missing from .env")

    # Filter out Render-specific internal bash variables that corrupt node subprocesses
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("RENDER_") and "${" not in v
    }
    clean_env["DATABASE_URL"] = database_url
    clean_env["PG_ALLOW_WRITE"] = os.getenv("PG_ALLOW_WRITE", "false")

    command, args = _mcp_server_command()
    print(f"PostgreSQL MCP command: {command} {' '.join(args)}", flush=True)
    client = MultiServerMCPClient(
        {
            "postgres": {
                "command": command,
                "args": args,
                "transport": "stdio",
                "env": clean_env
            }
        }
    )

    return client


@asynccontextmanager
async def open_postgres_session(
    client: MultiServerMCPClient | None = None,
    startup_timeout: float | None = None,
) -> AsyncIterator[Tuple[MultiServerMCPClient, List[BaseTool]]]:
    """Manages a persistent MCP session across application lifespan to avoid process restart overhead."""
    if startup_timeout is None:
        startup_timeout = float(os.getenv("MCP_STARTUP_TIMEOUT", "60"))

    if client is None:
        print("Creating PostgreSQL MCP client (npx -y mcp-postgres-server)...", flush=True)
        client = create_mcp_client()

    print(
        f"Starting PostgreSQL MCP session and waiting for handshake (timeout={startup_timeout}s)...",
        flush=True,
    )
    session_cm = client.session("postgres")
    session_entered = False
    try:
        async with asyncio.timeout(startup_timeout):
            session = await session_cm.__aenter__()
            session_entered = True
            print("PostgreSQL MCP session handshake complete; loading MCP tools...", flush=True)
            tools = await load_mcp_tools(session)
    except TimeoutError as exc:
        print(
            f"ERROR: PostgreSQL MCP startup timed out after {startup_timeout}s "
            "(npx mcp-postgres-server failed to start or complete handshake).",
            flush=True,
        )
        if session_entered:
            await session_cm.__aexit__(type(exc), exc, exc.__traceback__)
        raise RuntimeError(
            f"PostgreSQL MCP startup timed out after {startup_timeout}s"
        ) from exc
    except BaseException as exc:
        print(f"ERROR: PostgreSQL MCP startup failed: {exc}", flush=True)
        if session_entered:
            await session_cm.__aexit__(type(exc), exc, exc.__traceback__)
        raise

    if not tools:
        await session_cm.__aexit__(None, None, None)
        raise RuntimeError("No PostgreSQL MCP tools found")

    print("\nPostgreSQL MCP tools (persistent session):", flush=True)
    for tool in tools:
        print(f"- {tool.name}", flush=True)

    try:
        yield client, tools
    finally:
        print("Closing PostgreSQL MCP session...", flush=True)
        await session_cm.__aexit__(None, None, None)
