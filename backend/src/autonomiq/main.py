"""Interactive terminal (CLI) chat mode.

Shares agent wiring with the FastAPI server via ``runtime.build_application_agents``.
Run with ``uv run python -m autonomiq.main``.
"""

from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv

from autonomiq.guardrails import run_input_guardrails, validate_and_sanitize_output
from autonomiq.llm import extract_text_content, get_configured_llm, get_fast_llm
from autonomiq.mcp.postgres_client import open_postgres_session
from autonomiq.runtime import build_application_agents
from autonomiq.tracing import (
    CallbackHandler,
    flush_langfuse,
    propagate_attributes,
)

load_dotenv()


async def run():
    llm = get_configured_llm()
    fast_llm = get_fast_llm()

    async with open_postgres_session() as (_, mcp_tools):
        print("PostgreSQL MCP connected")
        rebuild = os.getenv("REBUILD_VECTORSTORE", "false").lower() == "true"
        _, _, supervisor = build_application_agents(
            llm, mcp_tools, rebuild_rag=rebuild, fast_llm=fast_llm
        )
        print("Multi-Agent System Ready (with Langfuse Tracing)!")
        print("Ask questions or type 'exit' to quit.")
        await chat_loop(supervisor)


async def chat_loop(supervisor):
    while True:
        question = input("\nYou: ").strip()

        if question.lower() in ["exit", "quit"]:
            print("Goodbye!")
            break

        passed, rejection_msg, cleaned_question = run_input_guardrails(question)
        if not passed:
            print(f"\nAssistant:\n{rejection_msg}")
            continue

        try:
            handler = CallbackHandler()
            with propagate_attributes(
                trace_name="cli-turn",
                session_id="cli-interactive-session",
                tags=["cli", "autonomiq"],
            ):
                response = await supervisor.ainvoke(
                    {"messages": [{"role": "user", "content": cleaned_question}]},
                    config={"callbacks": [handler], "run_name": "supervisor-cli"},
                )

            raw_content = extract_text_content(response["messages"][-1].content)
            sanitized_content = validate_and_sanitize_output(raw_content)
            print("\nAssistant:")
            print(sanitized_content)
            flush_langfuse()
        except Exception as error:
            print(f"\nError: {error}")
            flush_langfuse()


if __name__ == "__main__":
    asyncio.run(run())
