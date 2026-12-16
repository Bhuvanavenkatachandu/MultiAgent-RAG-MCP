"""Single LLM communication layer: every model call in this project goes through LiteLLM.

* ``Router`` provides retries, per-call timeouts and automatic ``primary -> fallback`` routing.
* ``ChatLiteLLMRouter`` exposes the Router as a LangChain chat model, so the LangGraph agents,
  tool calling, ``astream_events`` streaming/cancellation and Langfuse callbacks work unchanged.
* ``UsageTracker`` is a LiteLLM callback that records calls, tokens and cost (LiteLLM's own
  ``response_cost``) for every request, whichever provider served it.

Provider settings (model id prefix, API key env var, defaults) live only in ``_provider_params``.
Embeddings stay on local FastEmbed (``rag/embeddings.py``): there is no provider API to route.

Environment: ``GROQ_API_KEY``, ``GROQ_MODEL``, ``GROQ_MAX_TOKENS``, ``GROQ_TEMPERATURE``,
``GROQ_REASONING_EFFORT``, ``GROQ_FAST_MODEL``, ``GROQ_FAST_MAX_TOKENS``, ``GEMINI_API_KEY``
(or ``GOOGLE_API_KEY``), ``GEMINI_MODEL``, ``GEMINI_MAX_TOKENS``. Optional OpenRouter
(takes precedence when ``OPENROUTER_API_KEY`` and ``OPENROUTER_MODEL`` are set):
``OPENROUTER_MODEL`` (primary), ``OPENROUTER_FALLBACK_MODEL``, ``OPENROUTER_MAX_TOKENS``. With a
Groq key and no ``OPENROUTER_MODEL``, the OpenRouter fallback model replaces Gemini as the
fallback behind Groq. Also optional: ``LLM_TIMEOUT`` (seconds, default 60) and
``LLM_NUM_RETRIES`` (default 2). LLM-as-judge (evaluation): ``EVAL_JUDGE_PROVIDER``,
``EVAL_JUDGE_MODEL``, ``EVAL_JUDGE_MAX_TOKENS``.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Optional

import litellm
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_litellm import ChatLiteLLMRouter
from litellm import Router
from litellm.integrations.custom_logger import CustomLogger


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


# --------------------------------------------------------------------------------------------
# Provider settings (the only place that knows about provider prefixes and key env vars)
# --------------------------------------------------------------------------------------------


def _gemini_key() -> Optional[str]:
    return os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")


def _provider_params(provider: str, model: str, max_tokens: int) -> dict[str, Any]:
    """LiteLLM ``litellm_params`` for ``provider`` (``groq``, ``gemini`` or ``openrouter``)."""
    if provider == "groq":
        params: dict[str, Any] = {
            "model": f"groq/{model}",
            "api_key": os.getenv("GROQ_API_KEY"),
            "max_tokens": max_tokens,
            "temperature": float(os.getenv("GROQ_TEMPERATURE", "0")),
        }
        # reasoning_effort defaults to "low" for gpt-oss models only.
        effort = os.getenv("GROQ_REASONING_EFFORT", "low" if "gpt-oss" in model else "")
        if effort:
            params["reasoning_effort"] = effort
        return params
    if provider == "gemini":
        return {"model": f"gemini/{model}", "api_key": _gemini_key(), "max_tokens": max_tokens}
    if provider == "openrouter":
        return {
            "model": f"openrouter/{model}",
            "api_key": os.getenv("OPENROUTER_API_KEY"),
            "max_tokens": max_tokens,
            "temperature": float(os.getenv("GROQ_TEMPERATURE", "0")),
        }
    raise ValueError(f"Unsupported LLM provider: {provider!r} (use groq, gemini or openrouter)")


# --------------------------------------------------------------------------------------------
# Usage and cost tracking (LiteLLM callback)
# --------------------------------------------------------------------------------------------


class UsageTracker(CustomLogger):
    """Accumulates calls, tokens and LiteLLM-computed cost across all requests and providers."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.calls = 0
            self.prompt_tokens = 0
            self.completion_tokens = 0
            self.cost_usd = 0.0
            self.by_model: dict[str, dict[str, float]] = {}

    def _record(self, kwargs: dict, response_obj: Any) -> None:
        usage = getattr(response_obj, "usage", None)
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        cost = kwargs.get("response_cost")
        if cost is None:
            cost = (kwargs.get("standard_logging_object") or {}).get("response_cost")
        cost = float(cost or 0.0)  # free / unpriced models report 0 or None
        model = str(kwargs.get("model", "unknown"))
        with self._lock:
            self.calls += 1
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.cost_usd += cost
            entry = self.by_model.setdefault(model, {"calls": 0, "tokens": 0, "cost_usd": 0.0})
            entry["calls"] += 1
            entry["tokens"] += prompt + completion
            entry["cost_usd"] += cost

    def log_success_event(self, kwargs, response_obj, start_time, end_time):  # noqa: D102
        self._record(kwargs, response_obj)

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):  # noqa: D102
        self._record(kwargs, response_obj)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "calls": self.calls,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "cost_usd": round(self.cost_usd, 6),
                "by_model": {k: dict(v) for k, v in self.by_model.items()},
            }


