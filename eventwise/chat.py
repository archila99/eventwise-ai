"""Conversations: persistent questions, answers, citations, follow-ups and regeneration."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, fields, replace
from typing import Any, Iterator

from .db.connection import Database, NotFound
from .db.repositories import ConversationRepository, SettingsRepository
from .library.search import LibraryIndex, SearchFilters
from .llm import LLMError, LLMProvider, LLMResult, create_provider
from .code_analysis import analyse_code
from .rag import Final, RagPipeline, RuntimeConfig, code_claim_warnings, finalize
from .settings import Settings
from .usage import TrackingProvider, UsageBook

log = logging.getLogger(__name__)

RUNTIME_LIMITS: dict[str, tuple[Any, Any]] = {
    "temperature": (0.0, 2.0), "num_ctx": (2048, 131072), "max_tokens": (64, 8192), "top_k": (1, 30),
    "candidate_k": (10, 500), "rrf_k": (1, 200), "bm25_weight": (0.0, 5.0), "dense_weight": (0.0, 5.0),
    "history_turns": (0, 12),
}
SUMMARISE_AFTER_TURNS = 6


def normalise_question(text: str) -> str:
    """Trim each line but keep the line breaks of pasted code and SQL."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = [" ".join(line.split()) for line in text.split("\n")]
    out: list[str] = []
    blank = 0
    for line in lines:
        if not line:
            blank += 1
            if blank == 1:
                out.append("")
        else:
            blank = 0
            out.append(line)
    return "\n".join(out).strip()


