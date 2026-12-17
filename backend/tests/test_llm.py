"""Offline tests for the production LLM layer (LangChain clients; no network, no LiteLLM)."""
import sys

import pytest
from langchain_core.runnables import RunnableWithFallbacks

from autonomiq import llm as llm_mod
from autonomiq.llm import extract_text_content, get_configured_llm, get_fast_llm

ENV_KEYS = ["GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_MODEL", "GEMINI_MODEL",
            "GROQ_REASONING_EFFORT", "GROQ_FAST_MODEL", "GROQ_MAX_TOKENS", "GROQ_TEMPERATURE",
            "LLM_TIMEOUT", "LLM_NUM_RETRIES",
            "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODEL", "OPENROUTER_MAX_TOKENS"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_production_server_import_does_not_load_litellm():
    """LiteLLM costs ~300 MB RAM; the Render free plan has 512 MB, so the server must never load it."""
    import subprocess
    code = ("import sys; sys.modules['litellm'] = None; import autonomiq.server; "
            "print('ok', 'litellm' in [m for m, v in sys.modules.items() if v is not None])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-800:]
    assert "ok False" in out.stdout


def test_no_keys_raises():
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        get_configured_llm()


def test_groq_only_has_no_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "qwen/qwen3.8-27b")
    model = get_configured_llm()
    assert not isinstance(model, RunnableWithFallbacks)
    assert model.model_name == "qwen/qwen3.8-27b"
    assert model.reasoning_effort is None            # not a gpt-oss model
    assert model.groq_api_key.get_secret_value() == "g"
    assert model.max_tokens == 600


def test_gpt_oss_gets_low_reasoning_effort(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    assert get_configured_llm().reasoning_effort == "low"


def test_groq_and_gemini_configures_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    model = get_configured_llm()
    assert isinstance(model, RunnableWithFallbacks)
    assert model.runnable.model_name == "qwen/qwen3.8-27b"
    fb = model.fallbacks[0]
    assert fb.model_name.startswith("gemini") and "generativelanguage" in fb.openai_api_base


def test_gemini_only_is_primary_and_google_key_alias_works(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "m")
    model = get_configured_llm()
    assert not isinstance(model, RunnableWithFallbacks)
    assert model.model_name.startswith("gemini")
    assert model.openai_api_key.get_secret_value() == "m"


def test_openrouter_primary_and_fallback_take_precedence(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODEL", "meta/primary:free")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "google/backup:free")
    model = get_configured_llm()
    assert model.runnable.model_name == "meta/primary:free"
    assert model.runnable.openai_api_base == llm_mod.OPENROUTER_BASE_URL
    assert model.fallbacks[0].model_name == "google/backup:free"


def test_openrouter_fallback_replaces_gemini_behind_groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODEL", "google/backup:free")
    model = get_configured_llm()
    assert model.runnable.model_name == "openai/gpt-oss-20b"
    assert model.fallbacks[0].model_name == "google/backup:free"


def test_openrouter_key_alone_does_not_hijack_groq_gemini_routing(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")  # no OPENROUTER_MODEL / FALLBACK model
    model = get_configured_llm()
    assert model.runnable.model_name == "qwen/qwen3.8-27b"
    assert model.fallbacks[0].model_name.startswith("gemini")


def test_retries_and_timeout_are_configurable(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("LLM_TIMEOUT", "12")
    monkeypatch.setenv("LLM_NUM_RETRIES", "5")
    model = get_configured_llm()
    assert model.max_retries == 5
    assert model.request_timeout == 12


def test_fast_llm_requires_groq_and_has_no_fallback(monkeypatch):
    assert get_fast_llm() is None
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    fast = get_fast_llm()
    assert fast.model_name == "openai/gpt-oss-20b"
    assert not isinstance(fast, RunnableWithFallbacks)


def test_fast_llm_is_skipped_when_openrouter_is_primary(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODEL", "meta/primary:free")
    assert get_fast_llm() is None


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        llm_mod._build_chat("mystery", "m", 10)


def test_fallback_model_keeps_tool_binding_for_agents(monkeypatch):
    """The LangGraph agents need tool-calling to work on a model that has a fallback."""
    from langchain_core.tools import tool
    from langgraph.prebuilt import create_react_agent

    @tool
    def ping(x: str) -> str:
        """Echo."""
        return x

    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    assert create_react_agent(model=get_configured_llm(), tools=[ping]) is not None


@pytest.mark.parametrize("content,expected", [
    (None, ""), ("", ""), ("plain", "plain"),
    ([{"type": "text", "text": "a"}, "b", {"type": "tool_use"}], "ab"),
    ({"text": "t"}, "t"),
])
def test_extract_text_content(content, expected):
    assert extract_text_content(content) == expected


def test_extract_text_content_object_with_text_attribute():
    class Block:
        text = "obj"
    assert extract_text_content([Block()]) == "obj"
