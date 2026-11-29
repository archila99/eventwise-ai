"""Thin generation-model provider layer.

``OllamaProvider`` talks to Ollama's native API (``/api/chat``), which allows the
context window (``num_ctx``), thinking mode and keep-alive to be set per request.
``OpenAICompatibleProvider`` covers other local OpenAI-style servers. Both expose
the same small interface, so the RAG pipeline does not depend on one model or
server. Embeddings are produced elsewhere (``indexing.embeddings``).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol

import httpx

from .settings import Settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Generation failed; ``user_message`` is safe to show in the UI."""

    def __init__(self, message: str, user_message: str | None = None, status_code: int = 502):
        super().__init__(message)
        self.user_message = user_message or message
        self.status_code = status_code


class LLMUnavailable(LLMError):
    def __init__(self, message: str):
        super().__init__(message, "The local AI service (Ollama) is not reachable. Start it with "
                                  "'brew services start ollama' and try again.", 503)


class LLMModelMissing(LLMError):
    def __init__(self, model: str):
        super().__init__(f"model {model!r} is not installed",
                         f"The model '{model}' is not installed in Ollama. Run: ollama pull {model}", 503)


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str
    images: list[str] = field(default_factory=list)  # base64 PNG/JPEG, vision models only


@dataclass
class GenerationOptions:
    num_ctx: int = 16384
    max_tokens: int = 1200
    temperature: float = 0.2
    json_schema: dict[str, Any] | None = None  # constrain output (Ollama structured outputs)


@dataclass
class LLMResult:
    content: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    done_reason: str | None = None
    timings_ms: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"model": self.model, "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "done_reason": self.done_reason,
                "timings_ms": self.timings_ms}


class LLMProvider(Protocol):
    name: str
    model: str

    def health(self) -> dict[str, Any]: ...

    def list_models(self) -> list[dict[str, Any]]: ...

    def capabilities(self, model: str | None = None) -> set[str]: ...

    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
             model: str | None = None) -> LLMResult: ...

    def stream_chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
                    model: str | None = None) -> Iterator[str | LLMResult]: ...


def _ns_to_ms(value: Any) -> float | None:
    return round(value / 1e6, 1) if isinstance(value, (int, float)) else None


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout_s: float = 300.0, connect_timeout_s: float = 5.0,
                 keep_alive: str = "30m", transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.keep_alive = keep_alive
        self._timeout = httpx.Timeout(timeout_s, connect=connect_timeout_s)
        self._client = httpx.Client(base_url=self.base_url, timeout=self._timeout, transport=transport,
                                    trust_env=False)
        self._caps: dict[str, set[str]] = {}

    # ------------------------------------------------------------ discovery
    def _get(self, path: str, timeout: float = 5.0) -> Any:
        try:
            r = self._client.get(path, timeout=timeout)
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"GET {path}: {exc}") from exc
        r.raise_for_status()
        return r.json()

    def list_models(self) -> list[dict[str, Any]]:
        data = self._get("/api/tags")
        out = []
        for m in data.get("models", []):
            details = m.get("details") or {}
            out.append({"name": m.get("name"), "size": m.get("size"),
                        "parameter_size": details.get("parameter_size"),
                        "quantization": details.get("quantization_level"), "family": details.get("family")})
        return out

    def capabilities(self, model: str | None = None) -> set[str]:
        model = model or self.model
        if model not in self._caps:
            try:
                r = self._client.post("/api/show", json={"model": model}, timeout=10.0)
            except httpx.HTTPError as exc:
                raise LLMUnavailable(f"POST /api/show: {exc}") from exc
            if r.status_code == 404:
                raise LLMModelMissing(model)
            r.raise_for_status()
            self._caps[model] = set(r.json().get("capabilities") or ["completion"])
        return self._caps[model]

    def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {"provider": self.name, "base_url": self.base_url, "model": self.model}
        try:
            version = self._get("/api/version").get("version")
            models = [m["name"] for m in self.list_models()]
        except (LLMError, httpx.HTTPError, ValueError) as exc:
            return {**out, "reachable": False, "error": str(exc)}
        out.update(reachable=True, version=version, models=models, model_available=self.model in models)
        if self.model in models:
            try:
                out["capabilities"] = sorted(self.capabilities())
            except LLMError as exc:
                out["error"] = str(exc)
        return out

    # ------------------------------------------------------------ generation
    def _payload(self, messages: list[ChatMessage], options: GenerationOptions, model: str,
                 stream: bool) -> dict[str, Any]:
        caps = self.capabilities(model)
        vision = "vision" in caps
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content,
                          **({"images": m.images} if m.images and vision else {})} for m in messages],
            "stream": stream,
            "keep_alive": self.keep_alive,
            "options": {"num_ctx": options.num_ctx, "num_predict": options.max_tokens,
                        "temperature": options.temperature},
        }
        if "thinking" in caps:
            payload["think"] = False
        if options.json_schema is not None:
            payload["format"] = options.json_schema
        return payload

    def _raise_for(self, response: httpx.Response, model: str) -> None:
        if response.status_code == 404:
            raise LLMModelMissing(model)
        if response.status_code >= 400:
            try:
                detail = response.json().get("error", response.text)
            except ValueError:
                detail = response.text
            raise LLMError(f"Ollama error {response.status_code}: {detail}",
                           f"The local model returned an error: {detail}")

    @staticmethod
    def _result(final: dict[str, Any], content: str, model: str, started: float) -> LLMResult:
        timings = {k: v for k, v in {
            "load": _ns_to_ms(final.get("load_duration")),
            "prompt_eval": _ns_to_ms(final.get("prompt_eval_duration")),
            "eval": _ns_to_ms(final.get("eval_duration")),
            "total": round((time.perf_counter() - started) * 1000, 1),
        }.items() if v is not None}
        return LLMResult(content=content, model=final.get("model", model),
                         prompt_tokens=final.get("prompt_eval_count"), completion_tokens=final.get("eval_count"),
                         done_reason=final.get("done_reason"), timings_ms=timings)

    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
             model: str | None = None) -> LLMResult:
        result = None
        for item in self.stream_chat(messages, options, model):
            if isinstance(item, LLMResult):
                result = item
        assert result is not None
        return result

    def stream_chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
                    model: str | None = None) -> Iterator[str | LLMResult]:
        """Yields text chunks, then one final ``LLMResult`` with the full content and statistics."""
        options = options or GenerationOptions()
        model = model or self.model
        payload = self._payload(messages, options, model, stream=True)
        started = time.perf_counter()
        parts: list[str] = []
        first_token: float | None = None
        try:
            with self._client.stream("POST", "/api/chat", json=payload) as response:
                if response.status_code >= 400:
                    response.read()
                    self._raise_for(response, model)
                final: dict[str, Any] = {}
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise LLMError(f"Ollama error: {data['error']}", f"The local model failed: {data['error']}")
                    chunk = (data.get("message") or {}).get("content") or ""
                    if chunk:
                        if first_token is None:
                            first_token = time.perf_counter()
                        parts.append(chunk)
                        yield chunk
                    if data.get("done"):
                        final = data
                        break
        except httpx.TimeoutException as exc:
            raise LLMError(f"Ollama timed out: {exc}", "The local model took too long to answer. "
                                                       "Try a smaller model or fewer sources.", 504) from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"POST /api/chat: {exc}") from exc
        result = self._result(final, "".join(parts), model, started)
        if first_token is not None:
            result.timings_ms["first_token"] = round((first_token - started) * 1000, 1)
        stats = {k: v for k, v in result.to_dict().items() if k != "content"}
        log.info("llm_call", extra={"event": "llm_call", **stats, "chars": len(result.content)})
        yield result