usage_tracker = UsageTracker()


def get_usage_summary() -> dict[str, Any]:
    """Calls, tokens and cost recorded by LiteLLM since startup (or the last ``reset``)."""
    return usage_tracker.summary()


def _ensure_usage_tracking() -> None:
    if usage_tracker not in litellm.callbacks:
        litellm.callbacks.append(usage_tracker)


# --------------------------------------------------------------------------------------------
# Router construction
# --------------------------------------------------------------------------------------------


def _build_llm(primary: dict[str, Any], fallback: Optional[dict[str, Any]] = None) -> BaseChatModel:
    """Router with ``primary`` and, optionally, a ``fallback`` deployment used when primary fails."""
    _ensure_usage_tracking()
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


def _describe(primary: dict[str, Any], fallback: Optional[dict[str, Any]]) -> str:
    return f"Initialized primary LLM ({primary['model']})" + (
        f" with automatic fallback ({fallback['model']})." if fallback else " without fallback."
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
        primary = _provider_params("openrouter", openrouter_model, openrouter_tokens)
        fallback = (
            _provider_params("openrouter", openrouter_fallback, openrouter_tokens)
            if openrouter_fallback
            else None
        )
        print(_describe(primary, fallback))
        return _build_llm(primary, fallback)

    groq_key = os.getenv("GROQ_API_KEY")
    gemini_key = _gemini_key()
    if not groq_key and not gemini_key:
        raise ValueError(
            "Neither GROQ_API_KEY nor GEMINI_API_KEY (or GOOGLE_API_KEY) is configured. "
            "Please configure at least one LLM API key in your environment."
        )

    groq = gemini = None
    if groq_key:
        groq = _provider_params(
            "groq", os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b"), int(os.getenv("GROQ_MAX_TOKENS", "600"))
        )
    if openrouter_key and openrouter_fallback:
        gemini = _provider_params("openrouter", openrouter_fallback, openrouter_tokens)  # fallback behind Groq
    elif gemini_key:
        gemini = _provider_params(
            "gemini",
            os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            int(os.getenv("GEMINI_MAX_TOKENS", os.getenv("GROQ_MAX_TOKENS", "800"))),
        )

    primary, fallback = (groq, gemini) if groq else (gemini, None)
    print(_describe(primary, fallback))
    return _build_llm(primary, fallback)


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
    return _build_llm(_provider_params("groq", model, max_tokens))


def get_judge_llm(
    provider: Optional[str] = None, model: Optional[str] = None, max_tokens: Optional[int] = None
) -> tuple[BaseChatModel, str, str]:
    """LLM-as-judge for evaluation (e.g. RAGAS), routed through the same LiteLLM layer.

    Returns ``(llm, provider, model)``. No fallback: a judge must be one fixed model.
    """
    provider = provider or os.getenv("EVAL_JUDGE_PROVIDER") or ("groq" if os.getenv("GROQ_API_KEY") else "gemini")
    defaults = {
        "groq": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        "gemini": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "openrouter": os.getenv("OPENROUTER_MODEL", ""),
    }
    if provider not in defaults:
        raise ValueError(f"Unsupported judge provider: {provider!r} (use groq, gemini or openrouter)")
    model = model or os.getenv("EVAL_JUDGE_MODEL") or defaults[provider]
    if not model:
        raise ValueError(f"No judge model for provider {provider!r}; set EVAL_JUDGE_MODEL.")
    tokens = max_tokens or int(os.getenv("EVAL_JUDGE_MAX_TOKENS", "4096"))
    return _build_llm(_provider_params(provider, model, tokens)), provider, model