class ChatService:
    def __init__(self, settings: Settings, db: Database, index: LibraryIndex,
                 provider_factory=create_provider):
        self.settings = settings
        self.db = db
        self.index = index
        self.conversations = ConversationRepository(db)
        self.settings_repo = SettingsRepository(db)
        self.pipeline = RagPipeline(index)
        self.usage = UsageBook(db, settings)
        self._provider_factory = provider_factory
        self._providers: dict[str, LLMProvider] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ configuration
    def runtime(self) -> RuntimeConfig:
        stored = self.settings_repo.all()
        base = RuntimeConfig(llm_model=self.settings.llm_model, query_model=self.settings.query_model,
                             temperature=self.settings.llm_temperature, num_ctx=self.settings.llm_num_ctx,
                             max_tokens=self.settings.llm_max_output_tokens,
                             query_max_tokens=self.settings.query_max_tokens,
                             query_reasoning=self.settings.query_reasoning,
                             answer_reasoning=self.settings.answer_reasoning)
        known = {f.name for f in fields(RuntimeConfig)}
        values = {**asdict(base), **{k: v for k, v in stored.items() if k in known}}
        cfg = RuntimeConfig(**values)
        # A stored Ollama model name must not be sent to OpenAI.
        if not str(cfg.llm_model).startswith("gpt-") and cfg.llm_model != self.settings.llm_model:
            cfg = replace(cfg, llm_model=self.settings.llm_model)
        return replace(cfg, query_model=self.settings.query_model,
                       query_reasoning=self.settings.query_reasoning,
                       answer_reasoning=self.settings.answer_reasoning,
                       query_max_tokens=self.settings.query_max_tokens)

    def update_runtime(self, values: dict[str, Any]) -> RuntimeConfig:
        known = {f.name: f for f in fields(RuntimeConfig)}
        clean: dict[str, Any] = {}
        for key, value in values.items():
            if key not in known:
                raise ValueError(f"Unknown setting: {key}")
            if key == "llm_model":
                value = str(value).strip()
                if not value or len(value) > 200:
                    raise ValueError("Model name is required.")
                if not (value.startswith("gpt-") or value == self.settings.llm_model):
                    raise ValueError("Choose a configured OpenAI model. Local models are not used.")
            elif key in ("condense_followups", "use_vision"):
                value = bool(value)
            else:
                low, high = RUNTIME_LIMITS[key]
                value = type(low)(value)
                if not low <= value <= high:
                    raise ValueError(f"{key} must be between {low} and {high}.")
            clean[key] = value
        self.settings_repo.update(clean)
        return self.runtime()

    def provider(self, model: str | None = None) -> LLMProvider:
        model = model or self.runtime().llm_model
        with self._lock:
            if model not in self._providers:
                self._providers[model] = self._provider_factory(self.settings, model)
            return self._providers[model]

    # ------------------------------------------------------------ asking
    def ask(self, conversation_id: int, question: str, filters: SearchFilters | None = None,
            code: str | None = None, language: str | None = None) -> dict[str, Any]:
        final = None
        for event in self.ask_stream(conversation_id, question, filters, code=code, language=language):
            if event["type"] in ("done", "error"):
                final = event
        assert final is not None
        return final

    def ask_stream(self, conversation_id: int, question: str, filters: SearchFilters | None = None,
                   regenerate_question_id: int | None = None, code: str | None = None,
                   language: str | None = None) -> Iterator[dict[str, Any]]:
        if regenerate_question_id is None:
            question = normalise_question(question)
            code = code if code and code.strip() else None
            language = (language or "").strip() or None
            if language and language.lower() in {"auto", "detect"}:
                language = None
            if not question:
                raise ValueError("Enter a question.")
            if not self.conversations.exists(conversation_id):
                raise NotFound(f"conversation {conversation_id}")
            question_id = self.conversations.add_user_message(conversation_id, question, code, language)
        else:
            question_id = regenerate_question_id
            stored = self.conversations.message(question_id)
            question = stored["content"]
            code = stored.get("code")
            language = stored.get("code_language")
        yield {"type": "meta", "conversation_id": conversation_id, "question_id": question_id}
        cfg = self.runtime()
        filters = filters or SearchFilters()
        history = self.conversations.history(conversation_id, before_message_id=question_id)
        conv = self.conversations.get(conversation_id)
        started = time.perf_counter()
        costs: list[float] = []
        try:
            answer_model = self.provider(cfg.llm_model)
            # Figures stay local. The answer model is not offered vision.
            vision = False
            analysis = None
            if code:
                yield {"type": "stage", "stage": "analysing code"}
                begun = time.perf_counter()
                analyst = self._tracked(cfg.query_model, "analysis", conversation_id, question_id, costs)
                analysis = analyse_code(question, code, language, history, analyst, cfg)
                analysis.elapsed_ms = round((time.perf_counter() - begun) * 1000, 1)
            yield {"type": "stage", "stage": "retrieving" if not history or code else "understanding follow-up"}
            # Luna rewrites only a text follow-up. A question that already has code was analysed above.
            if history and not code and cfg.condense_followups:
                search_provider = self._tracked(cfg.query_model, "rewriting", conversation_id, question_id, costs)
            else:
                search_provider = answer_model
            prepared = self.pipeline.prepare(question, history, conv.get("summary"), filters, cfg, search_provider,
                                            vision, code, language, analysis)
            yield {"type": "sources", "retrieval_query": prepared.retrieval_query,
                   "sources": [e.preview() for e in prepared.evidence]}
            yield {"type": "stage", "stage": "generating"}
            result: LLMResult | None = None
            answerer = self._tracked(cfg.llm_model, "answer", conversation_id, question_id, costs)
            for item in self.pipeline.generate(prepared, answerer, cfg):
                if isinstance(item, LLMResult):
                    result = item
                else:
                    yield {"type": "token", "text": item}
            assert result is not None
            final: Final = finalize(result.content, prepared.evidence)
            if result.done_reason == "length":
                final.warnings.append("The answer reached the output token limit and may be incomplete.")
            examined = f"{question}\n{code}" if code else question
            final.warnings.extend(code_claim_warnings(examined, final.content))
            if final.sufficiency == "sufficient" and any("should not call the statements sufficient" in item
                                                         for item in final.warnings):
                final.sufficiency = "partial"
            request_id = uuid.uuid4().hex[:12]
            llm_calls = 1 + (1 if analysis is not None else 0) + (1 if "condense" in prepared.timings_ms else 0)
            metadata = {"request_id": request_id, "warnings": prepared.warnings + final.warnings,
                        "filters": filters.to_dict(), "llm_calls": llm_calls,
                        "code_analysis": analysis.to_dict() if analysis is not None else None,
                        "timings_ms": {**prepared.timings_ms, **result.timings_ms,
                                       "total": round((time.perf_counter() - started) * 1000, 1)},
                        "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
                        "cached_input_tokens": result.cached_input_tokens,
                        "cache_write_tokens": result.cache_write_tokens,
                        "reasoning_tokens": result.reasoning_tokens,
                        "estimated_cost_usd": round(sum(costs), 6),
                        "cost_disclaimer": "Estimated from configured token prices, not the OpenAI billing balance.",
                        "prompt_chars": prepared.prompt_chars, "sources_considered": len(prepared.evidence),
                        "provider": answer_model.name, "images": 0,
                        "evidence": [{"marker": item.marker, "locator": item.locator, "section": item.section,
                                      "score": item.score, "kind": item.kind} for item in prepared.evidence]}
            if os.environ.get("EVENTWISE_DIAGNOSTICS") == "1":
                metadata["prompt"] = [{"role": message.role, "content": message.content}
                                      for message in prepared.messages]
            message_id = self.conversations.add_assistant_message(
                conversation_id, question_id, final.content, sufficiency=final.sufficiency, model=result.model,
                retrieval_query=prepared.retrieval_query, metadata=metadata, citations=final.citations)
            log.info("answer_saved", extra={"event": "answer_saved", "request_id": request_id,
                                            "conversation_id": conversation_id, "message_id": message_id,
                                            "sufficiency": final.sufficiency, "citations": len(final.citations)})
            yield {"type": "done", "message": self._message(conversation_id, message_id)}
            self._maybe_summarise(conversation_id, costs)
        except LLMError as exc:
            log.warning("answer_failed", extra={"event": "answer_failed", "error": str(exc)})
            message_id = self.conversations.add_assistant_message(
                conversation_id, question_id, exc.user_message, status="error", model=cfg.llm_model,
                metadata={"error": str(exc), "estimated_cost_usd": round(sum(costs), 6)})
            yield {"type": "error", "message": exc.user_message, "status_code": exc.status_code,
                   "answer": self._message(conversation_id, message_id)}

    def regenerate_stream(self, answer_id: int, filters: SearchFilters | None = None) -> Iterator[dict[str, Any]]:
        answer = self.conversations.message(answer_id)
        if answer["role"] != "assistant" or not answer["reply_to_id"]:
            raise ValueError("Only answers can be regenerated.")
        question = self.conversations.message(answer["reply_to_id"])
        if filters is None:
            saved = (answer.get("metadata") or {}).get("filters") or {}
            filters = SearchFilters(**{k: saved.get(k) or ([] if k != "language" else None)
                                       for k in ("document_ids", "tag_ids", "language", "kinds")})
        yield from self.ask_stream(answer["conversation_id"], question["content"], filters,
                                   regenerate_question_id=question["id"])

    def _message(self, conversation_id: int, message_id: int) -> dict[str, Any]:
        conv = self.conversations.get(conversation_id)
        return next(m for m in conv["messages"] if m["id"] == message_id)

    def _tracked(self, model: str, operation: str, conversation_id: int, message_id: int,
                 costs: list[float]) -> TrackingProvider:
        return TrackingProvider(self.provider(model), self.usage, operation, conversation_id, message_id, costs)

    def _maybe_summarise(self, conversation_id: int, costs: list[float] | None = None) -> None:
        cfg = self.runtime()
        history = self.conversations.history(conversation_id)
        if len(history) < SUMMARISE_AFTER_TURNS:
            return
        older = history[:-cfg.history_turns] if cfg.history_turns else history
        if not older:
            return
        conv = self.conversations.get(conversation_id)
        if (conv.get("summary_message_id") or 0) >= older[-1]["question_id"]:
            return

        def run() -> None:
            try:
                summary = self.pipeline.summarise(
                    older, self._tracked(cfg.query_model, "rewriting", conversation_id, None, costs or []),
                    cfg.num_ctx)
                if summary:
                    self.conversations.set_summary(conversation_id, summary, older[-1]["question_id"])
            except Exception:
                log.exception("conversation summary failed")

        threading.Thread(target=run, name="eventwise-summary", daemon=True).start()
