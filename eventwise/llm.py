"""Generation through the OpenAI Responses API.

Embeddings stay local. This module never calls Ollama and never falls back to a
local model. Retrieved passages and submitted code are sent as untrusted text.
Response storage is off, and no OpenAI tools (including web search) are enabled.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol

import httpx

from .settings import Settings

log = logging.getLogger(__name__)

_EFFORTS = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
# gpt-6.2-sol rejects reasoning effort "none" (verified 29 Nov 2026).
_REJECTS_NONE = ("gpt-6.2-sol",)


class LLMError(RuntimeError):
    """Generation failed; ``user_message`` is safe to show in the UI."""

    def __init__(self, message: str, user_message: str | None = None, status_code: int = 502):
        super().__init__(message)
        self.user_message = user_message or message
        self.status_code = status_code


class LLMUnavailable(LLMError):
    def __init__(self, message: str, user_message: str | None = None):
        super().__init__(message, user_message or "OpenAI could not be reached. Check the network and try again.", 503)


class LLMModelMissing(LLMError):
    def __init__(self, model: str):
        super().__init__(f"model {model!r} is not available",
                         f"The model '{model}' is not available on this OpenAI account.", 404)


class SpendingLimit(LLMError):
    def __init__(self, spent: float, limit: float):
        super().__init__(
            f"monthly estimated limit {limit:.2f} reached ({spent:.4f} already reserved or spent)",
            "This month's estimated spending limit has been reached, so the question was not sent. "
            "The figure is an application estimate, not your OpenAI balance.",
            402,
        )


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str
    images: list[str] = field(default_factory=list)  # ignored: figures are not sent to OpenAI


@dataclass
class GenerationOptions:
    num_ctx: int = 16384
    max_tokens: int = 1200
    temperature: float = 0.2
    json_schema: dict[str, Any] | None = None
    reasoning_effort: str | None = None
    operation: str = "answer"


@dataclass
class LLMResult:
    content: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    done_reason: str | None = None
    timings_ms: dict[str, float] = field(default_factory=dict)
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    operation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"model": self.model, "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "done_reason": self.done_reason,
                "cached_input_tokens": self.cached_input_tokens,
                "reasoning_tokens": self.reasoning_tokens, "timings_ms": self.timings_ms}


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


def _event_type(event: Any) -> str:
    if isinstance(event, dict):
        return str(event.get("type") or "")
    return str(getattr(event, "type", "") or "")


def _event_get(event: Any, name: str) -> Any:
    if isinstance(event, dict):
        return event.get(name)
    return getattr(event, name, None)


def _split(messages: list[ChatMessage]) -> tuple[str, list[dict[str, str]]]:
    """System text becomes instructions. User and assistant text stays data. Images are dropped."""
    instructions: list[str] = []
    items: list[dict[str, str]] = []
    for message in messages:
        text = message.content or ""
        if message.role == "system":
            if text:
                instructions.append(text)
            continue
        role = message.role if message.role in ("user", "assistant") else "user"
        items.append({"role": role, "content": text})
    return "\n\n".join(instructions), items


def _usage_parts(usage: Any) -> tuple[int, int, int, int, int]:
    """Return input, cached input, cache writes, output, reasoning.

    ``output`` already includes ``reasoning``. ``cached`` and cache writes are
    subsets of ``input`` and must be priced separately, not added again.
    """
    if usage is None:
        return 0, 0, 0, 0, 0
    if isinstance(usage, dict):
        details = usage.get("input_tokens_details") or {}
        out_details = usage.get("output_tokens_details") or {}
        return (int(usage.get("input_tokens") or 0), int(details.get("cached_tokens") or 0),
                int(details.get("cache_write_tokens") or 0), int(usage.get("output_tokens") or 0),
                int(out_details.get("reasoning_tokens") or 0))
    details = getattr(usage, "input_tokens_details", None)
    out_details = getattr(usage, "output_tokens_details", None)
    return (int(getattr(usage, "input_tokens", 0) or 0),
            int(getattr(details, "cached_tokens", 0) or 0) if details else 0,
            int(getattr(details, "cache_write_tokens", 0) or 0) if details else 0,
            int(getattr(usage, "output_tokens", 0) or 0),
            int(getattr(out_details, "reasoning_tokens", 0) or 0) if out_details else 0)


def _text_of(response: Any) -> str:
    """Visible answer text. Reasoning items are not part of the answer."""
    chunks: list[str] = []
    for item in _event_get(response, "output") or []:
        if _event_get(item, "type") == "refusal":
            raise LLMError("refused", "The model declined to answer this question.", 502)
        for part in _event_get(item, "content") or []:
            if _event_get(part, "type") == "refusal":
                raise LLMError("refused", "The model declined to answer this question.", 502)
            if _event_get(part, "type") in ("output_text", "text"):
                piece = _event_get(part, "text") or ""
                if piece:
                    chunks.append(str(piece))
    text = _event_get(response, "output_text") or ""
    return str(text) if str(text).strip() else "".join(chunks)


def _done_reason(response: Any) -> str:
    status = str(_event_get(response, "status") or "completed")
    if status == "failed":
        raise LLMError("response failed", "OpenAI failed to generate an answer.", 502)
    incomplete = _event_get(response, "incomplete_details")
    reason = ""
    if incomplete is not None:
        reason = str(_event_get(incomplete, "reason") or "")
    if status == "incomplete" or reason == "max_output_tokens":
        return "length"
    return "stop"


class OpenAIProvider:
    """Official OpenAI Responses API. One instance is bound to one model name."""

    name = "openai"

    def __init__(self, settings: Settings, model: str, client: Any | None = None,
                 sleeper=time.sleep):
        self.settings = settings
        self.model = model
        self.query_model = settings.query_model
        self.answer_model = settings.llm_model
        self.api_key = settings.llm_api_key
        self.store = bool(settings.openai_store)
        self.retries = max(0, int(settings.openai_max_retries))
        self._sleeper = sleeper
        self._client = client
        self._auth_error: str | None = None
        if client is None and self.api_key:
            from openai import OpenAI

            self._client = OpenAI(api_key=self.api_key, max_retries=0,
                                  timeout=httpx.Timeout(settings.llm_timeout_s, connect=settings.llm_connect_timeout_s))

    def list_models(self) -> list[dict[str, Any]]:
        """The two configured models. This does not call OpenAI."""
        return [{"name": self.query_model}, {"name": self.answer_model}]

    def capabilities(self, model: str | None = None) -> set[str]:
        return {"chat", "streaming", "json"}

    def health(self) -> dict[str, Any]:
        """Report configuration only. A missing key does not contact OpenAI."""
        out: dict[str, Any] = {
            "provider": self.name, "model": self.model, "query_model": self.query_model,
            "answer_model": self.answer_model, "key_set": bool(self.api_key),
            "models": [self.query_model, self.answer_model],
            "storage": "disabled" if not self.store else "enabled",
        }
        if not self.api_key:
            return {**out, "reachable": False, "model_available": False, "error": "OPENAI_API_KEY is not set"}
        if self._auth_error:
            return {**out, "reachable": False, "model_available": False, "error": self._auth_error}
        return {**out, "reachable": True, "model_available": True}

    def _require_key(self) -> None:
        if self._auth_error:
            raise LLMError("authentication failed", "The OpenAI API key was rejected. No further request was sent.", 401)
        if not self.api_key or self._client is None:
            raise LLMError("OPENAI_API_KEY is not set",
                           "Add your OpenAI API key to the local .env file and restart. No request was sent.", 401)

    def _effort(self, model: str, options: GenerationOptions) -> str:
        effort = (options.reasoning_effort or "low").strip().lower()
        if effort not in _EFFORTS:
            raise LLMError(f"invalid reasoning effort {effort!r}",
                           "Set the reasoning effort to none, low, medium, high, xhigh or max.", 400)
        if effort == "none" and any(model == name or model.startswith(name) for name in _REJECTS_NONE):
            raise LLMError("reasoning effort none is not supported",
                           "The answer model does not accept reasoning effort 'none'. "
                           "Set OPENAI_ANSWER_REASONING to low, medium, high, xhigh or max.", 400)
        return effort

    def _body(self, messages: list[ChatMessage], options: GenerationOptions, model: str, stream: bool) -> dict[str, Any]:
        effort = self._effort(model, options)
        instructions, items = _split(messages)
        if not items:
            items = [{"role": "user", "content": ""}]
        body: dict[str, Any] = {
            "model": model,
            "input": items,
            "max_output_tokens": options.max_tokens,
            "reasoning": {"effort": effort},
            "store": self.store,
            "stream": stream,
        }
        if instructions:
            body["instructions"] = instructions
        if options.json_schema is not None:
            schema = dict(options.json_schema)
            schema.setdefault("additionalProperties", False)
            body["text"] = {"format": {"type": "json_schema", "name": "eventwise_output", "strict": True,
                                       "schema": schema}}
        return body

    def _translate(self, exc: Exception, model: str) -> LLMError:
        from openai import (APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError,
                            BadRequestError, NotFoundError, PermissionDeniedError, RateLimitError)

        if isinstance(exc, LLMError):
            return exc
        if isinstance(exc, AuthenticationError):
            self._auth_error = "The OpenAI API key was rejected."
            return LLMError("authentication failed", "The OpenAI API key was rejected. No further request was sent.", 401)
        if isinstance(exc, PermissionDeniedError):
            return LLMError("permission denied", "OpenAI refused this request for this API key.", 403)
        if isinstance(exc, NotFoundError):
            return LLMModelMissing(model)
        if isinstance(exc, RateLimitError):
            blob = f"{getattr(exc, 'code', '')} {getattr(exc, 'body', '')}".lower()
            if "insufficient_quota" in blob or "billing" in blob or "insufficient_funds" in blob:
                return LLMError("insufficient quota",
                                "The OpenAI account does not have enough credit for this request. It was not retried.", 402)
            return LLMError("rate limited", "OpenAI is rate limiting requests. Wait a moment and try again.", 429)
        if isinstance(exc, BadRequestError):
            return LLMError("bad request", "OpenAI rejected the request. Check the model name and token limits.", 400)
        if isinstance(exc, APITimeoutError):
            return LLMError(f"timeout: {exc}", "The OpenAI request timed out.", 504)
        if isinstance(exc, APIConnectionError):
            return LLMUnavailable(str(exc))
        if isinstance(exc, APIStatusError) and getattr(exc, "status_code", 0) >= 500:
            return LLMError(f"server error {exc.status_code}", "OpenAI had a temporary error. Try the question again.", 502)
        return LLMError(f"OpenAI error: {exc}", "The request to OpenAI failed.", 502)

    def _retryable(self, exc: Exception) -> bool:
        from openai import APIConnectionError, APIStatusError, APITimeoutError, InternalServerError, RateLimitError

        if isinstance(exc, (APIConnectionError, APITimeoutError, InternalServerError)):
            return True
        if isinstance(exc, RateLimitError):
            blob = f"{getattr(exc, 'code', '')} {getattr(exc, 'body', '')}".lower()
            return not ("insufficient_quota" in blob or "billing" in blob or "insufficient_funds" in blob)
        return isinstance(exc, APIStatusError) and getattr(exc, "status_code", 0) >= 500

    def _create(self, body: dict[str, Any]) -> Any:
        assert self._client is not None
        delay = 0.5
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                return self._client.responses.create(**body)
            except Exception as exc:
                last = exc
                if isinstance(exc, LLMError) or attempt >= self.retries or not self._retryable(exc):
                    raise self._translate(exc, body["model"]) from exc
                self._sleeper(delay)
                delay = min(delay * 2, 8.0)
        raise self._translate(last or RuntimeError("empty retry"), body["model"])

    def _result(self, response: Any, model: str, started: float, first_token: float | None,
                operation: str) -> LLMResult:
        content = _text_of(response)
        if not content.strip():
            raise LLMError("empty response", "OpenAI returned an empty answer.", 502)
        input_tokens, cached, cache_write, output_tokens, reasoning = _usage_parts(_event_get(response, "usage"))
        timings = {"total": round((time.perf_counter() - started) * 1000, 1)}
        if first_token is not None:
            timings["first_token"] = round((first_token - started) * 1000, 1)
        result = LLMResult(content=content, model=str(_event_get(response, "model") or model),
                           prompt_tokens=input_tokens, completion_tokens=output_tokens,
                           done_reason=_done_reason(response), timings_ms=timings,
                           cached_input_tokens=cached, cache_write_tokens=cache_write,
                           reasoning_tokens=reasoning, operation=operation)
        log.info("llm_call", extra={"event": "llm_call", "provider": self.name, "model": result.model,
                                    "operation": operation, "input_tokens": input_tokens,
                                    "cached_input_tokens": cached, "output_tokens": output_tokens,
                                    "reasoning_tokens": reasoning, "duration_ms": timings["total"]})
        return result

    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
             model: str | None = None) -> LLMResult:
        options = options or GenerationOptions()
        model = model or self.model
        self._require_key()
        started = time.perf_counter()
        response = self._create(self._body(messages, options, model, stream=False))
        return self._result(response, model, started, None, options.operation)

    def stream_chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None,
                    model: str | None = None) -> Iterator[str | LLMResult]:
        """Yield text deltas, then one ``LLMResult``. A failure after the first delta is not retried."""
        options = options or GenerationOptions()
        model = model or self.model
        self._require_key()
        started = time.perf_counter()
        events = self._create(self._body(messages, options, model, stream=True))
        parts: list[str] = []
        final = None
        first_token: float | None = None
        try:
            for event in events:
                kind = _event_type(event)
                if kind == "response.output_text.delta":
                    delta = _event_get(event, "delta") or ""
                    if delta:
                        if first_token is None:
                            first_token = time.perf_counter()
                        parts.append(delta)
                        yield delta
                elif kind in ("response.completed", "response.incomplete"):
                    final = _event_get(event, "response")
                elif kind == "response.failed":
                    raise LLMError("response failed", "OpenAI failed to generate an answer.", 502)
                elif kind in ("response.refusal.done", "response.refusal.delta"):
                    if kind == "response.refusal.done":
                        raise LLMError("refused", "The model declined to answer this question.", 502)
        except LLMError:
            raise
        except Exception as exc:
            raise self._translate(exc, model) from exc
        if final is None:
            raise LLMError("empty stream", "OpenAI returned no completed response.", 502)
        yield self._result(final, model, started, first_token, options.operation)


def create_provider(settings: Settings, model: str | None = None) -> OpenAIProvider:
    """Build the OpenAI provider. There is no local-model fallback."""
    settings.validate()
    if settings.llm_provider != "openai":
        raise ValueError("EventWise answers through the OpenAI API. Set LLM_PROVIDER=openai. "
                         "Local Ollama inference is not used.")
    return OpenAIProvider(settings, model or settings.llm_model)