class OpenAICompatibleProvider:
    """Any local server that implements ``/v1/chat/completions`` (LM Studio, llama.cpp server, ...)."""

    name = "openai_compatible"

    def __init__(self, base_url: str, model: str, api_key: str = "", timeout_s: float = 300.0):
        from openai import OpenAI

        self.base_url = base_url.rstrip("/")
        self.model = model
        self._client = OpenAI(base_url=self.base_url, api_key=api_key or "not-needed", timeout=timeout_s,
                              max_retries=0)

    def list_models(self) -> list[dict[str, Any]]:
        try:
            return [{"name": m.id} for m in self._client.models.list().data]
        except Exception as exc:
            raise LLMUnavailable(str(exc)) from exc

    def capabilities(self, model: str | None = None) -> set[str]:
        return {"completion"}

    def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {"provider": self.name, "base_url": self.base_url, "model": self.model}
        try:
            models = [m["name"] for m in self.list_models()]
        except LLMError as exc:
            return {**out, "reachable": False, "error": str(exc)}
        return {**out, "reachable": True, "models": models, "model_available": self.model in models,
                "capabilities": ["completion"]}

    def chat(self, messages, options=None, model=None) -> LLMResult:
        result = None
        for item in self.stream_chat(messages, options, model):
            if isinstance(item, LLMResult):
                result = item
        assert result is not None
        return result

    def stream_chat(self, messages, options=None, model=None):
        options = options or GenerationOptions()
        model = model or self.model
        started = time.perf_counter()
        parts: list[str] = []
        try:
            stream = self._client.chat.completions.create(
                model=model, messages=[{"role": m.role, "content": m.content} for m in messages],
                max_tokens=options.max_tokens, temperature=options.temperature, stream=True)
            for event in stream:
                delta = event.choices[0].delta.content if event.choices else None
                if delta:
                    parts.append(delta)
                    yield delta
        except Exception as exc:
            raise LLMError(f"OpenAI-compatible server error: {exc}", "The local model server returned an error.") from exc
        yield LLMResult(content="".join(parts), model=model,
                        timings_ms={"total": round((time.perf_counter() - started) * 1000, 1)})


def create_provider(settings: Settings, model: str | None = None) -> LLMProvider:
    """Build the configured provider. Offline mode rejects non-local endpoints."""
    settings.validate()
    model = model or settings.llm_model
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.llm_base_url, model, settings.llm_timeout_s,
                              settings.llm_connect_timeout_s, settings.llm_keep_alive)
    return OpenAICompatibleProvider(settings.llm_base_url, model, settings.llm_api_key, settings.llm_timeout_s)
