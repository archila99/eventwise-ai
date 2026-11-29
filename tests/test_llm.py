"""Ollama provider against a mocked HTTP transport, plus offline settings checks."""

import json

import httpx
import pytest

from eventwise.llm import (ChatMessage, GenerationOptions, LLMError, LLMModelMissing, LLMUnavailable,
                           OllamaProvider, create_provider)
from eventwise.settings import Settings


def _transport(caps=("completion",), chunks=("Hello", " world"), status=200, captured=None, models=("m:1",)):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.35.1"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m, "details": {}} for m in models]})
        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]
            if name not in models:
                return httpx.Response(404, json={"error": "model not found"})
            return httpx.Response(200, json={"capabilities": list(caps)})
        if request.url.path == "/api/chat":
            body = json.loads(request.content)
            if captured is not None:
                captured.append(body)
            if status != 200:
                return httpx.Response(status, json={"error": "boom"})
            lines = [json.dumps({"message": {"content": c}, "done": False}) for c in chunks]
            lines.append(json.dumps({"done": True, "done_reason": "stop", "model": body["model"],
                                     "prompt_eval_count": 12, "eval_count": 3, "eval_duration": 2_000_000}))
            return httpx.Response(200, content="\n".join(lines).encode())
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_streaming_chat_and_payload():
    captured = []
    provider = OllamaProvider("http://127.0.0.1:11434", "m:1", transport=_transport(captured=captured))
    items = list(provider.stream_chat([ChatMessage("user", "hi")], GenerationOptions(num_ctx=4096, max_tokens=50)))
    assert items[:2] == ["Hello", " world"]
    final = items[-1]
    assert final.content == "Hello world" and final.prompt_tokens == 12 and final.completion_tokens == 3
    assert final.timings_ms["eval"] == 2.0
    body = captured[0]
    assert body["options"] == {"num_ctx": 4096, "num_predict": 50, "temperature": 0.2}
    assert body["stream"] is True and "think" not in body


def test_thinking_disabled_and_images_only_for_vision():
    captured = []
    provider = OllamaProvider("http://127.0.0.1:11434", "m:1",
                              transport=_transport(caps=("completion", "thinking"), captured=captured))
    provider.chat([ChatMessage("user", "x", images=["abc"])])
    assert captured[0]["think"] is False and "images" not in captured[0]["messages"][0]
    captured.clear()
    vision = OllamaProvider("http://127.0.0.1:11434", "m:1",
                            transport=_transport(caps=("completion", "vision"), captured=captured))
    vision.chat([ChatMessage("user", "x", images=["abc"])])
    assert captured[0]["messages"][0]["images"] == ["abc"]


def test_health_reports_model_availability():
    provider = OllamaProvider("http://127.0.0.1:11434", "m:1", transport=_transport())
    health = provider.health()
    assert health["reachable"] and health["model_available"] and health["version"] == "0.35.1"
    missing = OllamaProvider("http://127.0.0.1:11434", "other", transport=_transport())
    assert missing.health()["model_available"] is False
    with pytest.raises(LLMModelMissing):
        missing.chat([ChatMessage("user", "x")])


def test_errors_are_classified():
    def down(request):
        raise httpx.ConnectError("refused")

    provider = OllamaProvider("http://127.0.0.1:11434", "m:1", transport=httpx.MockTransport(down))
    assert provider.health()["reachable"] is False
    with pytest.raises(LLMUnavailable) as exc:
        provider.chat([ChatMessage("user", "x")])
    assert exc.value.status_code == 503 and "ollama" in exc.value.user_message.lower()

    failing = OllamaProvider("http://127.0.0.1:11434", "m:1", transport=_transport(status=500))
    with pytest.raises(LLMError):
        failing.chat([ChatMessage("user", "x")])

    def slow(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        raise httpx.ReadTimeout("slow")

    timeout = OllamaProvider("http://127.0.0.1:11434", "m:1", transport=httpx.MockTransport(slow))
    with pytest.raises(LLMError) as exc:
        timeout.chat([ChatMessage("user", "x")])
    assert exc.value.status_code == 504


def test_offline_mode_refuses_remote_endpoints():
    with pytest.raises(ValueError):
        create_provider(Settings(llm_base_url="https://api.openai.com/v1", llm_provider="openai_compatible"))
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0").validate()
    Settings(llm_base_url="http://localhost:1234/v1").validate()


def test_settings_from_env(tmp_path):
    s = Settings.from_env({"EVENTWISE_DATA_DIR": str(tmp_path), "EVENTWISE_LLM_MODEL": "llama3:latest",
                           "EVENTWISE_LLM_NUM_CTX": "8192", "EVENTWISE_PORT": "8100"}, load_dotenv=False)
    assert s.data_dir == tmp_path and s.llm_model == "llama3:latest" and s.llm_num_ctx == 8192 and s.port == 8100
    assert s.database.startswith("postgresql://") and s.database.endswith("/eventwise")
    assert "****" in s.public_dict()["database"]
    assert "llm_api_key" not in s.public_dict() or not s.public_dict()["llm_api_key"]


def test_third_party_telemetry_is_disabled_on_import():
    import os

    import eventwise  # noqa: F401

    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
