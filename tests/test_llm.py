"""OpenAI provider against a fake client, plus settings that must not fall back to a local model."""

from types import SimpleNamespace

import httpx
import pytest

from eventwise.llm import (ChatMessage, GenerationOptions, LLMError, LLMModelMissing, OpenAIProvider,
                           create_provider)
from eventwise.settings import Settings
from eventwise.usage import estimate_cost


def _usage(input_tokens=11, output_tokens=4, cached=0, reasoning=0, cache_write=0):
    return SimpleNamespace(
        input_tokens=input_tokens, output_tokens=output_tokens,
        input_tokens_details=SimpleNamespace(cached_tokens=cached, cache_write_tokens=cache_write),
        output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
    )


def _response(text, status="completed", **usage):
    return SimpleNamespace(output_text=text, status=status, output=[], model="gpt-6-luna",
                           incomplete_details=None, usage=_usage(**usage) if usage else _usage())


class _Responses:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _Client:
    def __init__(self, script):
        self.responses = _Responses(script)


def _settings(**overrides):
    base = dict(llm_api_key="test-key", llm_provider="openai", llm_model="gpt-6.2-sol",
                query_model="gpt-6-luna", openai_max_retries=2, openai_store=False)
    base.update(overrides)
    return Settings(**base)


def _http(status):
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return httpx.Response(status, request=request)


def test_streaming_request_uses_responses_api_without_tools_or_storage():
    client = _Client([[
        SimpleNamespace(type="response.output_text.delta", delta="Hello"),
        SimpleNamespace(type="response.completed", response=_response("Hello", input_tokens=20, output_tokens=6,
                                                                      cached=4, reasoning=2)),
    ]])
    provider = OpenAIProvider(_settings(), "gpt-6.2-sol", client=client, sleeper=lambda _s: None)
    items = list(provider.stream_chat(
        [ChatMessage("system", "rules"), ChatMessage("user", "hi", images=["ignored"])],
        GenerationOptions(max_tokens=50, reasoning_effort="medium", operation="answer")))
    assert items[0] == "Hello"
    final = items[-1]
    assert final.content == "Hello" and final.prompt_tokens == 20 and final.completion_tokens == 6
    assert final.cached_input_tokens == 4 and final.reasoning_tokens == 2
    body = client.responses.calls[0]
    assert body["model"] == "gpt-6.2-sol" and body["store"] is False and body["stream"] is True
    assert body["reasoning"] == {"effort": "medium"}
    assert "temperature" not in body and "tools" not in body
    assert body["instructions"] == "rules"
    assert body["input"] == [{"role": "user", "content": "hi"}]


def test_analysis_uses_strict_json_schema_and_luna():
    client = _Client([_response('{"language":"java"}', input_tokens=8, output_tokens=3)])
    provider = OpenAIProvider(_settings(), "gpt-6-luna", client=client, sleeper=lambda _s: None)
    schema = {"type": "object", "properties": {"language": {"type": "string"}}, "required": ["language"]}
    result = provider.chat([ChatMessage("user", "code")],
                           GenerationOptions(max_tokens=400, json_schema=schema, reasoning_effort="low",
                                             operation="analysis"))
    assert result.content.startswith("{")
    body = client.responses.calls[0]
    assert body["model"] == "gpt-6-luna" and body["stream"] is False
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["schema"]["additionalProperties"] is False


def test_retries_transient_failures_and_not_auth_or_billing():
    from openai import AuthenticationError, InternalServerError, RateLimitError

    sleeps = []
    client = _Client([
        InternalServerError("down", response=_http(500), body=None),
        _response("ok"),
    ])
    provider = OpenAIProvider(_settings(), "gpt-6-luna", client=client, sleeper=sleeps.append)
    assert provider.chat([ChatMessage("user", "q")]).content == "ok"
    assert sleeps == [0.5] and len(client.responses.calls) == 2

    denied = _Client([AuthenticationError("no", response=_http(401), body=None)])
    provider = OpenAIProvider(_settings(openai_max_retries=2), "gpt-6-luna", client=denied, sleeper=sleeps.append)
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")])
    assert exc.value.status_code == 401 and len(denied.responses.calls) == 1
    assert provider.health()["reachable"] is False
    with pytest.raises(LLMError):
        provider.chat([ChatMessage("user", "again")])
    assert len(denied.responses.calls) == 1

    billed = _Client([RateLimitError("quota", response=_http(429), body={"error": {"code": "insufficient_quota"}})])
    provider = OpenAIProvider(_settings(), "gpt-6.2-sol", client=billed, sleeper=sleeps.append)
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")])
    assert exc.value.status_code == 402 and len(billed.responses.calls) == 1


