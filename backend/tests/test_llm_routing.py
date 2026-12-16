"""Offline tests for provider routing, fallback, streaming, cancellation and usage tracking.

Uses LiteLLM's ``mock_response`` so the real Router code path runs without network access.
"""
import asyncio

import pytest

from autonomiq import llm as llm_mod
from autonomiq.llm import (
    _build_llm,
    _provider_params,
    get_configured_llm,
    get_fast_llm,
    get_judge_llm,
    get_usage_summary,
    usage_tracker,
)

ENV_KEYS = ["GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_MODEL", "GEMINI_MODEL",
            "GROQ_FAST_MODEL", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODEL",
            "EVAL_JUDGE_PROVIDER", "EVAL_JUDGE_MODEL", "LLM_TIMEOUT", "LLM_NUM_RETRIES",
            "GROQ_REASONING_EFFORT", "GROQ_TEMPERATURE", "GROQ_MAX_TOKENS", "GEMINI_MAX_TOKENS"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LLM_NUM_RETRIES", "0")  # fail fast: tests assert routing, not retry timing


def deployments(model):
    return {d["model_name"]: d["litellm_params"] for d in model.router.model_list}


# ---- provider routing -------------------------------------------------------------------------

def test_openrouter_primary_and_fallback_take_precedence(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODEL", "meta/primary:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "google/backup:free")
    d = deployments(get_configured_llm())
    assert d["primary"]["model"] == "openrouter/meta/primary:free"
    assert d["fallback"]["model"] == "openrouter/google/backup:free"
    assert d["primary"]["api_key"] == "o"


def test_openrouter_fallback_replaces_gemini_behind_groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "google/backup:free")
    d = deployments(get_configured_llm())
    assert d["primary"]["model"] == "groq/openai/gpt-oss-20b"
    assert d["fallback"]["model"] == "openrouter/google/backup:free"


def test_openrouter_key_alone_does_not_hijack_groq_gemini_routing(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")  # no OPENROUTER_MODEL / FALLBACK model
    d = deployments(get_configured_llm())
    assert d["primary"]["model"].startswith("groq/")
    assert d["fallback"]["model"].startswith("gemini/")


def test_fast_llm_is_skipped_when_openrouter_is_primary(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODEL", "meta/primary:free")
    assert get_fast_llm() is None


def test_gpt_oss_gets_low_reasoning_effort_other_models_do_not(monkeypatch):
    assert _provider_params("groq", "openai/gpt-oss-20b", 10)["reasoning_effort"] == "low"
    assert "reasoning_effort" not in _provider_params("groq", "qwen/qwen3.8-27b", 10)


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        _provider_params("mystery", "m", 10)


# ---- judge (LLM-as-judge) uses the same layer --------------------------------------------------

def test_judge_defaults_to_groq_when_key_present(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    judge, provider, model = get_judge_llm()
    assert (provider, model) == ("groq", "openai/gpt-oss-120b")
    d = deployments(judge)
    assert d["primary"]["model"] == "groq/openai/gpt-oss-120b"
    assert d["primary"]["max_tokens"] == 4096
    assert not judge.router.fallbacks  # a judge is one fixed model


def test_judge_gemini_and_openrouter_providers(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    judge, provider, _ = get_judge_llm()
    assert provider == "gemini" and deployments(judge)["primary"]["model"].startswith("gemini/")

    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    judge, provider, model = get_judge_llm("openrouter", "meta/judge:free")
    assert deployments(judge)["primary"]["model"] == "openrouter/meta/judge:free"


def test_judge_requires_a_model_for_openrouter_and_rejects_unknown_provider():
    with pytest.raises(ValueError, match="EVAL_JUDGE_MODEL"):
        get_judge_llm("openrouter")
    with pytest.raises(ValueError, match="Unsupported judge provider"):
        get_judge_llm("mystery")


# ---- fallback, streaming, cancellation, usage (real Router, mocked provider responses) ----------

def test_fallback_serves_the_request_when_primary_is_rate_limited():
    model = _build_llm(
        {"model": "groq/x", "api_key": "k", "mock_response": "litellm.RateLimitError"},
        {"model": "gemini/y", "api_key": "k", "mock_response": "served by fallback"},
    )
    assert asyncio.run(model.ainvoke("hi")).content == "served by fallback"


def test_primary_serves_when_healthy():
    model = _build_llm(
        {"model": "groq/x", "api_key": "k", "mock_response": "served by primary"},
        {"model": "gemini/y", "api_key": "k", "mock_response": "served by fallback"},
    )
    assert asyncio.run(model.ainvoke("hi")).content == "served by primary"


def test_error_surfaces_when_there_is_no_fallback():
    model = _build_llm({"model": "groq/x", "api_key": "k", "mock_response": "litellm.RateLimitError"})
    with pytest.raises(Exception, match="(?i)rate"):
        asyncio.run(model.ainvoke("hi"))


def test_streaming_yields_chunks_that_join_to_the_answer():
    model = _build_llm({"model": "groq/x", "api_key": "k", "mock_response": "streamed answer text"})

    async def collect():
        return [chunk.content async for chunk in model.astream("hi")]

    chunks = asyncio.run(collect())
    assert len(chunks) > 1 and "".join(chunks) == "streamed answer text"


def test_cancelling_a_request_propagates_cancellation():
    model = _build_llm({"model": "groq/x", "api_key": "k", "mock_response": "late", "mock_delay": 5})

    async def run():
        task = asyncio.create_task(model.ainvoke("hi"))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())


def test_usage_tracker_records_calls_tokens_and_per_model_breakdown():
    usage_tracker.reset()
    model = _build_llm({"model": "groq/tracked-model", "api_key": "k", "mock_response": "hello world"})

    async def run():
        await model.ainvoke("hi")
        await asyncio.sleep(0.5)  # LiteLLM delivers success callbacks asynchronously

    asyncio.run(run())
    summary = get_usage_summary()
    assert summary["calls"] == 1
    assert summary["prompt_tokens"] > 0 and summary["completion_tokens"] > 0
    assert "tracked-model" in summary["by_model"]
    assert summary["cost_usd"] >= 0.0


def test_usage_tracker_is_registered_once_on_litellm():
    _build_llm({"model": "groq/x", "api_key": "k"})
    _build_llm({"model": "groq/x", "api_key": "k"})
    assert llm_mod.litellm.callbacks.count(usage_tracker) == 1
