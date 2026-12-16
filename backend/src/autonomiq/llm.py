"""LLM configuration via a LiteLLM Router.

The Router provides retries, per-call timeouts and automatic Groq -> Gemini
fallback; ``ChatLiteLLMRouter`` exposes it as a LangChain chat model so the
LangGraph agents, tool calling, ``astream_events`` streaming and Langfuse
callbacks keep working unchanged.

Environment (unchanged names): ``GROQ_API_KEY``, ``GROQ_MODEL``, ``GROQ_MAX_TOKENS``,
``GROQ_TEMPERATURE``, ``GROQ_REASONING_EFFORT``, ``GROQ_FAST_MODEL``,
``GROQ_FAST_MAX_TOKENS``, ``GEMINI_API_KEY`` (or ``GOOGLE_API_KEY``),
``GEMINI_MODEL``, ``GEMINI_MAX_TOKENS``. Optional OpenRouter (takes precedence when
``OPENROUTER_API_KEY`` is set): ``OPENROUTER_MODEL`` (primary) and
``OPENROUTER_FALLBACK_MODEL``. With a Groq key and no ``OPENROUTER_MODEL``, the OpenRouter
fallback model replaces Gemini as the fallback behind Groq. Also optional: ``LLM_TIMEOUT`` (seconds,
default 60) and ``LLM_NUM_RETRIES`` (default 2).
"""

from __future__ import annotations

import os
from typing import Any, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_litellm import ChatLiteLLMRouter
from litellm import Router


def extract_text_content(content: Any) -> str:
    """Normalizes message/chunk content (str, content-block list, dict, object) to plain text."""
    if not content:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(extract_text_content(block) for block in content)
    if isinstance(content, dict):
        return str(content.get("text", ""))
    return str(getattr(content, "text", content))


def _groq_params(model: str, max_tokens: int) -> dict[str, Any]:
    """LiteLLM params for a Groq model. ``reasoning_effort`` defaults to ``low`` for gpt-oss only."""
    params: dict[str, Any] = {
        "model": f"groq/{model}",
        "api_key": os.getenv("GROQ_API_KEY"),
        "max_tokens": max_tokens,
        "temperature": float(os.getenv("GROQ_TEMPERATURE", "0")),
    }
    effort = os.getenv("GROQ_REASONING_EFFORT", "low" if "gpt-oss" in model else "")
    if effort:
        params["reasoning_effort"] = effort
    return params


def _build_llm(primary: dict[str, Any], fallback: Optional[dict[str, Any]] = None) -> BaseChatModel:
    """Router with ``primary`` and, optionally, a ``fallback`` deployment used when primary fails."""
    deployments = [{"model_name": "primary", "litellm_params": primary}]
    options: dict[str, Any] = {}
    if fallback:
        deployments.append({"model_name": "fallback", "litellm_params": fallback})
        options["fallbacks"] = [{"primary": ["fallback"]}]
    router = Router(
        model_list=deployments,
        num_retries=int(os.getenv("LLM_NUM_RETRIES", "2")),
        timeout=float(os.getenv("LLM_TIMEOUT", "60")),
        **options,
    )
    return ChatLiteLLMRouter(router=router, model_name="primary")


def _openrouter_params(model: str) -> dict[str, Any]:
    return {
        "model": f"openrouter/{model}",
        "api_key": os.getenv("OPENROUTER_API_KEY"),
        "max_tokens": int(os.getenv("OPENROUTER_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "600"))),
        "temperature": float(os.getenv("GROQ_TEMPERATURE", "0")),
    }


def get_configured_llm() -> BaseChatModel:
    """Primary LLM with automatic fallback.

    ``OPENROUTER_API_KEY`` -> OpenRouter primary (``OPENROUTER_MODEL``) with an optional
    ``OPENROUTER_FALLBACK_MODEL``. Otherwise Groq + Gemini keys -> Groq primary, Gemini fallback. Only one key -> that provider alone.
    Raises ``ValueError`` when neither key is configured.
    """
    if os.getenv("OPENROUTER_API_KEY") and os.getenv("OPENROUTER_MODEL"):
        fallback_model = os.getenv("OPENROUTER_FALLBACK_MODEL")
        primary = _openrouter_params(os.environ["OPENROUTER_MODEL"])
        fallback = _openrouter_params(fallback_model) if fallback_model else None
        print(
            f"Initialized primary LLM ({primary['model']})"
            + (f" with automatic fallback ({fallback['model']})." if fallback else " without fallback.")
        )
        return _build_llm(primary, fallback)

    groq_key = os.getenv("GROQ_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not groq_key and not gemini_key:
        raise ValueError(
            "Neither GROQ_API_KEY nor GEMINI_API_KEY (or GOOGLE_API_KEY) is configured. "
            "Please configure at least one LLM API key in your environment."
        )

    groq_max_tokens = int(os.getenv("GROQ_MAX_TOKENS", "600"))
    groq = gemini = None
    if groq_key:
        groq = _groq_params(os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b"), groq_max_tokens)
    openrouter_fallback = os.getenv("OPENROUTER_FALLBACK_MODEL")
    if os.getenv("OPENROUTER_API_KEY") and openrouter_fallback:
        gemini = _openrouter_params(openrouter_fallback)  # preferred fallback behind Groq
    elif gemini_key:
        gemini = {
            "model": f"gemini/{os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')}",
            "api_key": gemini_key,
            "max_tokens": int(os.getenv("GEMINI_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "800"))),
        }

    primary, fallback = (groq, gemini) if groq else (gemini, None)
    print(
        f"Initialized primary LLM ({primary['model']})"
        + (f" with automatic fallback ({fallback['model']})." if fallback else " without fallback.")
    )
    return _build_llm(primary, fallback)


def get_fast_llm() -> Optional[BaseChatModel]:
    """Faster Groq model for intermediate steps (e.g. SQL generation).

    Returns ``None`` when Groq is not configured, so callers can fall back to the primary model.
    """
    if os.getenv("OPENROUTER_API_KEY") and os.getenv("OPENROUTER_MODEL"):
        return None  # use the OpenRouter primary (with its fallback) for every step
    if not os.getenv("GROQ_API_KEY"):
        return None
    model = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
    max_tokens = int(os.getenv("GROQ_FAST_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "600")))
    print(f"Initialized fast LLM for intermediate steps ({model}).")
    return _build_llm(_groq_params(model, max_tokens))
