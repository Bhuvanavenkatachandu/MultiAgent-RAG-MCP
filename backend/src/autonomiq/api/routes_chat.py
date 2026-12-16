"""Chat endpoints (JSON and Server-Sent Events streaming)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import List

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from autonomiq.api.schemas import ChatRequest, ChatResponse
from autonomiq.cache import cache_manager
from autonomiq.guardrails import (
    OutputGuardrailViolation,
    StreamingGuardrailBuffer,
    check_output_safety,
    run_input_guardrails,
    validate_and_sanitize_output,
)
from autonomiq.llm import extract_text_content
from autonomiq.runtime import app_state
from autonomiq.tracing import (
    CallbackHandler,
    flush_langfuse,
    get_client,
    observe,
    propagate_attributes,
)

router = APIRouter(prefix="/api", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

# How often to poll the client socket for disconnects while streaming.
DISCONNECT_CHECK_INTERVAL_SECONDS = 0.25


def _sse(payload: dict) -> str:
    """Formats one SSE data frame."""
    return f"data: {json.dumps(payload)}\n\n"


def _done_frames() -> List[str]:
    """Terminal frames that close a stream cleanly."""
    return [_sse({"type": "done"}), "data: [DONE]\n\n"]


def _error_frames(message: str) -> List[str]:
    """An error frame followed by the stream terminators."""
    return [_sse({"type": "error", "message": message}), *_done_frames()]


def _flush_langfuse_async() -> None:
    """Flushes tracing in the background so it never blocks the response."""
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, flush_langfuse)
    except RuntimeError:
        flush_langfuse()


def _build_messages(request: ChatRequest, user_content: str) -> List[dict]:
    """Combines prior conversation history with the new user message.

    Only the most recent ``CHAT_HISTORY_MAX_MESSAGES`` turns are kept; older
    context adds prefill latency without improving most answers.
    """
    messages: List[dict] = []
    if request.history:
        try:
            max_messages = int(os.getenv("CHAT_HISTORY_MAX_MESSAGES", "8"))
        except ValueError:
            max_messages = 8
        history = request.history[-max_messages:] if max_messages > 0 else []
        for item in history:
            messages.append({"role": item.role, "content": item.content})
    messages.append({"role": "user", "content": user_content})
    return messages


def _response_cache_key(messages: List[dict]) -> str:
    """Stable key for the exact conversation prefix that produced an answer."""
    return "\n".join(f"{m['role']}:{m['content']}" for m in messages)


@router.post("/chat/stream")
async def chat_stream(request: ChatRequest, raw_request: Request):
    """Streams the supervisor's answer token-by-token over SSE."""
    # Execute layered input guardrails before invoking the supervisor.
    passed, rejection_msg, cleaned_query = run_input_guardrails(request.message)
    if not passed:

        async def rejection_generator():
            yield _sse({"type": "status", "message": "Evaluating request..."})
            yield _sse(
                {
                    "type": "token",
                    "content": rejection_msg or "Request rejected by system guardrails.",
                }
            )
            for frame in _done_frames():
                yield frame

        return StreamingResponse(rejection_generator(), media_type="text/event-stream", headers=SSE_HEADERS)

    supervisor = app_state["supervisor"]
    if not supervisor:
        raise HTTPException(status_code=503, detail="Supervisor not initialized")

    session_id = request.session_id or "web-session-default"
    user_id = request.user_id or "web-user"
    tags = ["chat-stream", "autonomiq"] + (request.tags or [])
    messages = _build_messages(request, cleaned_query)

    async def event_generator():
        langfuse = get_client()
        with langfuse.start_as_current_observation(
            name="chat-stream-turn",
            as_type="agent",
        ) as stream_span:
            stream_span.update(input={"user_message": request.message})
            with propagate_attributes(
                trace_name="chat-stream-turn",
                session_id=session_id,
                user_id=user_id,
                tags=tags,
            ):
                handler = CallbackHandler()
                buffer_manager = StreamingGuardrailBuffer(
                    min_chunk_size=20,
                    max_chunk_size=90,
                    overlap_size=32,
                )
                tokens_streamed_count = 0
                fallback_final_content = ""
                accumulated_tokens: List[str] = []
                violation_detected = False
                client_disconnected = False
                last_disconnect_check = 0.0

                try:
                    yield _sse({"type": "status", "message": "Processing question..."})

                    # Repeat-question fast path: stream a previously generated and
                    # guardrail-approved answer without invoking any LLM or MCP tool.
                    cache_key = _response_cache_key(messages)
                    cached_answer = cache_manager.get_response(cache_key)
                    if cached_answer:
                        yield _sse({"type": "status", "message": "Serving cached response..."})
                        for offset in range(0, len(cached_answer), 80):
                            yield _sse(
                                {
                                    "type": "token",
                                    "content": cached_answer[offset : offset + 80],
                                }
                            )
                        stream_span.update(
                            output={"assistant_response": cached_answer, "cache_hit": True}
                        )
                        for frame in _done_frames():
                            yield frame
                        _flush_langfuse_async()
                        return

                    async for event in supervisor.astream_events(
                        {"messages": messages},
                        version="v2",
                        config={"callbacks": [handler], "run_name": "supervisor-stream-agent"},
                    ):
                        # Poll for client disconnection at most every 250 ms so we
                        # do not await the socket check on every streamed event.
                        now = time.monotonic()
                        if now - last_disconnect_check >= DISCONNECT_CHECK_INTERVAL_SECONDS:
                            last_disconnect_check = now
                            if await raw_request.is_disconnected():
                                client_disconnected = True
                                break

                        kind = event.get("event")
                        if kind == "on_tool_start":
                            name = event.get("name", "")
                            if "query" in name or "database" in name:
                                status_text = "Querying PostgreSQL database..."
                            elif "analytics" in name:
                                status_text = "Computing analytics on database..."
                            elif "rag" in name or "knowledge" in name:
                                status_text = "Searching knowledge base documents..."
                            elif "schema" in name:
                                status_text = "Inspecting database schema..."
                            else:
                                status_text = "Executing specialist tool..."
                            yield _sse({"type": "status", "message": status_text})
                        elif kind == "on_tool_end":
                            yield _sse({"type": "status", "message": "Synthesizing response..."})
                        elif kind == "on_chain_end":
                            out = event.get("data", {}).get("output")
                            if isinstance(out, dict) and "messages" in out and out["messages"]:
                                last_msg = out["messages"][-1]
                                if hasattr(last_msg, "content") and last_msg.content:
                                    fallback_final_content = extract_text_content(last_msg.content)
                        elif kind == "on_chat_model_stream":
                            # Stream tokens from the supervisor agent node speaking to the user.
                            node = event.get("metadata", {}).get("langgraph_node")
                            if node == "agent":
                                chunk = event.get("data", {}).get("chunk")
                                if chunk and hasattr(chunk, "content") and chunk.content:
                                    if not getattr(chunk, "tool_calls", None) and not getattr(chunk, "tool_call_chunks", None):
                                        token_str = extract_text_content(chunk.content)
                                        if not token_str:
                                            continue
                                        try:
                                            ready_chunks = buffer_manager.add_token(token_str)
                                            for ready_chunk in ready_chunks:
                                                tokens_streamed_count += 1
                                                accumulated_tokens.append(ready_chunk)
                                                yield _sse({"type": "token", "content": ready_chunk})
                                        except OutputGuardrailViolation as violation:
                                            violation_detected = True
                                            buffer_manager.clear()
                                            stream_span.update(
                                                level="ERROR",
                                                status_message=f"Output Guardrail Violation: {violation.reason}",
                                                output={"guardrail_violation": violation.reason},
                                            )
                                            for frame in _error_frames(violation.message):
                                                yield frame
                                            break

                    # If the client left or a guardrail tripped, stop without
                    # flushing unvalidated text.
                    if client_disconnected or violation_detected:
                        _flush_langfuse_async()
                        return

                    # Validate and flush any remaining buffered text.
                    try:
                        remaining_chunks = buffer_manager.flush()
                        for remaining_chunk in remaining_chunks:
                            tokens_streamed_count += 1
                            accumulated_tokens.append(remaining_chunk)
                            yield _sse({"type": "token", "content": remaining_chunk})
                    except OutputGuardrailViolation as violation:
                        violation_detected = True
                        buffer_manager.clear()
                        stream_span.update(
                            level="ERROR",
                            status_message=f"Output Guardrail Violation on flush: {violation.reason}",
                            output={"guardrail_violation": violation.reason},
                        )
                        for frame in _error_frames(violation.message):
                            yield frame
                        _flush_langfuse_async()
                        return

                    # Guaranteed delivery: if token streaming was bypassed or empty,
                    # validate and deliver the fallback content.
                    if tokens_streamed_count == 0 and fallback_final_content:
                        validation = check_output_safety(fallback_final_content)
                        if not validation.is_safe:
                            stream_span.update(
                                level="ERROR",
                                status_message=f"Output Guardrail Violation on fallback: {validation.reason}",
                                output={"guardrail_violation": validation.reason},
                            )
                            for frame in _error_frames(
                                validation.rejection_message
                                or "Output blocked by system guardrails."
                            ):
                                yield frame
                            _flush_langfuse_async()
                            return

                        safe_fallback = validation.sanitized_text or fallback_final_content
                        accumulated_tokens.append(safe_fallback)
                        yield _sse({"type": "token", "content": safe_fallback})

                    final_response = "".join(accumulated_tokens)
                    if final_response and tokens_streamed_count > 0 and not violation_detected:
                        cache_manager.set_response(cache_key, final_response)
                    stream_span.update(output={"assistant_response": final_response})
                    for frame in _done_frames():
                        yield frame
                    _flush_langfuse_async()
                except asyncio.CancelledError:
                    # Client aborted the request during generation.
                    _flush_langfuse_async()
                    return
                except Exception as e:
                    stream_span.update(
                        level="ERROR",
                        status_message=str(e),
                        output={"error": str(e)},
                    )
                    _flush_langfuse_async()
                    yield _sse({"type": "token", "content": f"⚠️ Error: {str(e)}"})
                    for frame in _error_frames(str(e)):
                        yield frame

    return StreamingResponse(event_generator(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/chat", response_model=ChatResponse)
@observe(name="chat-turn", as_type="agent", capture_input=False, capture_output=False)
async def chat(request: ChatRequest):
    """Returns the supervisor's answer as a single JSON response."""
    passed, rejection_msg, cleaned_query = run_input_guardrails(request.message)
    if not passed:
        langfuse = get_client()
        langfuse.update_current_span(output={"guardrail_rejection": rejection_msg})
        _flush_langfuse_async()
        return ChatResponse(
            response=rejection_msg or "Request rejected by system guardrails.",
            role="assistant",
        )

    supervisor = app_state["supervisor"]
    if not supervisor:
        raise HTTPException(status_code=503, detail="Supervisor not initialized")

    session_id = request.session_id or "web-session-default"
    user_id = request.user_id or "web-user"
    tags = ["chat-json", "autonomiq"] + (request.tags or [])

    langfuse = get_client()
    langfuse.update_current_span(input={"user_message": cleaned_query})
    messages = _build_messages(request, cleaned_query)

    cache_key = _response_cache_key(messages)
    cached_answer = cache_manager.get_response(cache_key)
    if cached_answer:
        langfuse.update_current_span(
            output={"assistant_response": cached_answer, "cache_hit": True}
        )
        _flush_langfuse_async()
        return ChatResponse(response=cached_answer, role="assistant")

    try:
        with propagate_attributes(
            trace_name="chat-turn",
            session_id=session_id,
            user_id=user_id,
            tags=tags,
        ):
            handler = CallbackHandler()
            result = await supervisor.ainvoke(
                {"messages": messages},
                config={"callbacks": [handler], "run_name": "supervisor-agent"},
            )
            content = extract_text_content(result["messages"][-1].content)
            sanitized_content = validate_and_sanitize_output(content)
            if sanitized_content:
                cache_manager.set_response(cache_key, sanitized_content)
            langfuse.update_current_span(output={"assistant_response": sanitized_content})
            _flush_langfuse_async()
            return ChatResponse(response=sanitized_content, role="assistant")
    except Exception as e:
        langfuse.update_current_span(
            level="ERROR",
            status_message=str(e),
            output={"error": str(e)},
        )
        _flush_langfuse_async()
        raise HTTPException(status_code=500, detail=f"Agent error: {str(e)}")
