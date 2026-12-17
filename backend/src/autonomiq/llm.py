"""Production LLM layer: lightweight LangChain chat models (no LiteLLM).

Importing LiteLLM costs ~300 MB of RAM, which does not fit the Render free plan (512 MB), so the
server talks to providers through small LangChain clients instead:

* Groq               -> ``langchain-groq`` (``ChatGroq``)
* Gemini, OpenRouter -> ``langchain-openai`` (``ChatOpenAI``) against their OpenAI-compatible
                        endpoints; imported lazily, only when one of them is configured.

Retries and per-call timeouts come from the client; ``primary -> fallback`` routing uses
LangChain's ``with_fallbacks``. LiteLLM is kept for the evaluation harness only
(``autonomiq.eval_llm``). Embeddings stay on local FastEmbed (``rag/embeddings.py``).

Environment: ``GROQ_API_KEY``, ``GROQ_MODEL``, ``GROQ_MAX_TOKENS``, ``GROQ_TEMPERATURE``,
``GROQ_REASONING_EFFORT``, ``GROQ_FAST_MODEL``, ``GROQ_FAST_MAX_TOKENS``, ``GEMINI_API_KEY``
(or ``GOOGLE_API_KEY``), ``GEMINI_MODEL``, ``GEMINI_MAX_TOKENS``. Optional OpenRouter
(takes precedence when ``OPENROUTER_API_KEY`` and ``OPENROUTER_MODEL`` are set):
``OPENROUTER_MODEL`` (primary), ``OPENROUTER_FALLBACK_MODEL``, ``OPENROUTER_MAX_TOKENS``. With a
Groq key and no ``OPENROUTER_MODEL``, the OpenRouter fallback model replaces Gemini as the
fallback behind Groq. Also optional: ``LLM_TIMEOUT`` (seconds, default 60) and
``LLM_NUM_RETRIES`` (default 2).
"""

from __future__ import annotations

import os
from typing import Any, Optional

from langchain_core.language_models.chat_models import BaseChatModel

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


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


def _gemini_key() -> Optional[str]:
    return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")


def _timeout() -> float:
    return float(os.getenv("LLM_TIMEOUT", "60"))


def _retries() -> int:
    return int(os.getenv("LLM_NUM_RETRIES", "2"))


def _build_chat(provider: str, model: str, max_tokens: int) -> BaseChatModel:
    """One chat model for ``provider`` (``groq``, ``gemini`` or ``openrouter``)."""
    temperature = float(os.getenv("GROQ_TEMPERATURE", "0"))
    if provider == "groq":
        from langchain_groq import ChatGroq

        kwargs: dict[str, Any] = {}
        # reasoning_effort defaults to "low" for gpt-oss models only.
        effort = os.getenv("GROQ_REASONING_EFFORT", "low" if "gpt-oss" in model else "")
        if effort:
            kwargs["reasoning_effort"] = effort
        return ChatGroq(
            model=model,
            api_key=os.getenv("GROQ_API_KEY"),
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=_timeout(),
            max_retries=_retries(),
            **kwargs,
        )
    if provider in ("gemini", "openrouter"):
        from langchain_openai import ChatOpenAI

        gemini = provider == "gemini"
        return ChatOpenAI(
            model=model,
            api_key=_gemini_key() if gemini else os.getenv("OPENROUTER_API_KEY"),
            base_url=GEMINI_BASE_URL if gemini else OPENROUTER_BASE_URL,
            max_tokens=max_tokens,
            temperature=None if gemini else temperature,
            timeout=_timeout(),
            max_retries=_retries(),
        )
    raise ValueError(f"Unsupported LLM provider: {provider!r} (use groq, gemini or openrouter)")


def _with_fallback(primary: BaseChatModel, fallback: Optional[BaseChatModel]) -> BaseChatModel:
    """``primary`` that transparently retries on ``fallback`` when it fails (tool binding kept)."""
    return primary.with_fallbacks([fallback]) if fallback else primary


def _describe(primary: tuple[str, str], fallback: Optional[tuple[str, str]]) -> str:
    return f"Initialized primary LLM ({primary[0]}/{primary[1]})" + (
        f" with automatic fallback ({fallback[0]}/{fallback[1]})." if fallback else " without fallback."
    )


def get_configured_llm() -> BaseChatModel:
    """Primary LLM with automatic fallback.

    ``OPENROUTER_API_KEY`` + ``OPENROUTER_MODEL`` -> OpenRouter primary, optional
    ``OPENROUTER_FALLBACK_MODEL``. Otherwise Groq + a fallback (OpenRouter fallback model if
    configured, else Gemini). Only a Gemini key -> Gemini alone.
    Raises ``ValueError`` when no provider key is configured.
    """
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    openrouter_model = os.getenv("OPENROUTER_MODEL")
    openrouter_fallback = os.getenv("OPENROUTER_FALLBACK_MODEL")
    openrouter_tokens = int(os.getenv("OPENROUTER_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "600")))

    if openrouter_key and openrouter_model:
        primary = ("openrouter", openrouter_model, openrouter_tokens)
        fallback = ("openrouter", openrouter_fallback, openrouter_tokens) if openrouter_fallback else None
    else:
        groq_key = os.getenv("GROQ_API_KEY")
        gemini_key = _gemini_key()
        if not groq_key and not gemini_key:
            raise ValueError(
                "Neither GROQ_API_KEY nor GEMINI_API_KEY (or GOOGLE_API_KEY) is configured. "
                "Please configure at least one LLM API key in your environment."
            )
        groq = gemini = None
        if groq_key:
            groq = ("groq", os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b"), int(os.getenv("GROQ_MAX_TOKENS", "600")))
        if openrouter_key and openrouter_fallback:
            gemini = ("openrouter", openrouter_fallback, openrouter_tokens)  # fallback behind Groq
        elif gemini_key:
            gemini = (
                "gemini",
                os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
                int(os.getenv("GEMINI_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "800"))),
            )
        primary, fallback = (groq, gemini) if groq else (gemini, None)

    print(_describe(primary[:2], fallback[:2] if fallback else None))
    return _with_fallback(_build_chat(*primary), _build_chat(*fallback) if fallback else None)


def get_fast_llm() -> Optional[BaseChatModel]:
    """Faster Groq model for intermediate steps (e.g. SQL generation).

    Returns ``None`` when Groq is not configured (or OpenRouter is the primary), so callers fall
    back to the primary model.
    """
    if os.getenv("OPENROUTER_API_KEY") and os.getenv("OPENROUTER_MODEL"):
        return None  # use the OpenRouter primary (with its fallback) for every step
    if not os.getenv("GROQ_API_KEY"):
        return None
    model = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
    max_tokens = int(os.getenv("GROQ_FAST_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "600")))
    print(f"Initialized fast LLM for intermediate steps ({model}).")
    return _build_chat("groq", model, max_tokens)