def test_timeout_and_missing_model_and_missing_key():
    from openai import APITimeoutError, NotFoundError

    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    client = _Client([APITimeoutError(request), APITimeoutError(request), APITimeoutError(request)])
    provider = OpenAIProvider(_settings(openai_max_retries=2), "gpt-6-luna", client=client, sleeper=lambda _s: None)
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")])
    assert exc.value.status_code == 504 and len(client.responses.calls) == 3

    missing = _Client([NotFoundError("gone", response=_http(404), body=None)])
    provider = OpenAIProvider(_settings(openai_max_retries=2), "gpt-6-luna", client=missing, sleeper=lambda _s: None)
    with pytest.raises(LLMModelMissing):
        provider.chat([ChatMessage("user", "q")])
    assert len(missing.responses.calls) == 1

    blocked = _Client([_response("should not be called")])
    provider = OpenAIProvider(_settings(llm_api_key=""), "gpt-6-luna", client=blocked)
    assert provider.health()["key_set"] is False and provider.health()["reachable"] is False
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")])
    assert exc.value.status_code == 401 and blocked.responses.calls == []


def test_sol_rejects_reasoning_effort_none_before_the_request():
    client = _Client([_response("no")])
    provider = OpenAIProvider(_settings(), "gpt-6.2-sol", client=client)
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")], GenerationOptions(reasoning_effort="none"))
    assert exc.value.status_code == 400 and client.responses.calls == []


def test_refusal_and_length_are_reported():
    refused = SimpleNamespace(output_text="", status="completed", model="gpt-6.2-sol", usage=_usage(),
                              incomplete_details=None,
                              output=[SimpleNamespace(type="message", content=[SimpleNamespace(type="refusal")])])
    client = _Client([refused])
    provider = OpenAIProvider(_settings(), "gpt-6.2-sol", client=client)
    with pytest.raises(LLMError) as exc:
        provider.chat([ChatMessage("user", "q")])
    assert exc.value.status_code == 502

    short = _response("partial", status="incomplete")
    short.incomplete_details = SimpleNamespace(reason="max_output_tokens")
    client = _Client([short])
    provider = OpenAIProvider(_settings(), "gpt-6.2-sol", client=client)
    assert provider.chat([ChatMessage("user", "q")]).done_reason == "length"


def test_message_text_is_used_when_output_text_is_blank():
    response = SimpleNamespace(
        output_text="", status="completed", model="gpt-6-luna", usage=_usage(output_tokens=20, reasoning=12),
        incomplete_details=None,
        output=[
            SimpleNamespace(type="reasoning", content=[]),
            SimpleNamespace(type="message", content=[SimpleNamespace(type="output_text", text="fib recursion cost")]),
        ],
    )
    provider = OpenAIProvider(_settings(), "gpt-6-luna", client=_Client([response]))
    assert provider.chat([ChatMessage("user", "q")]).content == "fib recursion cost"


def test_cost_does_not_double_count_cached_or_reasoning_tokens():
    settings = Settings()
    assert estimate_cost("gpt-6-luna", 1_000_000, 0, 0, settings) == 0.10
    assert estimate_cost("gpt-6-luna", 1_000_000, 1_000_000, 0, settings) == 0.01
    assert estimate_cost("gpt-6-luna", 1_000_000, 0, 0, settings, cache_write_tokens=1_000_000) == 0.125
    assert estimate_cost("gpt-6.2-sol", 0, 0, 1_000, settings) == 0.01
    fresh = estimate_cost("gpt-6.2-sol", 100, 40, 10, settings)
    assert fresh == round((60 * 2.0 + 40 * 0.10 + 10 * 10.0) / 1_000_000, 6)
    assert estimate_cost("fake-model", 1_000_000, 0, 1_000_000, settings) == 0.0


def test_offline_mode_refuses_a_local_provider_and_a_public_host():
    with pytest.raises(ValueError):
        create_provider(Settings(llm_provider="openai_compatible"))
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0").validate()
    Settings(llm_provider="openai").validate()


def test_settings_from_env(tmp_path):
    s = Settings.from_env({
        "EVENTWISE_DATA_DIR": str(tmp_path),
        "LLM_PROVIDER": "openai",
        "OPENAI_QUERY_MODEL": "gpt-6-luna",
        "OPENAI_ANSWER_MODEL": "gpt-6.2-sol",
        "OPENAI_API_KEY": "test-key",
        "OPENAI_QUERY_REASONING": "low",
        "OPENAI_ANSWER_REASONING": "medium",
        "EVENTWISE_LLM_NUM_CTX": "8192",
        "EVENTWISE_PORT": "8100",
    }, load_dotenv=False)
    assert s.data_dir == tmp_path and s.llm_model == "gpt-6.2-sol" and s.query_model == "gpt-6-luna"
    assert s.query_reasoning == "low" and s.answer_reasoning == "medium" and s.llm_num_ctx == 8192
    shown = s.public_dict()
    assert "test-key" not in str(shown) and shown["llm_api_key_set"] is True
    assert "llm_api_key" not in shown


def test_application_code_does_not_call_ollama():
    from pathlib import Path

    banned = ("OllamaProvider", "11434", "/api/chat", "ollama serve", "openai_compatible")
    for path in Path("eventwise").rglob("*.py"):
        text = path.read_text()
        for token in banned:
            assert token not in text, f"{path} still contains {token}"


def test_start_script_does_not_launch_ollama():
    from pathlib import Path

    text = Path("scripts/start.sh").read_text().lower()
    assert "ollama serve" not in text and "brew services start" not in text
