"""Offline tests for the LiteLLM-based LLM configuration (no network, no API calls)."""
import pytest

from autonomiq import llm as llm_mod
from autonomiq.llm import extract_text_content, get_configured_llm, get_fast_llm

ENV_KEYS = ["GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_MODEL", "GEMINI_MODEL",
            "GROQ_REASONING_EFFORT", "GROQ_FAST_MODEL", "LLM_TIMEOUT", "LLM_NUM_RETRIES",
            "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODEL", "OPENROUTER_MAX_TOKENS",
            "EVAL_JUDGE_PROVIDER", "EVAL_JUDGE_MODEL", "EVAL_JUDGE_MAX_TOKENS"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def deployments(model):
    return {d["model_name"]: d["litellm_params"] for d in model.router.model_list}


def test_no_keys_raises():
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        get_configured_llm()


def test_groq_and_gemini_configures_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    model = get_configured_llm()
    d = deployments(model)
    assert d["primary"]["model"] == "groq/openai/gpt-oss-120b"
    assert d["primary"]["reasoning_effort"] == "low"      # defaulted for gpt-oss only
    assert d["fallback"]["model"].startswith("gemini/")
    assert model.router.fallbacks == [{"primary": ["fallback"]}]


def test_groq_only_has_no_fallback(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GROQ_MODEL", "qwen/qwen3.8-27b")
    model = get_configured_llm()
    assert set(deployments(model)) == {"primary"}
    assert "reasoning_effort" not in deployments(model)["primary"]   # not a gpt-oss model
    assert not model.router.fallbacks


def test_gemini_only_is_primary_and_google_key_alias_works(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "m")
    model = get_configured_llm()
    assert deployments(model)["primary"]["model"].startswith("gemini/")
    assert deployments(model)["primary"]["api_key"] == "m"


def test_retries_and_timeout_are_configurable(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("LLM_TIMEOUT", "12")
    monkeypatch.setenv("LLM_NUM_RETRIES", "5")
    model = get_configured_llm()
    assert model.router.num_retries == 5
    assert model.router.timeout == 12


def test_fast_llm_requires_groq_and_has_no_fallback(monkeypatch):
    assert get_fast_llm() is None
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    fast = get_fast_llm()
    assert deployments(fast)["primary"]["model"] == "groq/openai/gpt-oss-20b"
    assert not fast.router.fallbacks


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
    assert llm_mod.extract_text_content(Block()) == "obj"
