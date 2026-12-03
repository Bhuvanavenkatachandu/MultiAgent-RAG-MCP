import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcp_using_langchain.mcp.postgres_client import open_postgres_session


@pytest.mark.asyncio
async def test_open_postgres_session_times_out_on_hanging_handshake():
    """Verify open_postgres_session raises RuntimeError when MCP handshake hangs."""
    @asynccontextmanager
    async def hanging_session(_name: str):
        await asyncio.sleep(5)
        yield MagicMock()

    mock_client = MagicMock()
    mock_client.session = hanging_session

    with pytest.raises(RuntimeError, match="PostgreSQL MCP startup timed out"):
        async with open_postgres_session(client=mock_client, startup_timeout=0.05):
            pass


@pytest.mark.asyncio
async def test_open_postgres_session_succeeds_and_closes():
    """Verify open_postgres_session yields tools and exits session cleanly."""
    mock_session = MagicMock()
    exited = False

    @asynccontextmanager
    async def ok_session(_name: str):
        nonlocal exited
        try:
            yield mock_session
        finally:
            exited = True

    mock_client = MagicMock()
    mock_client.session = ok_session

    fake_tool = MagicMock()
    fake_tool.name = "query"

    with patch(
        "mcp_using_langchain.mcp.postgres_client.load_mcp_tools",
        new=AsyncMock(return_value=[fake_tool]),
    ):
        async with open_postgres_session(client=mock_client, startup_timeout=1.0) as (
            client,
            tools,
        ):
            assert client is mock_client
            assert tools == [fake_tool]
            assert not exited

    assert exited
